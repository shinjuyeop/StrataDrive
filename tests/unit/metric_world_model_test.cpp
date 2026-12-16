#include "metric_world_model.hpp"
#include "road_plane.hpp"

#include <gtest/gtest.h>
#include <algorithm>
#include <cmath>
#include <vector>

namespace {
using namespace stratadrive::central;
constexpr std::uint64_t ms=1000000, base=1000*ms;
constexpr MetricPairIdentity pair{8,10,11,12};
constexpr ImageDetection car{2,.95,1080,690,1480,1040};

void encode(std::uint8_t* pixel,double meters) {
    const auto code=static_cast<unsigned>(std::lround(std::clamp(meters,0.,1000.)*16777215./1000.));
    pixel[0]=static_cast<std::uint8_t>(code>>16);
    pixel[1]=static_cast<std::uint8_t>(code>>8);
    pixel[2]=static_cast<std::uint8_t>(code);
    pixel[3]=255;
}

std::vector<std::uint8_t> road() {
    MetricCalibration c;
    std::vector<std::uint8_t> result(std::size_t(kNative2kWidth)*kNative2kHeight*4);
    for(unsigned v=0;v<kNative2kHeight;++v) {
        const double slope=std::sin(c.pitch_rad)+std::cos(c.pitch_rad)*(c.cy-v-.5)/c.fy;
        const double depth=slope<0?(c.ground_z_m-c.mount.z)/slope:1000.;
        for(unsigned u=0;u<kNative2kWidth;++u)encode(result.data()+(v*kNative2kWidth+u)*4,depth);
    }
    return result;
}

class MetricWorld : public testing::Test {
protected:
    void SetUp() override {
        ASSERT_TRUE(loc.start_session(42,7,base));
        ASSERT_TRUE(world.start_session({42,7,1,base,base},pair));
    }
    void prepare(unsigned source_index,std::uint64_t early_ns=0) {
        while(next<=source_index+4) {
            const LocalizationStamp stamp{42,7,next+1,base+next*10*ms-(next>=source_index?early_ns:0)};
            LocalizationFrame sample{};
            sample.stamp=stamp;
            sample.imu=LocalizationImu{stamp,0,0};
            sample.wheel=LocalizationWheel{stamp,0};
            if(next%10==0)sample.gnss=LocalizationFix{stamp,.4,0};
            current=loc.step(sample);
            ++next;
        }
        const auto source=base+source_index*10*ms-early_ns;
        now={source+40*ms,source+41*ms,source+40*ms};
        rgb={};
        rgb.model_hash=kNative2kModelHash;
        rgb.valid=true;
        rgb.epoch=42;rgb.source_clock=7;rgb.wall_clock=1;rgb.frame=source_index+1;
        rgb.source_ns=source;rgb.expires_ns=source+200*ms;
        rgb.received_wall_ns=source+30*ms;rgb.wall_expires_ns=source+130*ms;
        depth={pair,{42,7,rgb.frame,source},1,kNative2kWidth,kNative2kHeight,
            source+31*ms,pixels.data(),pixels.size()};
    }
    void paint(double depth_m,ImageDetection box=car) {
        for(unsigned v=static_cast<unsigned>(box.y1);v<box.y2;++v)
            for(unsigned u=static_cast<unsigned>(box.x1);u<box.x2;++u) {
                const auto pixel=(v*kNative2kWidth+u)*4;
                encode(pixels.data()+pixel,std::min(depth_m,carla_axial_depth_m(background.data()+pixel)));
            }
    }
    bool ingest(bool detection=true) {
        rgb.count=detection?1:0;
        if(detection)rgb.detections[0]=car;
        return world.ingest(rgb,pair,depth,now,loc);
    }
    MetricWorldModel world;
    Localization loc{{0,.4,0}};
    LocalizationSnapshot current;
    Native2kNow now{};
    Native2kFrame rgb{};
    DepthObservation depth{};
    unsigned next=0;
    const std::vector<std::uint8_t> background=road();
    std::vector<std::uint8_t> pixels=background;
};

TEST_F(MetricWorld, LostSideVehicleNeedsEveryPaddedDepthPixelAndKeepsItsExpiry) {
    MetricWorldModel extended({},MetricCorridorProfile::LongStraightFixture);
    ASSERT_TRUE(extended.start_session({42,7,1,base,base},pair));
    const ImageDetection box{2,.9,1370,655,1410,670};
    const auto observe=[&](unsigned tick,bool visible) {
        prepare(tick);
        paint(96.,{2,.9,1340,640,1440,690});
        if(visible) {rgb.count=1;rgb.detections[0]=box;}
        if(tick==180)encode(pixels.data()+(650*kNative2kWidth+1352)*4,0.);
        if(tick==210)encode(pixels.data()+(650*kNative2kWidth+1352)*4,30.);
        EXPECT_TRUE(extended.ingest(rgb,pair,depth,now,loc));
        return extended.snapshot(now.source_ns);
    };
    const auto initial=observe(140,true).tracks[0];
    ASSERT_EQ(initial.reason,TrackReason::OutsideRange);
    const auto lost=observe(150,false).tracks[0];
    EXPECT_EQ(lost.reason,TrackReason::DepthOutsideCorridor);
    EXPECT_EQ(lost.status,TrackStatus::Unavailable);
    EXPECT_EQ(lost.expires_ns,initial.expires_ns);
    EXPECT_EQ(lost.frame,initial.frame);
    observe(170,true);
    EXPECT_EQ(observe(180,false).tracks[0].reason,TrackReason::Lost);
    observe(200,true);
    EXPECT_EQ(observe(210,false).tracks[0].reason,TrackReason::Lost);
}
TEST_F(MetricWorld, SideExitRequiresFullInwardCoverageAndDistance) {
    MetricWorldModel extended({},MetricCorridorProfile::LongStraightFixture);
    ASSERT_TRUE(extended.start_session({42,7,1,base,base},pair));
    const auto observe=[&](unsigned tick,bool visible,int col=0,double meters=0.) {
        prepare(tick);
        paint(10.,{2,.9,2100,555,2560,800});
        if(visible) {rgb.count=1;rgb.detections[0]={7,.9,2300,650,2560,690};}
        if(col)encode(pixels.data()+(675*kNative2kWidth+col)*4,meters);
        EXPECT_TRUE(extended.ingest(rgb,pair,depth,now,loc));
        return extended.snapshot(now.source_ns).tracks[0];
    };
    const auto original=observe(140,true);
    ASSERT_EQ(original.observations,1u);
    const auto exit=observe(150,false);
    EXPECT_EQ(exit.reason,TrackReason::DepthOutsideCorridor);
    EXPECT_EQ(exit.status,TrackStatus::Unavailable);
    EXPECT_EQ(exit.expires_ns,original.expires_ns);
    observe(170,true);
    EXPECT_EQ(observe(180,false,2140,0.).reason,TrackReason::Lost);
    pixels=background;
    observe(200,true);
    EXPECT_EQ(observe(210,false,2301,6.4).reason,TrackReason::Lost);
    pixels=background;
    observe(230,true);
    EXPECT_EQ(observe(240,false,2559,1000.).reason,TrackReason::Lost);
}
TEST_F(MetricWorld, ExtendedRoadMeasuresPitchAndKeepsForegroundWithoutAnRgbBox) {
    MetricWorldModel extended({},MetricCorridorProfile::LongStraightFixture);
    ASSERT_TRUE(extended.start_session({42,7,1,base,base},pair));
    const MetricCalibration c;
    // 3 mm of heave and a 0.003 rad pitch displace the far surface by >0.20 m.
    for(unsigned row=0;row<kNative2kHeight;++row) {
        const double up=(c.cy-row-.5)/c.fy;
        const double forward=std::cos(c.pitch_rad)-std::sin(c.pitch_rad)*up;
        const double slope=std::sin(c.pitch_rad)+std::cos(c.pitch_rad)*up-.003*forward;
        const double range=slope<0?(c.ground_z_m+.003-c.mount.z)/slope:1000.;
        for(unsigned col=0;col<kNative2kWidth;++col)
            encode(pixels.data()+(row*kNative2kWidth+col)*4,range);
    }
    const auto observe=[&](unsigned tick) {
        prepare(tick);
        EXPECT_TRUE(extended.ingest(rgb,pair,depth,now,loc));
        return extended.snapshot(now.source_ns).corridor;
    };
    const auto clear=observe(140);
    ASSERT_EQ(clear.status,CorridorStatus::ClearObserved);
    EXPECT_EQ(clear.total_ground_cells,702U);
    EXPECT_EQ(clear.supported_ground_cells,702U);
    EXPECT_DOUBLE_EQ(clear.clear_to_m,clear.near_blind_m+78);
    paint(70,{0,.9,1277,657,1283,680});
    const auto blocked=observe(150);
    ASSERT_EQ(blocked.status,CorridorStatus::UnassociatedObject);
    ASSERT_TRUE(blocked.first_obstacle_m);
    EXPECT_LT(*blocked.first_obstacle_m,c.mount.x+71.);
    EXPECT_LE(blocked.clear_to_m,*blocked.first_obstacle_m);
    const auto anchor=project_to_image(c,{c.mount.x+3.5,0,c.ground_z_m});
    ASSERT_TRUE(anchor);
    const auto col=static_cast<unsigned>(anchor->u);
    const auto row=static_cast<unsigned>(anchor->v);
    encode(pixels.data()+(row*kNative2kWidth+col)*4,2.8);
    const auto invalid=observe(160);
    EXPECT_EQ(invalid.status,CorridorStatus::Invalid);
    EXPECT_DOUBLE_EQ(invalid.clear_to_m,invalid.near_blind_m);
}

TEST_F(MetricWorld, OneLowTransverseRidgeNeedsFlatGroundOnBothSides) {
    MetricWorldModel extended({},MetricCorridorProfile::LongStraightFixture);
    ASSERT_TRUE(extended.start_session({42,7,1,base,base},pair));
    const MetricCalibration c;
    const auto ridge=[&](double x,double height,bool partial=false) {
        const auto anchor=project_to_image(c,{c.mount.x+x,0,c.ground_z_m});
        ASSERT_TRUE(anchor);
        const auto v=static_cast<unsigned>(anchor->v);
        const double slope=std::sin(c.pitch_rad)+std::cos(c.pitch_rad)*(c.cy-v-.5)/c.fy;
        for(unsigned u=0;u<(partial?1280U:kNative2kWidth);++u)
            encode(pixels.data()+(v*kNative2kWidth+u)*4,(c.ground_z_m+height-c.mount.z)/slope);
    };
    const auto status=[&](unsigned tick) {
        prepare(tick);
        EXPECT_TRUE(extended.ingest(rgb,pair,depth,now,loc));
        return extended.snapshot(now.source_ns).corridor.status;
    };
    ridge(11.5,.022);
    EXPECT_EQ(status(140),CorridorStatus::ClearObserved);
    ridge(11.2,.022);
    EXPECT_EQ(status(150),CorridorStatus::Invalid);
    pixels=background;
    ridge(11.5,.022,true);
    EXPECT_EQ(status(160),CorridorStatus::Invalid);
    ridge(11.5,.032);
    EXPECT_EQ(status(170),CorridorStatus::Invalid);
    ridge(11.5,-.022);
    EXPECT_EQ(status(180),CorridorStatus::Invalid);
    ridge(11.5,.022);
    ridge(8.5,.022);
    EXPECT_EQ(status(190),CorridorStatus::Invalid);
    pixels=background;
    ridge(11.5,.022);
    paint(70,{0,.9,1277,657,1283,680});
    EXPECT_EQ(status(200),CorridorStatus::UnassociatedObject);
}

TEST_F(MetricWorld, ExtendedRangeIsExclusiveToFullDepthAndStillMeasuresTheVehicleSurface) {
    constexpr auto profile=MetricCorridorProfile::LongStraightFixture;
    constexpr auto nano=MetricCameraProfile::Nano960Shadow;
    EXPECT_THROW(MetricWorldModel(metric_calibration(nano),profile,nano),std::invalid_argument);
    MetricWorldModel extended({},profile);
    ASSERT_TRUE(extended.start_session({42,7,1,base,base},pair));
    prepare(140);
    const ImageDetection vehicle{2,.90,1263,655,1297,685};
    paint(69.,vehicle);
    rgb.count=1;
    rgb.detections[0]=vehicle;
    ASSERT_TRUE(extended.ingest(rgb,pair,depth,now,loc));
    const auto scene=extended.snapshot(now.source_ns);
    ASSERT_EQ(scene.count,1U);
    EXPECT_NE(scene.tracks[0].status,TrackStatus::Unavailable);
    EXPECT_NEAR(scene.tracks[0].range_m,69.,.35);
    EXPECT_NE(scene.corridor.status,CorridorStatus::ClearObserved);
}

TEST(MetricWorldRows, PreservesTheFarLatticeAtEveryHeightAndPlaneExtreme) {
    const MetricCalibration c;
    for(unsigned range:{80U,120U}) {
        for(double slope:{-.01,0.,.01})for(double offset:{-.02,0.,.02}) {
            const RoadPlane plane{offset,slope};
            const auto rows=far_obstacle_rows(c,plane,range);
            EXPECT_EQ(rows.begin%2,0U);
            EXPECT_LT(rows.end-rows.begin,kNative2kHeight-256U);
            for(double x=25.;x<=range;x+=.5)for(double z:{.2,.5,1.5,2.75}) {
                const auto p=project_to_image(c,{x+c.mount.x,0.,c.ground_z_m+plane.height(x)+z});
                ASSERT_TRUE(p);
                EXPECT_GE(p->v,rows.begin);
                EXPECT_LT(p->v,rows.end);
            }
        }
    }
    // A projection outside the registered scan must not narrow its rows.
    const auto fallback=far_obstacle_rows(c,{1000.,0.},120);
    EXPECT_EQ(fallback.begin,256U);
    EXPECT_EQ(fallback.end,kNative2kHeight);
}

TEST_F(MetricWorld, Flat120RequiresNativeDepthAndKeepsUnlabelledHazards) {
    constexpr auto profile=MetricCorridorProfile::Flat120Probe;
    constexpr auto nano=MetricCameraProfile::Nano960Shadow;
    EXPECT_THROW(MetricWorldModel(metric_calibration(nano),profile,nano),std::invalid_argument);
    MetricWorldModel model({},profile);
    ASSERT_TRUE(model.start_session({42,7,1,base,base},pair));
    const auto ingest_at=[&](unsigned tick) {
        prepare(tick);
        EXPECT_TRUE(model.ingest(rgb,pair,depth,now,loc));
        return model.snapshot(now.source_ns).corridor;
    };
    const auto clear=ingest_at(140);
    EXPECT_EQ(clear.total_ground_cells,118U*9);
    EXPECT_EQ(clear.status,CorridorStatus::ClearObserved);
    EXPECT_DOUBLE_EQ(clear.far_limit_m,clear.near_blind_m+118.);
    EXPECT_DOUBLE_EQ(clear.clear_to_m,clear.far_limit_m);
    // A narrow return on an odd column is invisible on the 80 m lattice.
    for(unsigned v=650;v<659;++v)
        encode(pixels.data()+4*(v*kNative2kWidth+1281),111.);
    const auto blocked=ingest_at(150);
    EXPECT_EQ(blocked.status,CorridorStatus::UnassociatedObject);
    ASSERT_TRUE(blocked.first_obstacle_m);
    EXPECT_NEAR(*blocked.first_obstacle_m,111.+MetricCalibration{}.mount.x,1.);
    EXPECT_LE(blocked.clear_to_m,*blocked.first_obstacle_m);
    // Removing a foreground pixel cannot fill an unobserved road.
    std::fill(pixels.begin(),pixels.end(),255);
    EXPECT_NE(ingest_at(160).status,CorridorStatus::ClearObserved);
}

TEST_F(MetricWorld, Flat120MeasuresDistantBoxesWithoutChangingLongStraight) {
    MetricWorldModel model({},MetricCorridorProfile::Flat120Probe);
    MetricWorldModel prior({},MetricCorridorProfile::LongStraightFixture);
    for(auto* m:{&model,&prior})ASSERT_TRUE(m->start_session({42,7,1,base,base},pair));
    prepare(140);
    const ImageDetection box{2,.90,1269,658,1291,677};
    paint(110.,box);
    rgb.count=1;
    rgb.detections[0]=box;
    for(auto* m:{&model,&prior})ASSERT_TRUE(m->ingest(rgb,pair,depth,now,loc));
    const auto scene=model.snapshot(now.source_ns);
    ASSERT_EQ(scene.count,1U);
    EXPECT_NE(scene.tracks[0].status,TrackStatus::Unavailable);
    EXPECT_NEAR(scene.tracks[0].range_m,110.,.5);
    EXPECT_NE(scene.corridor.status,CorridorStatus::ClearObserved);
    const auto old=prior.snapshot(now.source_ns);
    ASSERT_EQ(old.count,1U);
    EXPECT_EQ(old.tracks[0].reason,TrackReason::OutsideRange);
    EXPECT_EQ(old.corridor.total_ground_cells,78U*9);
}

class MetricSideStrip : public MetricWorld {
protected:
    static constexpr auto nano=MetricCameraProfile::Nano960Shadow;
    static constexpr auto camera=camera_contract(nano);
    static constexpr ImageDetection patch{2,.61,239,233,279,249};
    MetricWorldModel model{metric_calibration(nano),MetricCorridorProfile::Standard,nano};

