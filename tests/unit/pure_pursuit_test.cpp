#include "pure_pursuit.hpp"
#include <gtest/gtest.h>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace stratadrive::central {
namespace {
constexpr std::uint64_t dt=20000000;
std::vector<RoutePoint> straight() {
    std::vector<RoutePoint> r;for(int i=0;i<=400;++i)r.push_back({i*.5,0});return r;
}
TEST(PurePursuit, OnlyFlatRoadOptInCanUseTheHigherSpeedRange) {
    for(auto mode:{PurePursuit::Profile::Reference,PurePursuit::Profile::CarlaFlat60}) {
        PurePursuit p(straight(),2.86,mode);
        ASSERT_TRUE(p.start_session(1,0));
        EXPECT_EQ(bool(p.step(dt,{1,1,dt,.1,0,0},60./3.6)),mode==PurePursuit::Profile::CarlaFlat60);
        EXPECT_FALSE(p.step(2*dt,{1,2,2*dt,.4,0,0},60.01/3.6));
    }
}
TEST(PurePursuit, FlatStopPreviewBoundsBothDirectionsWithoutAddingPhaseDelay) {
    constexpr double wheelbase=2.860470886230469;
    for(double speed:{0.,2.,10.,14.,60./3.6})for(double sign:{-1.,1.}) {
        PurePursuit p(straight(),wheelbase,PurePursuit::Profile::CarlaFlat60);
        ASSERT_TRUE(p.start_session(1,0));
        const auto out=p.step(dt,{1,1,dt,0,0,0},speed,20.,RoutePoint{20.,sign*.25});
        ASSERT_TRUE(out);
        const double wanted=.5/(400.+.25*.25);
        const double distance=speed*.25+speed*speed/3.;
        EXPECT_GT(sign*out->curvature_inv_m,0.);
        EXPECT_LE(std::abs(out->curvature_inv_m)*distance*distance/2,.20+1.e-12);
        EXPECT_EQ(out->limited,wanted*distance*distance/2>.20);
        if(!out->limited) { EXPECT_NEAR(sign*out->curvature_inv_m,wanted,1.e-15); }
        const auto centered=p.step(2*dt,{1,2,2*dt,.1,0,0},speed);
        ASSERT_TRUE(centered);
        EXPECT_DOUBLE_EQ(centered->curvature_inv_m,0.);
        EXPECT_FALSE(centered->limited);
    }
}
TEST(PurePursuit, StopPreviewIsExclusiveToTheFlatFixtureAndPreservesSlew) {
    for(auto mode:{PurePursuit::Profile::Reference,PurePursuit::Profile::CarlaWall100Hz}) {
        const auto period=mode==PurePursuit::Profile::Reference?dt:dt/2;
        PurePursuit p(straight(),2.86,mode);
        ASSERT_TRUE(p.start_session(1,0));
        const auto out=p.step(period,{1,1,period,0,0,0},10.,20.,RoutePoint{20.,.25});
        ASSERT_TRUE(out);
        EXPECT_FALSE(out->limited);
        EXPECT_NEAR(out->curvature_inv_m,.5/(400.+.25*.25),1.e-15);
    }
    PurePursuit p(straight(),2.86,PurePursuit::Profile::CarlaFlat60);
    ASSERT_TRUE(p.start_session(1,0));
    const auto left=p.step(dt,{1,1,dt,0,0,0},0.,2.,RoutePoint{2.,1.});
    ASSERT_TRUE(left);
    EXPECT_NEAR(std::atan(2.86*left->curvature_inv_m),.02,1.e-12);
    const auto right=p.step(2*dt,{1,2,2*dt,.1,0,0},60./3.6,2.,RoutePoint{2.,-1.});
    ASSERT_TRUE(right);
    EXPECT_TRUE(right->limited);
    EXPECT_NEAR(right->curvature_inv_m,0.,1.e-15);
}
TEST(PurePursuit, LatePoseLeavesTheScheduledControlGridIntact) {
    constexpr std::uint64_t ms=1000000;
    PurePursuit p(straight(),2.86,PurePursuit::Profile::CarlaWall100Hz);
    ASSERT_TRUE(p.start_session(1,0));
    ASSERT_TRUE(p.step(10*ms,{1,1,9*ms,.1,0,0},.5));
    const auto late=p.step(20*ms,{1,2,21*ms,.2,0,0},.5,
                           std::numeric_limits<double>::infinity(),std::nullopt,24*ms);
    ASSERT_TRUE(late);
    EXPECT_EQ(late->source_ns,21*ms);
    EXPECT_TRUE(p.step(30*ms,{1,3,29*ms,.3,0,0},.5));
}
TEST(PurePursuit, ActiveHandoffAcceptsOnlyTheSameOriginalPose) {
    constexpr std::uint64_t ms=1000000;
    PurePursuit p(straight(),2.86,PurePursuit::Profile::CarlaWall100Hz);
    ASSERT_TRUE(p.start_session(1,0));
    RoutePose pose{1,1,9*ms,.1,0,0};
    ASSERT_TRUE(p.step(10*ms,pose,.5));
    const auto next=p.step(20*ms,pose,.5,1.,RoutePoint{.5,.2},21*ms,true);
    ASSERT_TRUE(next);
    EXPECT_EQ(next->source_ns,9*ms);
    EXPECT_NEAR(std::atan(2.86*next->curvature_inv_m),.01,1e-12);
    pose.x_m+=.01;
    EXPECT_FALSE(p.step(30*ms,pose,.5,1.,RoutePoint{.5,.2},31*ms,true));
}
TEST(PurePursuit, StraightAndCorrectionSigns) {
    for(double offset:{-.02,0.,.02}) {
        PurePursuit p(straight(),2.86);ASSERT_TRUE(p.start_session(1,0));
        auto o=p.step(0,{1,0,0,0,offset,0},0);ASSERT_TRUE(o);
        EXPECT_DOUBLE_EQ(o->cross_track_m,offset);
        EXPECT_NEAR(o->curvature_inv_m, -2*offset/(16+offset*offset),1e-15);
    }
}
TEST(PurePursuit, CircleHasAnalyticCurvatureAndMirrors) {
    for(double sign:{-1.,1.}) {
        std::vector<RoutePoint> route;
        for(int i=0;i<=700;++i) {double a=i*.5/200;route.push_back({200*std::sin(a),sign*200*(1-std::cos(a))});}
        PurePursuit p(route,2.86);ASSERT_TRUE(p.start_session(1,0));
        const auto o=p.step(0,{1,1,0,0,0,0},30/3.6);ASSERT_TRUE(o);
        EXPECT_NEAR(o->curvature_inv_m,sign/200,1e-8);
        EXPECT_DOUBLE_EQ(o->lookahead_m,10);
    }
}
TEST(PurePursuit, AgeBoundaryAndFrozenSourceLatchUntilNewSession) {
    PurePursuit p(straight(),2.86);ASSERT_TRUE(p.start_session(1,0));
    ASSERT_TRUE(p.step(30000000,{1,1,0,0,0,0},0));
    EXPECT_FALSE(p.step(50000000,{1,2,0,0,0,0},0));EXPECT_TRUE(p.faulted());
    EXPECT_FALSE(p.step(70000000,{1,3,70000000,0,0,0},0));
    EXPECT_FALSE(p.start_session(1,70000000));ASSERT_TRUE(p.start_session(2,70000000));
    EXPECT_TRUE(p.step(70000000,{2,1,70000000,0,0,0},0));
}
TEST(PurePursuit, InvalidTimeIdentityGeometryAndInputsFailClosed) {
    for(int kind=0;kind<10;++kind) {
        PurePursuit p(straight(),2.86);ASSERT_TRUE(p.start_session(1,10));
        RoutePose pose{1,1,10,0,0,0};std::uint64_t now=10;double speed=0;
        switch(kind) {
            case 0:pose.epoch=2;break;case 1:pose.source_ns=11;break;
            case 2:pose.source_ns=9;break;case 3:now+=30000001;break;
            case 4:pose.x_m=3;break;case 5:pose.y_m=.301;break;
            case 6:pose.yaw_rad=.06;break;case 7:speed=-.01;break;
            case 8:pose.x_m=std::numeric_limits<double>::quiet_NaN();break;
            case 9:speed=12;break;
        }
        EXPECT_FALSE(p.step(now,pose,speed))<<kind;EXPECT_TRUE(p.faulted());
    }
}
TEST(PurePursuit, MissedTickDuplicateSequenceAndOffRouteAreRejected) {
    for(int kind=0;kind<3;++kind) {
        PurePursuit p(straight(),2.86);ASSERT_TRUE(p.start_session(1,0));
        ASSERT_TRUE(p.step(0,{1,1,0,0,0,0},0));
        RoutePose pose{1,2,dt,0,0,0};auto now=dt;
        if(kind==0)now+=dt;
        if(kind==1)pose.sequence=1;
        if(kind==2)pose.y_m=1.51;
        EXPECT_FALSE(p.step(now,pose,0));
    }
}
TEST(PurePursuit, RouteValidation) {
    EXPECT_THROW(PurePursuit({},2.86),std::invalid_argument);
    EXPECT_THROW(PurePursuit({{0,0},{0,0}},2.86),std::invalid_argument);
    EXPECT_THROW(PurePursuit({{0,0},{6,0}},2.86),std::invalid_argument);
    EXPECT_THROW(PurePursuit(straight(),0),std::invalid_argument);
    EXPECT_THROW(PurePursuit({{0,0},{1,std::numeric_limits<double>::infinity()}},2.86),std::invalid_argument);
}
TEST(PurePursuit, AngleSaturationAndSlewAreActiveInBothDirections) {
    for(double sign:{-1.,1.}) {
        PurePursuit p(straight(),2.86);ASSERT_TRUE(p.start_session(1,0));
        ASSERT_TRUE(p.step(0,{1,0,0,0,0,0},0));
        for(unsigned i=1;i<=20;++i) {
            const auto o=p.step(i*dt,{1,i,i*dt,0,sign,0},0);ASSERT_TRUE(o);
            EXPECT_NEAR(std::atan(2.86*o->curvature_inv_m),-sign*std::min(.02*i,.3),1e-14);
            EXPECT_TRUE(o->limited);
        }
    }
}
TEST(PurePursuit, HeadingWrapAndBackwardProgress) {
    auto route=straight();for(auto& point:route)point.x_m=-point.x_m;
    PurePursuit p(route,2.86);ASSERT_TRUE(p.start_session(1,0));
    constexpr double pi=3.14159265358979323846;
    ASSERT_TRUE(p.step(0,{1,0,0,0,0,pi},1));
    const auto o=p.step(dt,{1,1,dt,-1,0,-pi},1);ASSERT_TRUE(o);
    EXPECT_NEAR(o->heading_error_rad,0,1e-14);
    EXPECT_FALSE(p.step(2*dt,{1,2,2*dt,0,0,pi},1));
}
TEST(PurePursuit, KinematicCurveTrackingPreservesTwentyMillisecondContract) {
    std::vector<RoutePoint> route;
    for(int i=0;i<=1000;++i) {double a=i*.5/200;route.push_back({200*std::sin(a),200*(1-std::cos(a))});}
    PurePursuit p(route,2.86);ASSERT_TRUE(p.start_session(1,0));
    double x=0,y=.1,yaw=0,angle=0;
    for(unsigned i=0;i<1800;++i) {
        auto o=p.step(i*dt,{1,i,i*dt,x,y,yaw},30/3.6);ASSERT_TRUE(o)<<i;
        EXPECT_LT(std::abs(o->cross_track_m),.3);EXPECT_LT(std::abs(o->heading_error_rad),.053);
        const double next=std::atan(2.86*o->curvature_inv_m);
        EXPECT_LE(std::abs(next-angle),.02000000001);angle=next;
        x+=30/3.6*.02*std::cos(yaw);y+=30/3.6*.02*std::sin(yaw);yaw+=30/3.6*.02*o->curvature_inv_m;
    }
}
} // namespace
} // namespace stratadrive::central

TEST(CarlaController100Hz, SteeringSlewUsesTenMillisecondsAndHeldPoseDoesNotAdvance) {
    using namespace stratadrive::central;
    std::vector<RoutePoint> route;
    for(int i=0;i<100;++i)route.push_back({i*.5,0});
    PurePursuit p(std::move(route),2.86,PurePursuit::Profile::CarlaWall100Hz);
    ASSERT_TRUE(p.start_session(1,0));
    auto first=p.step(10000000,{1,1,9000000,0,.2,0},.5);
    ASSERT_TRUE(first);
    EXPECT_NEAR(std::atan(2.86*first->curvature_inv_m),-.01,1e-12);
    ASSERT_TRUE(p.hold_release(20000000));
    EXPECT_EQ(p.last_pose()->source_ns,9000000u);
    auto next=p.step(30000000,{1,2,29000000,.01,.2,0},.5);
    ASSERT_TRUE(next);
    EXPECT_NEAR(std::atan(2.86*next->curvature_inv_m),-.02,1e-12);
    EXPECT_FALSE(p.step(40000000,{1,2,29000000,.01,.2,0},.5));
}
