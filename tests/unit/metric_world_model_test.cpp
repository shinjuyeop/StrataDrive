#include "metric_world_model.hpp"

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
    void prepare(unsigned source_index) {
        while(next<=source_index+4) {
            const LocalizationStamp stamp{42,7,next+1,base+next*10*ms};
            LocalizationFrame sample{};
            sample.stamp=stamp;
            sample.imu=LocalizationImu{stamp,0,0};
            sample.wheel=LocalizationWheel{stamp,0};
            if(next%10==0)sample.gnss=LocalizationFix{stamp,.4,0};
            current=loc.step(sample);
            ++next;
        }
        const auto source=base+source_index*10*ms;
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