    void SetUp() override {
        MetricWorld::SetUp();
        ASSERT_TRUE(model.start_session({42,7,1,base,base},pair));
        wall(4.75);
    }
    void wall(double offset) {
        const auto c=metric_calibration(nano);
        for(unsigned v=0;v<camera.height;++v) {
            const double slope=std::sin(c.pitch_rad)+std::cos(c.pitch_rad)*(c.cy-v-.5)/c.fy;
            const double ground=slope<0?(c.ground_z_m-c.mount.z)/slope:1000.;
            for(unsigned u=0;u<camera.width;++u) {
                const double side=offset*c.fx/(c.cx-u-.5);
                encode(pixel(u,v),side>0?std::min(side,ground):ground);
            }
        }
    }
    std::uint8_t* pixel(unsigned u,unsigned v) {return pixels.data()+(v*camera.width+u)*4;}
    void divider(double inset=.15,bool mesh=true) {
        wall(4.75);
        const auto c=metric_calibration(nano);
        for(unsigned u=0;u<camera.width/2;++u) {
            const double distance=(4.75-inset)*c.fx/(c.cx-u-.5);
            for(unsigned v=250;v<camera.height;++v) {
                const double z=c.mount.z-c.ground_z_m+distance*(
                    std::sin(c.pitch_rad)+std::cos(c.pitch_rad)*(c.cy-v-.5)/c.fy);
                if(z>=0 && z<1.15)encode(pixel(u,v),distance);
            }
        }
        // A distant return at the box centre breaks a solid panel proof.
        if(mesh)encode(pixel(259,241),60.);
    }
    MetricScene capture(unsigned index,const ImageDetection* box=nullptr) {
        prepare(index);
        rgb.width=depth.width=camera.width;rgb.height=depth.height=camera.height;
        rgb.candidate=camera.candidate;rgb.calibration_revision=depth.revision=camera.revision;
        rgb.model_hash=camera.model;
        depth.bytes=camera.width*camera.height*4;
        if(box){rgb.count=1;rgb.detections[0]=*box;}
        EXPECT_TRUE(model.ingest(rgb,pair,depth,now,loc));
        return model.snapshot(now.source_ns);
    }
};

TEST_F(MetricSideStrip, SparseDistantReturnsNeedTheSameContinuousRaisedBase) {
    divider();
    const auto first=capture(140,&patch);
    ASSERT_EQ(first.count,1U);
    encode(pixel(258,246),80.);
    const auto next=capture(147);
    ASSERT_EQ(next.count,1U);
    EXPECT_EQ(next.tracks[0].reason,TrackReason::ContinuousSideSurface);
    EXPECT_EQ(next.tracks[0].status,TrackStatus::Unavailable);
    EXPECT_EQ(next.tracks[0].expires_ns,first.tracks[0].expires_ns);
    EXPECT_EQ(next.tracks[0].observations,1U);
    divider();
    encode(pixel(258,285),0.);
    EXPECT_EQ(capture(154).tracks[0].reason,TrackReason::Lost);
    EXPECT_EQ(capture(161).count,0U);
}

TEST_F(MetricSideStrip, ReacquisitionPreservesBothEnvelopesUntilTheFirstExpires) {
    divider();
    const auto first=capture(140,&patch);
    ASSERT_EQ(capture(147).tracks[0].reason,TrackReason::ContinuousSideSurface);
    const auto both=capture(154,&patch);
    ASSERT_EQ(both.count,2U);
    EXPECT_NE(both.tracks[0].track_id,first.tracks[0].track_id);
    EXPECT_EQ(both.tracks[0].reason,TrackReason::NeedObservations);
    EXPECT_EQ(both.tracks[1].track_id,first.tracks[0].track_id);
    EXPECT_EQ(both.tracks[1].reason,TrackReason::Lost);
    EXPECT_EQ(both.tracks[1].expires_ns,first.tracks[0].expires_ns);
    for(unsigned i:{161U,168U}) {
        const auto next=capture(i);
        ASSERT_EQ(next.count,1U);
        EXPECT_LE(first.tracks[0].expires_ns,next.capture.source_ns);
        EXPECT_EQ(next.tracks[0].track_id,both.tracks[0].track_id);
        EXPECT_EQ(next.tracks[0].reason,TrackReason::ContinuousSideSurface);
        EXPECT_EQ(next.tracks[0].status,TrackStatus::Unavailable);
        EXPECT_EQ(next.tracks[0].observations,1U);
        EXPECT_EQ(next.tracks[0].expires_ns,both.tracks[0].expires_ns);
    }
    EXPECT_EQ(capture(175).count,0U);
}

TEST_F(MetricSideStrip, ReacquisitionRequiresUnbrokenEvidenceOnEveryExposure) {
    for(unsigned offset:{7U,14U,21U}) {
        const auto start=140+offset*5;
        for(unsigned delta:{0U,7U,14U,21U}) {
            divider();
            if(delta==offset)encode(pixel(258,285),0.);
            const auto frame=capture(start+delta,delta%14==0?&patch:nullptr);
            if(delta==21) { EXPECT_EQ(frame.tracks[0].reason,TrackReason::Lost); }
        }
    }
}

TEST_F(MetricSideStrip, ReacquiredBoxMustStillMatchTheOriginalWorldStrip) {
    capture(140,&patch);
    ASSERT_EQ(capture(147).tracks[0].reason,TrackReason::ContinuousSideSurface);
    wall(4.90);
    ASSERT_EQ(capture(154,&patch).count,2U);
    EXPECT_EQ(capture(161).tracks[0].reason,TrackReason::Lost);
    capture(175,&patch);
    ASSERT_EQ(capture(182).tracks[0].reason,TrackReason::ContinuousSideSurface);
    auto different=patch;
    different.x1+=32;
    different.x2+=32;
    ASSERT_EQ(capture(189,&different).count,2U);
    EXPECT_EQ(capture(196).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricSideStrip, ForegroundMissingAndSaturatedReturnsCannotProveADivider) {
    unsigned index=140;
    for(const double distance:{0.,7.,18.,1000.}) {
        divider();
        capture(index,&patch);
        encode(pixel(258,246),distance);
        EXPECT_EQ(capture(index+7).tracks[0].reason,TrackReason::Lost);
        divider();
        EXPECT_EQ(capture(index+14).tracks[0].reason,TrackReason::Lost);
        index+=28;
    }
}

TEST_F(MetricSideStrip, RejectsMovingBaseAndCannotSwitchProofAfterDetection) {
    divider(.06);
    capture(140,&patch);
    divider(.22);
    EXPECT_EQ(capture(147).tracks[0].reason,TrackReason::Lost);
    wall(4.75);
    capture(168,&patch);
    divider();
    EXPECT_EQ(capture(175).tracks[0].reason,TrackReason::Lost);
    divider();
    capture(196,&patch);
    for(unsigned v=233;v<=249;++v)encode(pixel(258,v),60.);
    EXPECT_EQ(capture(203).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricSideStrip, RepeatedDepthDoesNotAcquireOrRenewCarAuthority) {
    const auto first=capture(140,&patch);
    ASSERT_EQ(first.count,1U);
    EXPECT_EQ(first.tracks[0].reason,TrackReason::NeedObservations);
    for(unsigned i:{147U,154U}) {
        const auto observed=capture(i);
        ASSERT_EQ(observed.count,1U);
        const auto& t=observed.tracks[0];
        EXPECT_EQ(t.reason,TrackReason::ContinuousSideSurface);
        EXPECT_EQ(t.status,TrackStatus::Unavailable);
        EXPECT_EQ(t.source_ns,first.tracks[0].source_ns);
        EXPECT_EQ(t.expires_ns,first.tracks[0].expires_ns);
        EXPECT_EQ(t.observations,1U);
        EXPECT_FALSE(model.relative(observed,t,current,now.source_ns,true));
    }
    EXPECT_EQ(capture(161).count,0U);
}

TEST_F(MetricSideStrip, MissingPixelBreaksProofAndLaterEmptyBoxCannotRestoreIt) {
    capture(140,&patch);
    encode(pixel(258,248),0);
    EXPECT_EQ(capture(147).tracks[0].reason,TrackReason::Lost);
    wall(4.75);
    EXPECT_EQ(capture(154).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricSideStrip, RejectsForegroundAndLateralMotion) {
    capture(140,&patch);
    encode(pixel(265,240),7.);
    EXPECT_EQ(capture(147).tracks[0].reason,TrackReason::Lost);
    wall(4.75);
    capture(168,&patch);
    wall(4.60);
    EXPECT_EQ(capture(175).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricSideStrip, PedestriansAndRepeatedDetectionsAlwaysRetainLostEnvelope) {
    auto pedestrian=patch;
    pedestrian.class_id=0;
    capture(140,&pedestrian);
    EXPECT_EQ(capture(147).tracks[0].reason,TrackReason::Lost);
    capture(168,&patch);
    EXPECT_EQ(capture(175,&patch).tracks[0].observations,2U);
    EXPECT_EQ(capture(182).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricSideStrip, TwoBoxesNeedBothRaisedBaseAndSolidPanelUntilExpiry) {
    divider(.15,false);
    auto shifted=patch;
    shifted.x1-=1;
    shifted.x2+=1;
    ASSERT_EQ(capture(140,&patch).tracks[0].observations,1U);
    const auto observed=capture(147,&shifted).tracks[0];
    ASSERT_EQ(observed.observations,2U);
    ASSERT_EQ(observed.reason,TrackReason::NeedObservations);
    for(unsigned n:{154U,161U}) {
        const auto scene=capture(n);
        ASSERT_TRUE(scene.detector_empty);
        ASSERT_EQ(scene.count,1U);
        const auto& t=scene.tracks[0];
        EXPECT_EQ(t.reason,TrackReason::ContinuousSideDivider);
        EXPECT_EQ(t.status,TrackStatus::Unavailable);
        EXPECT_EQ(t.observations,2U);
        EXPECT_EQ(t.source_ns,observed.source_ns);
        EXPECT_EQ(t.expires_ns,observed.expires_ns);
        EXPECT_EQ(t.track_id,observed.track_id);
        EXPECT_EQ(t.frame,observed.frame);
    }
    EXPECT_EQ(capture(168).count,0U);
}

TEST_F(MetricSideStrip, DividerRejectsOcclusionOnEitherDetectionOrAfterLoss) {
    for(unsigned bad=0;bad<3;++bad) {
        const auto n=140+56*bad;
        for(unsigned i=0;i<3;++i) {
            divider(.15,false);
            if(i==bad)encode(pixel(261,240),7.);
            const auto scene=capture(n+7*i,i<2?&patch:nullptr);
            if(i==2) {
                ASSERT_EQ(scene.count,1U);
                EXPECT_EQ(scene.tracks[0].reason,TrackReason::Lost);
            }
        }
        divider(.15,false);
        EXPECT_EQ(capture(n+21).tracks[0].reason,TrackReason::Lost);
    }
}

TEST_F(MetricSideStrip, DividerRequiresTwoIsolatedCarDetectionsAndNoDepthHoles) {
    divider();
    capture(140,&patch);
    capture(147,&patch);
    EXPECT_EQ(capture(154).tracks[0].reason,TrackReason::Lost);
    divider(.15,false);
    auto pedestrian=patch;
    pedestrian.class_id=0;
    capture(182,&pedestrian);
    capture(189,&pedestrian);
    EXPECT_EQ(capture(196).tracks[0].reason,TrackReason::Lost);
    capture(224,&patch);
    capture(231,&patch);
    ASSERT_EQ(capture(238,&patch).tracks[0].observations,3U);
    EXPECT_EQ(capture(245).tracks[0].reason,TrackReason::Lost);
    capture(280,&patch);
    capture(287,&patch);
    for(unsigned v=233;v<=249;++v)
        for(unsigned u=239;u<=279;++u)encode(pixel(u,v),10.);
    EXPECT_EQ(capture(294).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricSideStrip, CannotHideShortCarOrObstacleInCorridor) {
    for(unsigned v=233;v<=249;++v)
        for(unsigned u=239;u<=279;++u)encode(pixel(u,v),10.);
    capture(140,&patch);
    EXPECT_EQ(capture(147).tracks[0].reason,TrackReason::Lost);
    wall(4.75);
    capture(168,&patch);
    for(unsigned v=260;v<300;++v)
        for(unsigned u=460;u<500;++u)encode(pixel(u,v),8.);
    const auto blocked=capture(175);
    EXPECT_EQ(blocked.corridor.status,CorridorStatus::UnassociatedObject);
    EXPECT_EQ(blocked.tracks[0].reason,TrackReason::Lost);
}

TEST(MetricProjection, AxialDecodeAndProjectCenterAndEdges) {
    std::uint8_t bytes[4]{};
    encode(bytes,15);
    EXPECT_NEAR(carla_axial_depth_m(bytes),15,0.00006);
    bytes[0]=1;bytes[1]=2;bytes[2]=3;
    EXPECT_DOUBLE_EQ(carla_axial_depth_m(bytes),1000.*(65536+512+3)/16777215.);
    MetricCalibration c;
    auto unregistered=c;
    unregistered.fx=1000;
    EXPECT_THROW((void)MetricWorldModel(unregistered),std::invalid_argument);
    for(const CameraPixel p: {CameraPixel{1280.5,950.5},{256.5,1152.5},{2304.5,1152.5}}) {
        const auto point=deproject_axial(c,p,6);
        const auto pixel=project_to_image(c,point);
        ASSERT_TRUE(pixel);
        EXPECT_NEAR(pixel->u,p.u,1e-9);
        EXPECT_NEAR(pixel->v,p.v,1e-9);
        EXPECT_NEAR(point.y-c.mount.y,(c.cx-p.u)/c.fx*6,1e-9);
    }
}

TEST_F(MetricWorld, OnlyMatchedCaptureAndRegisteredCalibrationAreAdmissible) {
    prepare(140);
    depth.stamp.frame++;
    EXPECT_FALSE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::BadTime);
    prepare(150);
    depth.revision=2;
    EXPECT_FALSE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::PairIdentity);
    prepare(160);
    depth.pair.depth_sensor++;
    EXPECT_FALSE(ingest(false));
    prepare(170);
    depth.bytes--;
    EXPECT_FALSE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::DepthLayout);
    prepare(180);
    depth.stamp.clock++;
    EXPECT_FALSE(ingest(false));
    prepare(190);
    EXPECT_TRUE(ingest(false));
    EXPECT_FALSE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::Perception);
    prepare(200);
    now.source_ns=rgb.expires_ns;
    EXPECT_FALSE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::Perception);
}

TEST_F(MetricWorld, NoPoseSubstitutionAndOriginalExpiry) {
    prepare(10);
    EXPECT_FALSE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::CapturePose);
    prepare(130);
    ASSERT_TRUE(current.valid_at(now.source_ns));
    rgb.frame--;
    depth.stamp.frame=rgb.frame; // matching images, mismatched raw acquisition pose
    EXPECT_FALSE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::CapturePose);
    prepare(140);
    ASSERT_TRUE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns-1).reason,MetricReason::BadTime);
    const auto original=world.snapshot(now.source_ns);
    EXPECT_EQ(original.admitted_ns,now.source_ns);
    EXPECT_EQ(original.capture.frame,rgb.frame);
    EXPECT_EQ(original.corridor.status,CorridorStatus::ClearObserved);
    EXPECT_TRUE(original.detector_empty);
    EXPECT_EQ(world.snapshot(rgb.expires_ns-1).capture.source_ns,rgb.source_ns);
    const auto stale=world.snapshot(rgb.expires_ns);
    EXPECT_EQ(stale.status,MetricStatus::Unavailable);
    EXPECT_EQ(stale.reason,MetricReason::Expired);
    EXPECT_EQ(stale.expires_ns,rgb.expires_ns);
    world.missing(now);
    EXPECT_EQ(world.snapshot(now.source_ns).reason,MetricReason::MissingDepth);
}

TEST_F(MetricWorld, DistinctExposuresProduceMotionAndLatestViewPreservesLineage) {
    for(unsigned i=0;i<5;++i) {
        prepare(140+i*10);
        paint(8+.05*i);
        ASSERT_TRUE(ingest());
        const auto scene=world.snapshot(now.source_ns);
        ASSERT_EQ(scene.count,1U);
        const auto& track=scene.tracks[0];
        EXPECT_EQ(track.observations,i+1);
        EXPECT_EQ(track.status,i>=2?TrackStatus::PositionVelocity:TrackStatus::PositionOnly);
        EXPECT_EQ(world.snapshot(now.source_ns).tracks[0].observations,i+1);
        const auto observed=world.relative(scene,track,current,now.source_ns,false);
        const auto latest=world.relative(scene,track,current,now.source_ns,true);
        ASSERT_TRUE(observed && latest);
        auto unrelated=current;
        unrelated.stamp.epoch=43;
        EXPECT_FALSE(world.relative(scene,track,unrelated,now.source_ns,true));
        EXPECT_FALSE(observed->predicted);
        EXPECT_EQ(latest->predicted,i>=2);
        EXPECT_EQ(latest->source_ns,rgb.source_ns);
        EXPECT_EQ(latest->expires_ns,rgb.expires_ns);
        if(i>=2) {
            EXPECT_NEAR(track.velocity_world_mps.x,.5,.02);
            ASSERT_TRUE(latest->velocity_relative_mps);
            EXPECT_NEAR(latest->velocity_relative_mps->x,.5,.02);
            EXPECT_GT(latest->sigma_position_m.x,observed->sigma_position_m.x);
        }
    }
}

TEST_F(MetricWorld, OcclusionAndMissingDetectionRemainDistinctFromObservedEmpty) {
    prepare(140);
    paint(10);
    ASSERT_TRUE(ingest());
    const auto id=world.snapshot(now.source_ns).tracks[0].track_id;
    EXPECT_EQ(world.snapshot(now.source_ns).corridor.status,CorridorStatus::DetectedObject);

    prepare(150);
    paint(5);
    ASSERT_TRUE(ingest());
    const auto occluded=world.snapshot(now.source_ns);
    EXPECT_EQ(occluded.status,MetricStatus::Incomplete);
    EXPECT_EQ(occluded.tracks[0].reason,TrackReason::GeometryDiscontinuity);
    EXPECT_EQ(occluded.corridor.status,CorridorStatus::UnassociatedObject);

    prepare(160);
    ASSERT_TRUE(ingest(false));
    const auto hidden=world.snapshot(now.source_ns);
    EXPECT_TRUE(hidden.detector_empty);
    EXPECT_EQ(hidden.corridor.status,CorridorStatus::UnassociatedObject);
    EXPECT_EQ(hidden.tracks[0].reason,TrackReason::Lost);
    EXPECT_EQ(hidden.tracks[0].frame,151U);

    prepare(170);
    ASSERT_TRUE(ingest());
    const auto reacquired=world.snapshot(now.source_ns);
    EXPECT_NE(reacquired.tracks[0].track_id,id);
    EXPECT_EQ(reacquired.tracks[0].status,TrackStatus::PositionOnly);
}

TEST_F(MetricWorld, DepthGapsAndDuplicatePixelsDoNotCreateSupport) {
    prepare(140);
    std::fill(pixels.begin(),pixels.end(),0);
    ASSERT_TRUE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).corridor.status,CorridorStatus::InsufficientSupport);
    prepare(150);
    paint(6);
    rgb.count=1;
    rgb.detections[0]={2,.9,1280,760,1282,762};
    ASSERT_TRUE(world.ingest(rgb,pair,depth,now,loc));
    const auto scene=world.snapshot(now.source_ns);
    EXPECT_EQ(scene.status,MetricStatus::Incomplete);
    EXPECT_EQ(scene.tracks[0].reason,TrackReason::DepthUnsupported);
}

TEST_F(MetricWorld, WideFixtureRequiresFreshFarDepthForOverlappingVehicleLabels) {
    MetricWorldModel wide({},MetricCorridorProfile::WideFlatFixture);
    ASSERT_TRUE(wide.start_session({42,7,1,base,base},pair));
    const ImageDetection distant{2,.80,1252,658,1310,710};
    const ImageDetection truck{7,.65,1253,659,1310,710};
    const auto observe=[&](unsigned i,unsigned count,double distance) {
        prepare(i);
        paint(distance,distant);
        rgb.count=count;
        rgb.detections[0]=distant;
        rgb.detections[1]=truck;
        EXPECT_TRUE(wide.ingest(rgb,pair,depth,now,loc));
        return wide.snapshot(now.source_ns);
    };
    const auto both=observe(140,2,38);
    ASSERT_EQ(both.count,2U);
    EXPECT_EQ(both.tracks[1].reason,TrackReason::OutsideRange);
    const auto one=observe(150,1,37);
    ASSERT_EQ(one.count,1U);
    EXPECT_EQ(one.tracks[0].track_id,both.tracks[0].track_id);
    EXPECT_EQ(one.tracks[0].reason,TrackReason::OutsideRange);
    EXPECT_EQ(one.tracks[0].observations,0U);
    EXPECT_EQ(observe(160,0,36).tracks[0].reason,TrackReason::Lost);

    observe(190,2,30);
    const auto hole=observe(200,1,0);
    EXPECT_EQ(hole.tracks[0].reason,TrackReason::DepthUnsupported);
    EXPECT_EQ(hole.tracks[1].reason,TrackReason::Lost);
    observe(230,2,18);
    const auto near=observe(240,1,17);
    EXPECT_EQ(near.tracks[1].reason,TrackReason::Lost);
    EXPECT_EQ(near.tracks[1].observations,1U);
}

TEST_F(MetricWorld, FarBoxAboveMeasuredVehicleNeedsAllFreshRays) {
    MetricWorldModel wide({},MetricCorridorProfile::WideFlatFixture);
    ASSERT_TRUE(wide.start_session({42,7,1,base,base},pair));
    const ImageDetection near{2,.94,1169,665,1392,870};
    const ImageDetection far{2,.61,1344,654,1370,668};
    const auto observe=[&](unsigned i,bool both,double sample) {
        prepare(i);
        paint(10,near);
        paint(132,far);
        encode(pixels.data()+(660*kNative2kWidth+1354)*4,sample);
        rgb.count=both?2:1;
        rgb.detections[0]=near;
        rgb.detections[1]=far;
        EXPECT_TRUE(wide.ingest(rgb,pair,depth,now,loc));
        return wide.snapshot(now.source_ns);
    };
    ASSERT_EQ(observe(140,true,132).tracks[1].reason,TrackReason::OutsideRange);
    const auto confirmed=observe(150,false,132);
    EXPECT_EQ(confirmed.count,1U);
    EXPECT_EQ(confirmed.tracks[0].observations,2U);
    observe(160,true,132);
    EXPECT_EQ(observe(170,false,0).tracks[1].reason,TrackReason::Lost);
    observe(200,true,132);
    EXPECT_EQ(observe(210,false,24).tracks[1].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, OnlyFreshFarDepthAcrossTheWholeExpandedPedestrianBoxCanResolveALoss) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection person{0,.72,1208,659,1220,688};
    const auto observe=[&](unsigned i,bool detected,double depth_m,double edge) {
        prepare(i);
        // Provide finite background above the road horizon as well.
        paint(100.,ImageDetection{0,.72,1192,643,1236,704});
        paint(depth_m,person);
        // At 100 ms the lateral bound adds ceil(1280*3*.1/25) = 16 pixels.
        encode(pixels.data()+(643*kNative2kWidth+1192)*4,edge);
        rgb.count=detected?1:0;
        rgb.detections[0]=person;
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        EXPECT_TRUE(world.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    const auto first=observe(140,true,67,67);
    ASSERT_EQ(first.tracks[0].reason,TrackReason::OutsideRange);
    const auto fresh=observe(150,false,66,66);
    EXPECT_TRUE(fresh.detector_empty);
    EXPECT_EQ(fresh.count,0U);
    EXPECT_EQ(world.snapshot(now.source_ns).tracks[0].reason,TrackReason::Lost);
    const auto again=observe(160,true,65,65);
    EXPECT_NE(again.tracks[0].track_id,first.tracks[0].track_id);
    EXPECT_EQ(observe(170,false,64,0).tracks[0].reason,TrackReason::Lost);
    observe(200,true,62,62);
    EXPECT_EQ(observe(210,false,61,24).tracks[0].reason,TrackReason::Lost);
    observe(240,true,60,60);
    EXPECT_EQ(observe(250,false,59,1000).tracks[0].reason,TrackReason::Lost);
    ASSERT_EQ(observe(280,true,20,60).tracks[0].status,TrackStatus::PositionOnly);
    EXPECT_EQ(observe(290,false,55,55).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, StraightRechecksOneFarVehicleWithoutDroppingTheRangedPedestrian) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection person{0,.91,1530,650,1580,820};
    const ImageDetection far{2,.64,1345.78,654.39,1370.8,667.63};
    const auto observe=[&](unsigned i,unsigned count,double edge) {
        prepare(i);
        paint(10,person);
        // 8 m/s at 25 m gives a 41 pixel margin on each side at 100 ms.
        paint(100.,ImageDetection{2,.64,1304,613,1412,709});
        encode(pixels.data()+(613*kNative2kWidth+1304)*4,edge);
        rgb.count=count;
        rgb.detections[0]=person;
        rgb.detections[1]=far;
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    const auto first=observe(140,2,80);
    ASSERT_EQ(first.tracks[1].reason,TrackReason::OutsideRange);
    const auto next=observe(150,1,75);
    ASSERT_EQ(next.count,1U);
    EXPECT_EQ(next.tracks[0].track_id,first.tracks[0].track_id);
    EXPECT_EQ(next.tracks[0].observations,2U);
    observe(160,2,70);
    EXPECT_EQ(observe(170,1,24).tracks[1].reason,TrackReason::Lost);
    observe(200,2,65);
    EXPECT_EQ(observe(210,1,0).tracks[1].reason,TrackReason::Lost);
    observe(240,2,60);
    const auto both_lost=observe(250,0,60);
    ASSERT_EQ(both_lost.count,2U);
    EXPECT_EQ(both_lost.tracks[0].reason,TrackReason::Lost);
    EXPECT_EQ(both_lost.tracks[1].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, ExpandedVehicleCheckIsBoundedAndNeverCropsTheLastPixel) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection moving{2,.86,1200,660,1360,787};
    const auto observe=[&](unsigned index,unsigned width,double edge) {
        prepare(index);
        pixels=background;
        paint(70.,ImageDetection{2,.7,1376,608,1944,725});
        paint(14.+(index-140)*.036,moving);
        encode(pixels.data()+(724*kNative2kWidth+1533)*4,edge);
        rgb.count=width?2:1;
        rgb.detections[0]=moving;
        rgb.detections[1]={2,.7,1417,649,1417.+width,684};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,0,70);
    observe(150,0,70);
    observe(160,0,70);
    ASSERT_EQ(observe(170,76,70).tracks[1].reason,TrackReason::OutsideRange);
    EXPECT_EQ(observe(180,0,70).count,1U); // 158 x 117 = 18,486 rays.
    observe(190,76,70);
    EXPECT_EQ(observe(200,0,24).tracks[1].reason,TrackReason::Lost);
    ASSERT_EQ(observe(220,200,70).tracks[1].reason,TrackReason::OutsideRange);
    EXPECT_EQ(observe(230,0,70).tracks[1].reason,TrackReason::Lost); // 32,994 rays.
}

TEST_F(MetricWorld, OnlyTheMotionMarginCanIntersectAnIndependentlyTrackedLead) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    const auto observe=[&](unsigned index,bool far,unsigned u=0,double range=0.) {
        prepare(index);
        pixels=background;
        paint(70.,ImageDetection{2,.7,1331,615,1432,712});
        paint(14.+(index-140)*.036,vehicle);
        if(u)encode(pixels.data()+(665*kNative2kWidth+u)*4,range);
        rgb.count=far?2:1;
        rgb.detections[0]=vehicle;
        rgb.detections[1]={2,.7,1372,656,1391,671};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,false);
    observe(150,false);
    observe(160,false);
    ASSERT_EQ(observe(170,true).tracks[1].reason,TrackReason::OutsideRange);
    const auto kept=observe(180,false);
    ASSERT_EQ(kept.count,1U);
    EXPECT_EQ(kept.tracks[0].observations,5U);
    EXPECT_EQ(kept.corridor.status,CorridorStatus::DetectedObject);
    observe(190,true);
    EXPECT_EQ(observe(200,false,1335,10.).tracks[1].reason,TrackReason::Lost);
    observe(220,true);
    EXPECT_EQ(observe(230,false,1375,17.3).tracks[1].reason,TrackReason::Lost);
    observe(250,true);
    EXPECT_EQ(observe(260,false,1365,18.4).tracks[1].reason,TrackReason::Lost);
    observe(280,true);
    EXPECT_EQ(observe(290,false,1340,0).tracks[1].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, EmptyDetectionCanOnlyCorroborateOneBlockingCellWithoutRenewingTheCar) {
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    const auto observe=[&](MetricWorldModel& straight,unsigned index,double range,bool detected,bool missing_ray=false) {
        prepare(index);
        pixels=background;
        paint(range,vehicle);
        if(missing_ray)encode(pixels.data()+(733*kNative2kWidth+1280)*4,0.);
        rgb.count=detected?1:0;
        rgb.detections[0]=vehicle;
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    for(unsigned round=0;round<3;++round) {
        MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
        ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
        const unsigned start=140+round*70;
        for(unsigned i=0;i<3;++i)observe(straight,start+10*i,14.+.36*i,true);
        const auto prior=observe(straight,start+30,15.08,true);
        ASSERT_EQ(prior.corridor.status,CorridorStatus::DetectedObject);
        const auto lost=observe(straight,start+40,round==1?14.:15.44,false,round==2);
        ASSERT_EQ(lost.count,1U);
        EXPECT_EQ(lost.corridor.status,CorridorStatus::UnassociatedObject);
        EXPECT_EQ(lost.tracks[0].status,TrackStatus::Unavailable);
        EXPECT_EQ(lost.tracks[0].reason,round==0?TrackReason::DepthConfirmedLoss:TrackReason::Lost);
        EXPECT_EQ(lost.tracks[0].source_ns,prior.tracks[0].source_ns);
        EXPECT_EQ(lost.tracks[0].expires_ns,prior.tracks[0].expires_ns);
        EXPECT_EQ(observe(straight,start+50,15.80,false).count,0U);
    }
}

TEST_F(MetricWorld, ExpiredDuplicateDoesNotCountAsASecondCarDuringDetectorLoss) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    for(unsigned i=0;i<=6;++i) {
        // The duplicate from exposure 3 lives for one ns into exposure 5.
        // It has expired by the admission of that pair and by exposure 6.
        prepare(140+i*10,i>=5?1:0);
        pixels=background;
        paint(14.+i*.36,vehicle);
        rgb.count=i==6?0:(i==3?2:1);
        rgb.detections[0]=vehicle;
        rgb.detections[1]={7,.65,1199,660,1361,787};
        ASSERT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        const auto view=straight.snapshot(now.source_ns);
        if(i==3 || i==4) {
            ASSERT_EQ(view.count,2U);
            EXPECT_EQ(view.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
        }
        if(i==5) { EXPECT_EQ(view.count,1U); }
        if(i==6) {
            ASSERT_EQ(view.count,1U);
            EXPECT_EQ(view.tracks[0].reason,TrackReason::DepthConfirmedLoss);
            EXPECT_EQ(view.tracks[0].source_ns,base+1900*ms-1);
            EXPECT_EQ(view.tracks[0].expires_ns,base+2100*ms-1);
        }
    }
}

TEST_F(MetricWorld, MotionCanFollowAVehicleClassChangeOnlyOnTheSameMeasuredSurface) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const auto observe=[&](unsigned index,unsigned category,double range) {
        prepare(index);
        pixels=background;
        rgb.count=1;
        rgb.detections[0]={category,.83,1200,660,1360,787};
        paint(range,rgb.detections[0]);
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,2,14.);
    observe(150,2,14.36);
    const auto car_scene=observe(160,2,14.72);
    ASSERT_EQ(car_scene.tracks[0].status,TrackStatus::PositionVelocity);
    const auto truck=observe(170,7,15.08);
    ASSERT_EQ(truck.count,1U);
    EXPECT_NE(truck.tracks[0].track_id,car_scene.tracks[0].track_id);
    EXPECT_EQ(truck.tracks[0].class_id,7U);
    EXPECT_EQ(truck.tracks[0].observations,4U);
    EXPECT_EQ(truck.tracks[0].source_ns,truck.capture.source_ns);
    EXPECT_NEAR(truck.tracks[0].velocity_world_mps.x,3.6,.05);
    const auto restored=observe(180,2,15.44);
    ASSERT_EQ(restored.count,1U);
    EXPECT_EQ(restored.tracks[0].observations,5U);
    EXPECT_EQ(restored.tracks[0].class_id,2U);
    const auto wrong_depth=observe(190,7,14.);
    ASSERT_EQ(wrong_depth.count,2U);
    EXPECT_EQ(wrong_depth.tracks[0].status,TrackStatus::PositionOnly);
    EXPECT_EQ(wrong_depth.tracks[1].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, ANewDistantIdDoesNotReplaceProofAboutALostIdWhileFollowing) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1347,787};
    const auto observe=[&](unsigned index,bool narrow,double edge) {
        prepare(index);
        pixels=background;
        paint(70.,ImageDetection{2,.7,1353,614,1493,723});
        paint(14.+(index-140)*.036,vehicle);
        encode(pixels.data()+(722*kNative2kWidth+1492)*4,edge);
        rgb.count=2;
        rgb.detections[0]=vehicle;
        rgb.detections[1]=narrow?ImageDetection{2,.7,1394,662,1416,681}:
                                 ImageDetection{2,.7,1394,655,1452,682};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,false,70);
    observe(150,false,70);
    observe(160,false,70);
    const auto initial=observe(170,false,70);
    const auto changed=observe(180,true,70);
    ASSERT_NE(initial.tracks[1].track_id,changed.tracks[1].track_id);
    ASSERT_EQ(changed.count,2U);
    EXPECT_EQ(changed.tracks[1].reason,TrackReason::OutsideRange);
    observe(190,false,70);
    const auto blocked=observe(200,true,12);
    ASSERT_EQ(blocked.count,3U);
    EXPECT_EQ(blocked.tracks[2].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, RechecksOnlyOneCentralFarLossAndPreservesPeripheralExpiry) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    const auto observe=[&](unsigned index,double other) {
        prepare(index);
        pixels=background;
        paint(70.,ImageDetection{2,.7,1331,615,1432,712});
        paint(14.+(index-140)*.036,vehicle);
        rgb.count=other?3:1;
        rgb.detections[0]=vehicle;
        if(other) {
            rgb.detections[1]={2,.7,other,650,other+40,674};
            paint(80.,rgb.detections[1]);
            rgb.detections[2]={2,.8,1372,656,1391,671};
        }
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,0);
    observe(150,0);
    observe(160,0);
    const auto first=observe(170,2414);
    ASSERT_EQ(first.tracks[1].reason,TrackReason::OutsideRange);
    ASSERT_EQ(first.tracks[2].reason,TrackReason::OutsideRange);
    const auto next=observe(180,0);
    ASSERT_EQ(next.count,2U);
    EXPECT_EQ(next.tracks[1].reason,TrackReason::Lost);
    EXPECT_EQ(next.tracks[1].track_id,first.tracks[1].track_id);
    EXPECT_EQ(next.tracks[1].expires_ns,first.tracks[1].expires_ns);
    observe(190,0);
    observe(200,1130);
    const auto both=observe(210,0);
    ASSERT_EQ(both.count,3U);
    EXPECT_EQ(both.tracks[1].reason,TrackReason::Lost);
    EXPECT_EQ(both.tracks[2].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, FarLabelDoesNotSplitAMeasuredCarAndTruckSurface) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    const ImageDetection far{2,.72,1372,656,1391,671};
    const auto observe=[&](unsigned index,bool distant,bool truck) {
        prepare(index);
        pixels=background;
        paint(70.,ImageDetection{2,.7,1331,615,1432,712});
        paint(14.+(index-140)*.036,vehicle);
        rgb.count=1;
        rgb.detections[0]=vehicle;
        if(distant)rgb.detections[rgb.count++]=far;
        if(truck)rgb.detections[rgb.count++]={7,.65,1199,660,1361,787};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,true,false);
    observe(150,true,false);
    observe(160,true,false);
    const auto all=observe(170,true,true);
    ASSERT_EQ(all.count,3U);
    ASSERT_EQ(all.tracks[1].reason,TrackReason::OutsideRange);
    ASSERT_EQ(all.tracks[2].reason,TrackReason::CoincidentVehicleLabel);
    const auto pair_only=observe(180,false,true);
    ASSERT_EQ(pair_only.count,2U);
    EXPECT_EQ(pair_only.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    observe(190,true,true);
    const auto without_truck=observe(200,true,false);
    ASSERT_EQ(without_truck.count,3U);
    EXPECT_EQ(without_truck.tracks[1].reason,TrackReason::OutsideRange);
    EXPECT_EQ(without_truck.tracks[2].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(without_truck.tracks[2].status,TrackStatus::Unavailable);
    const auto combined=observe(210,true,true);
    ASSERT_EQ(combined.tracks[2].reason,TrackReason::CoincidentVehicleLabel);
    const auto car_only=observe(220,false,false);
    ASSERT_EQ(car_only.count,2U);
    const auto& duplicate=car_only.tracks[1];
    EXPECT_EQ(duplicate.reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(duplicate.status,TrackStatus::Unavailable);
    EXPECT_EQ(duplicate.track_id,combined.tracks[2].track_id);
    EXPECT_EQ(duplicate.expires_ns,combined.tracks[2].expires_ns);
}

TEST_F(MetricWorld, TruckLabelMustShareTheMeasuredMovingCarBeforeAndAfterLoss) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    const auto observe=[&](unsigned index,double range,double shift,bool truck) {
        prepare(index);
        pixels=background;
        paint(range,vehicle);
        rgb.count=truck?2:1;
        rgb.detections[0]=vehicle;
        rgb.detections[1]={7,.65,1199+shift,660,1361+shift,787};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,14.,0,false);
    observe(150,14.36,0,false);
    observe(160,14.72,0,false);
    const auto both=observe(170,15.08,0,true);
    ASSERT_EQ(both.corridor.status,CorridorStatus::DetectedObject);
    ASSERT_EQ(both.count,2U);
    ASSERT_EQ(both.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    const auto single=observe(180,15.44,0,false);
    ASSERT_EQ(single.count,2U);
    EXPECT_EQ(single.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(single.tracks[1].expires_ns,both.tracks[1].expires_ns);
    EXPECT_EQ(single.tracks[1].status,TrackStatus::Unavailable);
    EXPECT_EQ(observe(190,15.80,0,false).count,1U);
    EXPECT_NE(observe(200,16.16,32,true).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(observe(210,16.52,0,false).tracks[1].reason,TrackReason::Lost);
    observe(220,16.88,0,false);
    ASSERT_EQ(observe(230,17.24,0,true).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(observe(240,18.15,0,false).tracks[1].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, LongStraightUsesOnlyLabelsStillAliveWhenDepthIsAdmitted) {
    MetricWorldModel model({},MetricCorridorProfile::LongStraightFixture);
    ASSERT_TRUE(model.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    const auto observe=[&](unsigned index,bool truck,std::uint64_t early_ns=0) {
        prepare(index,early_ns);
        pixels=background;
        paint(14.,vehicle);
        rgb.count=truck?2:1;
        rgb.detections[0]=vehicle;
        rgb.detections[1]={7,.65,1199,660,1361,787};
        EXPECT_TRUE(model.ingest(rgb,pair,depth,now,loc));
        return model.snapshot(now.source_ns);
    };
    observe(140,false);observe(150,false);observe(160,false);
    const auto first=observe(170,true);
    ASSERT_EQ(first.count,2U);
    ASSERT_EQ(observe(180,false).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    // One ns left at exposure, expired by the time the pair is available.
    const auto renewed=observe(190,true,1);
    ASSERT_EQ(renewed.count,2U);
    EXPECT_EQ(renewed.capture.source_ns+1,first.tracks[1].expires_ns);
    EXPECT_LT(first.tracks[1].expires_ns,renewed.admitted_ns);
    EXPECT_NE(renewed.tracks[1].track_id,first.tracks[1].track_id);
    EXPECT_EQ(renewed.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    const auto lost=observe(200,false,1);
    ASSERT_EQ(lost.count,2U);
    EXPECT_EQ(lost.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(lost.tracks[1].expires_ns,renewed.tracks[1].expires_ns);
}

TEST_F(MetricWorld, ADisappearingCarNeedsTwoCoincidentSurfacesAndFreshDepth) {
    unsigned offset=0;
    const auto run=[&](double shift,double distance,bool duplicate) {
        MetricWorldModel model({},MetricCorridorProfile::LongStraightFixture);
        EXPECT_TRUE(model.start_session({42,7,1,base,base},pair));
        const ImageDetection car{2,.9,1236,655,1322,734};
        const auto start=offset;
        offset+=100;
        for(unsigned tick=140;tick<=190;tick+=10) {
            prepare(start+tick);
            pixels=background;
            paint(tick==190?distance:26.,{2,.9,1237,656,1321,733});
            rgb.count=tick==180 && duplicate?2:1;
            rgb.detections[0]=car;
            rgb.detections[1]={2,.8,1235,655,1323,734};
            if(tick==190)rgb.detections[0]={2,.8,1234+shift,655,1324+shift,735};
            EXPECT_TRUE(model.ingest(rgb,pair,depth,now,loc));
        }
        return model.snapshot(now.source_ns);
    };
    const auto replaced=run(0.,26.,true);
    ASSERT_EQ(replaced.count,2U);
    EXPECT_EQ(replaced.tracks[0].observations,2U);
    const auto& lost=replaced.tracks[1];
    EXPECT_EQ(lost.status,TrackStatus::Unavailable);
    EXPECT_EQ(lost.reason,TrackReason::DuplicateCarLoss) << int(replaced.corridor.status) << " " << replaced.corridor.clear_to_m << " " << replaced.corridor.first_obstacle_m.value_or(-1);
    EXPECT_EQ(lost.expires_ns,lost.source_ns+200*ms);
    EXPECT_EQ(lost.frame,181U);
    EXPECT_NE(run(8.,26.,true).tracks[1].reason,TrackReason::DuplicateCarLoss);
    EXPECT_NE(run(0.,25.6,true).tracks[1].reason,TrackReason::DuplicateCarLoss);
    EXPECT_NE(run(0.,26.,false).tracks[0].reason,TrackReason::DuplicateCarLoss);
}

TEST_F(MetricWorld, LongStraightRequiresContinuingCarAndMatchingTruckMotion) {
    MetricWorldModel straight({},MetricCorridorProfile::LongStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const ImageDetection vehicle{2,.86,1200,660,1360,787};
    const auto observe=[&](unsigned index,double range,double shift,bool truck) {
        prepare(index);
        pixels=background;
        paint(range,vehicle);
        rgb.count=truck?2:1;
        rgb.detections[0]=vehicle;
        rgb.detections[1]={7,.65,1199+shift,660,1361+shift,787};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,14.,0,false);
    observe(150,14.,0,false);
    observe(160,14.,0,false);
    const auto both=observe(170,14.,0,true);
    ASSERT_EQ(both.count,2U);
    ASSERT_EQ(both.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    const auto single=observe(180,14.,0,false);
    ASSERT_EQ(single.count,2U);
    EXPECT_EQ(single.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(single.tracks[1].expires_ns,both.tracks[1].expires_ns);
    EXPECT_EQ(single.tracks[1].status,TrackStatus::Unavailable);
    EXPECT_EQ(observe(190,14.,0,false).count,1U);
    EXPECT_NE(observe(200,14.,32,true).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(observe(210,14.,0,false).tracks[1].reason,TrackReason::Lost);
    observe(220,14.,0,false);
    ASSERT_EQ(observe(230,14.,0,true).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(observe(240,14.7,0,false).tracks[1].reason,TrackReason::Lost);
    observe(300,14.,0,false);
    observe(310,14.3,0,false);
    observe(320,14.6,0,false);
    observe(330,14.9,0,true);
    ASSERT_EQ(observe(340,15.2,0,true).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(observe(350,15.5,0,false).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    observe(360,15.8,0,false);
    observe(370,16.1,0,true);
    observe(380,16.4,0,true);
    const auto confirmed=observe(390,16.7,0,true);
    ASSERT_EQ(confirmed.tracks[1].status,TrackStatus::PositionVelocity);
    ASSERT_EQ(confirmed.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    const auto loss=observe(400,17.,0,false);
    EXPECT_EQ(loss.tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(loss.tracks[1].expires_ns,confirmed.tracks[1].expires_ns);
    observe(410,17.3,0,false);
    observe(420,17.6,0,true);
    observe(430,17.9,30,true); // box drift breaks the preceding match
    EXPECT_NE(observe(440,18.2,0,true).tracks[1].reason,TrackReason::CoincidentVehicleLabel);
    EXPECT_EQ(observe(450,18.5,0,false).tracks[1].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, LoneRoadVehicleRequiresFullWidthAndVerticalMarginOnTheFlatStraight) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const auto observe=[&](unsigned i,unsigned count,double edge) {
        prepare(i);
        // 100 ms at 25 m projects to 41 pixels laterally and 21 vertically.
        paint(70.,ImageDetection{2,.7,1208,638,1340,724});
        encode(pixels.data()+(638*kNative2kWidth+1208)*4,edge);
        rgb.count=count;
        rgb.detections[0]={2,.7,1249.91,659.02,1298.85,702.2};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    ASSERT_EQ(observe(140,1,70).tracks[0].reason,TrackReason::OutsideRange);
    EXPECT_EQ(observe(150,0,70).count,0U);
    observe(160,1,70);
    EXPECT_EQ(observe(170,0,24).tracks[0].reason,TrackReason::Lost);
    observe(200,1,70);
    EXPECT_EQ(observe(210,0,0).tracks[0].reason,TrackReason::Lost);
    observe(240,1,70);
    EXPECT_EQ(observe(250,0,1000).tracks[0].reason,TrackReason::Lost);
}

TEST_F(MetricWorld, CarriedLossDoesNotCountAsANewDisappearance) {
    MetricWorldModel straight({},MetricCorridorProfile::WideStraightFixture);
    ASSERT_TRUE(straight.start_session({42,7,1,base,base},pair));
    const auto observe=[&](unsigned i,unsigned count,double edge) {
        prepare(i);
        paint(80.,ImageDetection{0,.72,1168,647,1216,716});
        encode(pixels.data()+(647*kNative2kWidth+1168)*4,edge);
        paint(80.,ImageDetection{2,.65,1717,633,1777,665});
        rgb.count=count;
        rgb.detections[0]={0,.72,1184,663,1200,700};
        rgb.detections[1]={2,.65,1717,633,1777,665};
        EXPECT_TRUE(straight.ingest(rgb,pair,depth,now,loc));
        return straight.snapshot(now.source_ns);
    };
    observe(140,2,80);
    const auto first_loss=observe(150,1,80);
    ASSERT_EQ(first_loss.count,2U);
    EXPECT_EQ(first_loss.tracks[1].reason,TrackReason::Lost);
    // The car's own expiry is unchanged. Only the person disappeared now.
    const auto next=observe(160,0,75);
    EXPECT_TRUE(next.detector_empty);
    EXPECT_EQ(next.count,0U);
    observe(190,2,80);
    observe(200,1,80);
    const auto near=observe(210,0,10);
    ASSERT_EQ(near.count,1U);
    EXPECT_EQ(near.tracks[0].reason,TrackReason::Lost);
    EXPECT_EQ(near.tracks[0].class_id,0U);
}

TEST_F(MetricWorld, WideFixtureRequiresBothAdditionalDepthColumns) {
    MetricWorldModel wide({},MetricCorridorProfile::WideFlatFixture);
    ASSERT_TRUE(wide.start_session({42,7,1,base,base},pair));
    prepare(140);
    ASSERT_TRUE(wide.ingest(rgb,pair,depth,now,loc));
    const auto clear=wide.snapshot(now.source_ns).corridor;
    EXPECT_DOUBLE_EQ(clear.half_width_m,1.45);
    EXPECT_EQ(clear.supported_ground_cells,161U);
    EXPECT_EQ(clear.status,CorridorStatus::ClearObserved);
    prepare(150);
    const MetricCalibration calibration;
    const auto outer=project_to_image(calibration,{clear.near_blind_m+.5,1.39,calibration.ground_z_m});
    ASSERT_TRUE(outer);
    const auto u=static_cast<unsigned>(outer->u),v=static_cast<unsigned>(outer->v);
    encode(pixels.data()+(v*kNative2kWidth+u)*4,1000);
    ASSERT_TRUE(wide.ingest(rgb,pair,depth,now,loc));
    const auto unsupported=wide.snapshot(now.source_ns).corridor;
    EXPECT_EQ(unsupported.status,CorridorStatus::InsufficientSupport);
    EXPECT_DOUBLE_EQ(unsupported.clear_to_m,clear.near_blind_m);
    ASSERT_TRUE(ingest(false));
    EXPECT_EQ(world.snapshot(now.source_ns).corridor.status,CorridorStatus::ClearObserved);
}

TEST_F(MetricWorld, NanoShadowRequiresItsOwnModelCalibrationAndRegisteredDepthLayout) {
    const auto profile=MetricCameraProfile::Nano960Shadow;
    const auto camera=camera_contract(profile);
    MetricWorldModel shadow(metric_calibration(profile),MetricCorridorProfile::Standard,profile);
    ASSERT_TRUE(shadow.start_session({42,7,1,base,base},pair));
    prepare(150);
    EXPECT_FALSE(shadow.ingest(rgb,pair,depth,now,loc));
    rgb.width=depth.width=camera.width;
    rgb.height=depth.height=camera.height;
    rgb.candidate=camera.candidate;
    rgb.calibration_revision=depth.revision=camera.revision;
    depth.bytes=std::size_t(camera.width)*camera.height*4;
    std::vector<std::uint8_t> compact(depth.bytes);
    depth.bgra=compact.data();
    EXPECT_FALSE(shadow.ingest(rgb,pair,depth,now,loc));
    rgb.model_hash=camera.model;
    EXPECT_FALSE(world.ingest(rgb,pair,depth,now,loc));
    ASSERT_TRUE(shadow.ingest(rgb,pair,depth,now,loc));
    EXPECT_EQ(shadow.snapshot(now.source_ns).capture.source_ns,rgb.source_ns);
}
} // namespace
