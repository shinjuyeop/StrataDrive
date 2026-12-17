#include "plan_supervisor.hpp"
#include "wall_sample.hpp"

#include <gtest/gtest.h>
#include <algorithm>
#include <cmath>
#include <limits>

using namespace stratadrive::central;
namespace {
constexpr std::uint64_t now=1200000000;
LocalizationSnapshot pose(std::uint64_t frame,std::uint64_t time,double speed) {
    LocalizationSnapshot p;
    p.stamp={42,123,frame,time};
    p.status=LocalizationStatus::Valid;
    p.state[3]=speed;
    p.imu_ns=p.gnss_ns=p.wheel_ns=time;
    return p;
}
TEST(PlanningRoute, NearestSegmentMatchesExhaustiveSearchAtTiesAndReversals) {
    // Preserve the original roundoff and tie breaking at shared vertices.
    const auto check=[](const std::vector<RoutePoint>& points) {
        const PlanningRoute route(points,{2,1696,2.86,3.86,1.2,.94,true});
        auto p=pose(120,now,1);
        for(const auto& vertex:points)for(double dx:{-8.,-.25,-1.e-9,0.,1.e-9,.25,8.}) {
            for(double dy:{0.,.25,-1.5,2.}) {
                p.state[0]=vertex.x_m+dx;
                p.state[1]=vertex.y_m+dy;
                p.state[2]=.123;
                double best=1.e9,progress=0,arc=0;
                std::size_t segment=0;
                for(std::size_t i=0;i+1<points.size();++i) {
                    const auto x=points[i+1].x_m-points[i].x_m,y=points[i+1].y_m-points[i].y_m;
                    const auto angle=-std::atan2(y,x),next=arc+std::hypot(x,y);
                    const auto px=p.state[0]-points[i].x_m,py=p.state[1]-points[i].y_m;
                    const auto u=std::cos(angle)*px-std::sin(angle)*py;
                    const auto v=std::sin(angle)*px+std::cos(angle)*py;
                    const auto clamped=std::clamp(u,0.,next-arc);
                    const auto distance=std::hypot(u-clamped,v);
                    if(distance<best) {best=distance;progress=arc+clamped;segment=i;}
                    arc=next;
                }
                const auto nearest=route.project(p);
                EXPECT_EQ(nearest.segment,segment);
                EXPECT_DOUBLE_EQ(nearest.distance_m,best);
                EXPECT_DOUBLE_EQ(nearest.progress_m,progress);
            }
        }
    };
    check({{0,0},{1,2},{1,3},{2,1},{3,2},{5,3},{5,5}});
    check({{0,0},{1,2},{2,2},{1,0},{3,2},{5,3},{5,5}});
    check({{-999999,999998},{-999998,999999},{-999998,1000000},{-999997,999999}});
    std::vector<RoutePoint> curve;
    for(int i=0;i<=120;++i)curve.push_back({.5*i,std::sin(.13*i)});
    check(curve);
}

struct Fixture {
    PlanningRoute route{{{0,0},{4,0},{8,0},{12,0},{16,0},{20,0},{24,0}}, {2,1696,2.86,3.86,1.2,.94,true}};
    ClassicalPlanner planner{route};
    PlanGate gate{route};
    MetricWorldModel world;
    LocalizationSnapshot current=pose(120,now,1);
    LocalizationSnapshot capture=pose(116,now-40000000,1);
    MetricScene scene;
    AvailableForce force{42,2,now-20000000,now+50000000,5000,6000,0,200};
    PlanningInput input{now,current,scene,capture,force};
    PlanningLimits limits;
    Fixture() {
        scene.pair={1,2,3,4};scene.capture=capture.stamp;scene.revision=1;
        scene.status=MetricStatus::Observed;scene.admitted_ns=now;scene.expires_ns=capture.stamp.source_ns+200000000;
        scene.corridor={CorridorStatus::ClearObserved,4.99,24.99,25,1.25,{},100,100};
    }
};
TEST(ClassicalPlanner, UnrangedLossUsesTheSceneCameraBearing) {
    Fixture f;
    f.scene.count=1;
    auto& lost=f.scene.tracks[0];
    lost.track_id=1;lost.class_id=2;
    lost.status=TrackStatus::Unavailable;lost.reason=TrackReason::Lost;
    lost.frame=f.scene.capture.frame-7;lost.source_ns=f.scene.capture.source_ns-70000000;
    lost.expires_ns=lost.source_ns+200000000;
    for(auto profile:{MetricCameraProfile::Nano960Shadow,MetricCameraProfile::Reference2k}) {
        const auto camera=camera_contract(profile);
        f.scene.revision=camera.revision;
        const double width=camera.width;
        lost.image_box={2,.9,.47*width,220,.53*width,240};
        EXPECT_EQ(f.route.limits(f.input,f.world).reason,PlanReason::Coverage) << width;
        lost.image_box={2,.9,.72*width,220,.86*width,240};
        EXPECT_EQ(f.route.limits(f.input,f.world).reason,PlanReason::None) << width;
    }
}

TEST(ClassicalPlanner, CurvedLaneBoundsSpeedAndRequiresObservedStoppingFootprint) {
    std::vector<RoutePoint> points;
    for(unsigned i=0;i<=560;++i) {
        const double angle=.5*i/180.;
        points.push_back({180.*std::sin(angle),180.*(1-std::cos(angle))});
    }
    PlannerRouteConfig config;
    config.mass_kg=1696;
    config.speed_cap_mps=3.;
    config.closed_fixture_near_field=true;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    config.revision=PlannerRouteConfig::kCurveRevision;
    const PlanningRoute route(points,config);
    const ClassicalPlanner planner(route);
    Fixture f;
    f.current.state[3]=f.capture.state[3]=3.;
    f.capture.state[0]=-.12;
    EXPECT_FALSE(planner.plan(f.input,f.world,1,f.limits));
    f.scene.corridor.half_width_m=1.45;
    f.scene.corridor.total_ground_cells=f.scene.corridor.supported_ground_cells=23*7;
    auto plan=planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(plan);
    EXPECT_DOUBLE_EQ(plan->target_speed_mps,3.);
    PlanReason reason{};
    PlanGate gate(route);
    ASSERT_TRUE(gate.evaluate(*plan,f.input,f.world,reason)) << unsigned(reason);
    PlanGate second(route);
    f.capture.state[1]=-.25;
    EXPECT_FALSE(second.evaluate(*plan,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Coverage);
    config.speed_cap_mps=20./3.6;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    config.speed_cap_mps=3.;
    points[400].y_m+=.05;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
}

std::vector<RoutePoint> straight20_points() {
    std::vector<RoutePoint> points;
    for(unsigned i=0;i<=720;++i)
        points.push_back({178.5158233642578+.5*i,-251.58651733398438-.122802734375*(i/720.)});
    return points;
}
TEST(ClassicalPlanner, CurvePreviewSlowsBeforeEntryAndPreservesTheIndependentStopCheck) {
    std::vector<RoutePoint> points;
    for(unsigned i=0;i<=841;++i) {
        const double t=double(i)/720.;
        points.push_back({178.5158233642578+359.99998474121094*t,-251.58651733398438-.122802734375*t});
    }
    const auto turn=points.back();
    for(unsigned i=1;i<=69;++i) {
        const double theta=.55*i/104.;
        points.push_back({turn.x_m+104.*std::sin(theta),turn.y_m+104.*(1-std::cos(theta))});
    }
    PlannerRouteConfig config;
    config.mass_kg=1696;
    config.speed_cap_mps=40./3.6;
    config.closed_fixture_near_field=true;
    config.revision=PlannerRouteConfig::kBend40Revision;
    const PlanningRoute route(points,config);
    const ClassicalPlanner planner(route);
    Fixture f;
    f.scene.corridor={CorridorStatus::ClearObserved,4.9886322021484375,82.9886322021484375,
                      82.9886322021484375,1.65,{},702,702};
    const auto set=[&](unsigned index,double speed) {
        const double yaw=index<841?-.000341:.55*(index-841)/104.;
        f.current.state={points[index].x_m,points[index].y_m,yaw,speed,0};
        f.capture.state=f.current.state;
        f.capture.state[0]-=speed*.04*std::cos(yaw);
        f.capture.state[1]-=speed*.04*std::sin(yaw);
    };
    set(540,11.);
    EXPECT_NEAR(route.limits(f.input,f.world).speed_cap_mps,40./3.6-.10,1e-6);
    set(700,11.);
    const auto approach=planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(approach);
    EXPECT_LT(f.limits.speed_cap_mps,9.);
    EXPECT_GT(f.limits.speed_cap_mps,8.);
    EXPECT_LT(approach->target_speed_mps,11.);
    {
        PlanReason why{};
        const auto gate=PlanGate(route).evaluate(*approach,f.input,f.world,why);
        ASSERT_TRUE(gate);
        EXPECT_LT(gate->tracking_speed_at(f.input.now_ns,11.,f.limits),gate->speed_at(f.input.now_ns));
        EXPECT_DOUBLE_EQ(gate->tracking_speed_at(f.input.now_ns,7.,f.limits),7.);
        set(782,7.8);
        f.scene.status=MetricStatus::Incomplete;
        f.scene.reason=MetricReason::UnassociatedObstacle;
        auto& c=f.scene.corridor;
        c.status=CorridorStatus::UnassociatedObject;
        c.first_obstacle_m=81.9;
        c.clear_to_m=46.9;
        const auto distant=planner.plan(f.input,f.world,4,f.limits);
        ASSERT_TRUE(distant);
        EXPECT_TRUE(PlanGate(route).evaluate(*distant,f.input,f.world,why));
        EXPECT_LT(f.limits.clear_m,33.);
        c.first_obstacle_m=65.;
        EXPECT_EQ(route.limits(f.input,f.world).reason,PlanReason::Clearance);
        c.first_obstacle_m=c.clear_to_m;
        EXPECT_EQ(route.limits(f.input,f.world).reason,PlanReason::Coverage);
        c.first_obstacle_m=81.9;
        c.clear_to_m=24.;
        EXPECT_EQ(route.limits(f.input,f.world).reason,PlanReason::Clearance);
        set(825,2.3);
        c.first_obstacle_m=55.;
        c.clear_to_m=19.;
        const auto recovery=planner.plan(f.input,f.world,5,f.limits);
        ASSERT_TRUE(recovery);
        auto approved=PlanGate(route).evaluate(*recovery,f.input,f.world,why);
        ASSERT_TRUE(approved);
        const auto when=f.input.now_ns;
        const auto scheduled=approved->speed_at(when);
        EXPECT_GT(approved->tracking_speed_at(when,11.,f.limits),scheduled+.1);
        EXPECT_DOUBLE_EQ(approved->tracking_speed_at(when,1.,f.limits),1.);
        c.first_obstacle_m=31.;
        const auto closing=route.limits(f.input,f.world);
        ASSERT_EQ(closing.reason,PlanReason::None);
        EXPECT_DOUBLE_EQ(approved->tracking_speed_at(when,11.,closing),scheduled);
        c.first_obstacle_m=55.;
        c.clear_to_m=10.;
        auto short_road=route.limits(f.input,f.world);
        ASSERT_EQ(short_road.reason,PlanReason::None);
        EXPECT_DOUBLE_EQ(approved->tracking_speed_at(when,11.,short_road),scheduled);
        c.status=CorridorStatus::ClearObserved;
        c.clear_to_m=c.far_limit_m;
        c.first_obstacle_m.reset();
        f.scene.status=MetricStatus::Observed;
        f.scene.reason=MetricReason::None;
    }
    set(853,2.7);
    const auto turn_plan=planner.plan(f.input,f.world,2,f.limits);
    ASSERT_TRUE(turn_plan);
    EXPECT_LT(f.limits.speed_cap_mps,3.);
    EXPECT_GT(f.limits.speed_cap_mps,2.5);
    PlanReason reason{};
    EXPECT_TRUE(PlanGate(route).evaluate(*turn_plan,f.input,f.world,reason));
    set(853,7.);
    const auto late=planner.plan(f.input,f.world,3,f.limits);
    ASSERT_TRUE(late);
    EXPECT_FALSE(PlanGate(route).evaluate(*late,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Coverage);
    points[850].x_m+=.06;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
}
TEST(ClassicalPlanner, FlatRoadProbeNeedsAnEntireStopAtSixtyAndRejectsOtherGeometry) {
    std::vector<RoutePoint> points;
    for(unsigned i=0;i<=2000;++i)points.push_back({25.+i*.5,-1.8});
    PlannerRouteConfig config;
    const double v=60./3.6;
    config.mass_kg=1696;
    config.speed_cap_mps=v;
    config.closed_fixture_near_field=true;
    config.revision=PlannerRouteConfig::kStraight40Revision;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    config.revision=PlannerRouteConfig::kFlat60Revision;
    points[1999].y_m+=.01;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    points[1999].y_m-=.01;
    const PlanningRoute route(points,config);
    const ClassicalPlanner planner(route);
    Fixture f;
    f.current.state={600.,-1.8,0.,v,0.};
    f.capture.state=f.current.state;
    f.capture.state[0]-=v*.04;
    const double near=4.9886322021484375;
    auto& c=f.scene.corridor;
    c={CorridorStatus::ClearObserved,near,near+78,near+78,1.65,{},702,702};
    EXPECT_FALSE(planner.plan(f.input,f.world,1,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
    c={CorridorStatus::ClearObserved,near,near+118,near+118,1.65,{},1062,1062};
    const auto full=planner.plan(f.input,f.world,2,f.limits);
    ASSERT_TRUE(full);
    EXPECT_NEAR(f.limits.speed_cap_mps,v-.10,1e-9);
    EXPECT_NEAR(f.limits.stop_distance_m,v*.45+v*v/3.,1e-8);
    PlanReason why{};
    ASSERT_TRUE(PlanGate(route).evaluate(*full,f.input,f.world,why)) << int(why);
    auto learned=*full;
    learned.kind=PlannerKind::Learned;
    EXPECT_FALSE(PlanGate(route).evaluate(learned,f.input,f.world,why));
    f.current.covariance[2][2]=.0001;
    EXPECT_FALSE(PlanGate(route).evaluate(*full,f.input,f.world,why));
    EXPECT_EQ(why,PlanReason::Coverage);
    f.current.covariance[2][2]=0.;
    c.clear_to_m=near+98;
    c.status=CorridorStatus::InsufficientSupport;
    EXPECT_FALSE(planner.plan(f.input,f.world,3,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Clearance);
    c.clear_to_m=c.far_limit_m;
    c.status=CorridorStatus::ClearObserved;
    f.force.braking_n=3700;
    EXPECT_FALSE(planner.plan(f.input,f.world,4,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Force);
    f.force.braking_n=6000;
    f.current.state[0]=950.;
    f.capture.state[0]=950.-v*.04;
    EXPECT_FALSE(planner.plan(f.input,f.world,5,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Clearance);
}

TEST(ClassicalPlanner, ExtendedStraightNeedsObservedStoppingDistanceAndOriginalRoute) {
    std::vector<RoutePoint> points;
    for(unsigned i=0;i<=920;++i) {
        const double t=double(i)/920;
        points.push_back({133.5158233642578+459.99998474121094*t,-251.5711669921875-.15692138671875*t});
    }
    PlannerRouteConfig config;
    config.mass_kg=1696;
    config.speed_cap_mps=40./3.6;
    config.closed_fixture_near_field=true;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    config.revision=PlannerRouteConfig::kStraight40Revision;
    points[810].x_m+=.01;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    points[810].x_m-=.01;
    const PlanningRoute route(points,config);
    const ClassicalPlanner planner(route);
    PlanGate gate(route);
    Fixture f;
    f.current.state={points[40].x_m,points[40].y_m,-.000341,11.,0};
    f.capture.state=f.current.state;
    f.capture.state[0]-=.44;
    auto& c=f.scene.corridor;
    c={CorridorStatus::ClearObserved,4.9886322021484375,27.9886322021484375,27.9886322021484375,1.45,{},161,161};
    EXPECT_FALSE(planner.plan(f.input,f.world,1,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
    c.total_ground_cells=702;
    c.half_width_m=1.65;
    c.supported_ground_cells=702;
    c.far_limit_m=c.near_blind_m+78.;
    c.clear_to_m=c.near_blind_m+40.;
    c.status=CorridorStatus::InsufficientSupport;
    EXPECT_FALSE(planner.plan(f.input,f.world,1,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Clearance);
    c.status=CorridorStatus::ClearObserved;
    c.clear_to_m=c.far_limit_m;
    f.force.braking_n=3600;
    EXPECT_FALSE(planner.plan(f.input,f.world,1,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Force);
    f.force.braking_n=4225;
    auto accepted=planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(accepted);
    EXPECT_DOUBLE_EQ(f.limits.deceleration_mps2,1.5);
    EXPECT_NEAR(f.limits.speed_cap_mps,40./3.6-.1,1e-10);
    EXPECT_GT(accepted->target_speed_mps,10.95);
    PlanReason reason{};
    auto learned=*accepted;
    learned.kind=PlannerKind::Learned;
    EXPECT_FALSE(gate.evaluate(learned,f.input,f.world,reason));
    EXPECT_TRUE(gate.evaluate(*accepted,f.input,f.world,reason));
    // Stale side geometry cannot become a lead or authorize a
    // truncated stop. Charge even unused source lifetime to its motion.
    f.scene.count=1;
    auto& lost=f.scene.tracks[0];
    lost.reason=TrackReason::Lost;lost.status=TrackStatus::Unavailable;
    lost.observations=4;lost.class_id=7;lost.track_id=1;
    lost.source_ns=now-140000000;lost.frame=106;lost.expires_ns=now+60000000;
    lost.half_width_m=1.4;lost.half_length_m=6.5;lost.unknown_speed_bound_mps=8.;
    lost.sigma_position_m={.3,.4};lost.image_box={7,.9,1530,645,1660,715};
    lost.surface_world_m={f.current.state[0]+33.,f.current.state[1]-8.5};
    ASSERT_TRUE(planner.plan(f.input,f.world,2,f.limits));
    EXPECT_FALSE(f.limits.obstacle);
    lost.surface_world_m.y+=1.3;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
    lost.surface_world_m.y-=1.3;
    lost.image_box.x1=1200;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
    lost.image_box.x1=1530;
    lost.expires_ns++;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
    f.scene.count=0;
    c.status=CorridorStatus::UnassociatedObject;
    c.first_obstacle_m=68.;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
    c.status=CorridorStatus::DetectedObject;
    c.clear_to_m=68.;
    f.scene.count=2;
    lost.expires_ns--;
    lost.reason=TrackReason::CoincidentVehicleLabel;
    lost.velocity_world_mps={2.5,.25};
    lost.surface_world_m={f.current.state[0]+57.,f.current.state[1]};
    auto& measured=f.scene.tracks[1];
    measured=lost;
    measured.track_id=2;measured.class_id=2;measured.frame=f.scene.capture.frame;
    measured.source_ns=f.scene.capture.source_ns;measured.expires_ns=f.scene.expires_ns;
    measured.reason=TrackReason::None;measured.status=TrackStatus::PositionVelocity;
    ASSERT_TRUE(planner.plan(f.input,f.world,2,f.limits));
    EXPECT_LT(f.limits.clear_m,49.);
    lost.surface_world_m.x-=6.;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Clearance);
    lost.surface_world_m.x+=6.;
    lost.velocity_world_mps.x+=1.01;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
    // A closing car need not be classified as stationary before we
    // reserve room for one observation lifetime and the brake response.
    lost=measured;
    f.scene.count=1;
    lost.surface_world_m.x=f.current.state[0]+63.;
    const auto distant=planner.plan(f.input,f.world,3,f.limits);
    ASSERT_TRUE(distant);
    ASSERT_TRUE(f.limits.moving_lead);
    EXPECT_FALSE(distant->normal_stop);
    lost.surface_world_m.x-=10.;
    const auto closing=planner.plan(f.input,f.world,4,f.limits);
    ASSERT_TRUE(closing);
    ASSERT_TRUE(f.limits.moving_lead);
    EXPECT_TRUE(closing->normal_stop);
    ASSERT_TRUE(PlanGate(route).evaluate(*closing,f.input,f.world,reason)) << int(reason);
    auto late=*closing;
    late.normal_stop=false;
    EXPECT_FALSE(PlanGate(route).evaluate(late,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Shape);
    lost.surface_world_m.x-=5.;
    EXPECT_FALSE(planner.plan(f.input,f.world,5,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Clearance);
    // The prior car and its replacement remain independent hard bounds.
    f.current.state[3]=f.capture.state[3]=3.;
    f.capture.state[0]=f.current.state[0]-.12;
    c.first_obstacle_m=c.clear_to_m=c.near_blind_m+23.;
    f.scene.count=2;
    auto& current=f.scene.tracks[0];
    auto& vanished=f.scene.tracks[1];
    current.status=TrackStatus::PositionOnly;
    current.observations=2;current.reason=TrackReason::NeedObservations;
    current.surface_world_m.x=f.current.state[0]+29.;
    current.velocity_world_mps={};
    vanished=current;
    vanished.track_id=3;vanished.observations=5;
    vanished.frame-=10;vanished.source_ns-=100000000;vanished.expires_ns-=100000000;
    vanished.status=TrackStatus::Unavailable;vanished.reason=TrackReason::DuplicateCarLoss;
    const auto stopped=planner.plan(f.input,f.world,6,f.limits);
    ASSERT_TRUE(stopped);
    EXPECT_LT(f.limits.clear_m,7.);
    EXPECT_FALSE(f.limits.moving_lead);
    EXPECT_TRUE(stopped->normal_stop);
    ASSERT_TRUE(PlanGate(route).evaluate(*stopped,f.input,f.world,reason));
    vanished.track_id=current.track_id;
    EXPECT_EQ(route.limits(f.input,f.world).reason,PlanReason::Coverage);
    vanished.track_id=3;
    vanished.source_ns--;
    EXPECT_EQ(route.limits(f.input,f.world).reason,PlanReason::Coverage);
    vanished.source_ns++;
    vanished.surface_world_m.x-=19.;
    EXPECT_EQ(route.limits(f.input,f.world).reason,PlanReason::Clearance);
    vanished.surface_world_m.x+=19.;
    c.first_obstacle_m=c.clear_to_m=26.;
    EXPECT_EQ(route.limits(f.input,f.world).reason,PlanReason::Clearance);
}
TEST(ClassicalPlanner, Straight20RequiresFrozenGeometryAndClassicalAuthority) {
    auto points=straight20_points();
    PlannerRouteConfig config;
    config.speed_cap_mps=20./3.6;
    config.mass_kg=1696;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    config.revision=PlannerRouteConfig::kStraight20Revision;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    config.closed_fixture_near_field=true;
    points[400].y_m+=.01;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    points[400].y_m-=.01;
    config.speed_cap_mps+=.001;
    EXPECT_THROW(PlanningRoute(points,config),std::invalid_argument);
    config.speed_cap_mps=20./3.6;
    const PlanningRoute route(points,config);
    const ClassicalPlanner planner(route);
    PlanGate gate(route);
    Fixture f;
    f.current.state={points[0].x_m,points[0].y_m,-.000341,5.5,0};
    f.capture.state=f.current.state;
    f.capture.state[0]-=.22;
    EXPECT_FALSE(planner.plan(f.input,f.world,1,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
    f.scene.corridor.half_width_m=1.45;
    f.scene.corridor.total_ground_cells=f.scene.corridor.supported_ground_cells=23*7;
    auto candidate=planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    EXPECT_GT(candidate->target_speed_mps,5.);
    EXPECT_LE(candidate->target_speed_mps,20./3.6);
    PlanReason reason{};
    auto changed=*candidate;
    changed.kind=PlannerKind::Learned;
    changed.model_revision=1;
    EXPECT_FALSE(gate.evaluate(changed,f.input,f.world,reason));
    changed=*candidate;
    changed.target_speed_mps=20./3.6+.001;
    EXPECT_FALSE(gate.evaluate(changed,f.input,f.world,reason));
    const auto valid=gate.evaluate(*candidate,f.input,f.world,reason);
    ASSERT_TRUE(valid) << unsigned(reason);
    const auto at=now+40000000;
    f.current.stamp={42,123,124,at};
    f.current.imu_ns=f.current.wheel_ns=at;
    f.current.state[0]+=.22;
    EXPECT_TRUE(valid->usable(at,f.current,f.force));
    f.current.state[3]=6.12;
    EXPECT_FALSE(valid->usable(at,f.current,f.force));
    f.current.state[3]=5.5;
    EXPECT_FALSE(valid->usable(candidate->expires_ns,f.current,f.force));
    f.current.stamp={42,123,120,now};
    f.current.imu_ns=f.current.wheel_ns=now;
    f.scene.corridor.clear_to_m=15;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
}
TEST(ClassicalPlanner, DeterministicPlanAndSlotBoundary) {
    Fixture f;
    auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    const auto other=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(other);
    for(std::size_t i=0;i<candidate->trajectory.size();++i) {
        EXPECT_DOUBLE_EQ(candidate->trajectory[i].x_m,other->trajectory[i].x_m);
        EXPECT_DOUBLE_EQ(candidate->trajectory[i].v_mps,other->trajectory[i].v_mps);
    }
    PlanReason reason{};
    auto valid=f.gate.evaluate(*candidate,f.input,f.world,reason);
    ASSERT_TRUE(valid) << unsigned(reason);
    EXPECT_EQ(candidate->expires_ns,now+80000000);
    const auto at=now+70000000;
    f.current=pose(127,at,1);f.force.expires_ns=at+20000000;
    EXPECT_TRUE(valid->usable(at,f.current,f.force));
    EXPECT_FALSE(valid->usable(at+1,f.current,f.force));
    EXPECT_FALSE(valid->usable(candidate->expires_ns,f.current,f.force));
}
TEST(ClassicalPlanner, RejectsIdentityClockReplayAndMalformedTrajectory) {
    Fixture f;
    auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    auto changed=*candidate;
    PlanReason reason{};
    ++changed.capture.clock;
    EXPECT_FALSE(f.gate.evaluate(changed,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Identity);
    changed=*candidate;
    changed.trajectory[7].y_m=std::numeric_limits<double>::quiet_NaN();
    EXPECT_FALSE(f.gate.evaluate(changed,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Shape);
    changed=*candidate;
    changed.trajectory[5].v_mps=2;
    EXPECT_FALSE(f.gate.evaluate(changed,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Dynamics);
    ASSERT_TRUE(f.gate.evaluate(*candidate,f.input,f.world,reason));
    EXPECT_FALSE(f.gate.evaluate(*candidate,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Identity);
}
TEST(ClassicalPlanner, CruiseReferenceUsesValidatedAccelerationAndYieldsToHazards) {
    Fixture f;
    f.current.state[3]=.25;
    f.force.propulsion_n=845;
    auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    PlanReason reason{};
    const auto plan=f.gate.evaluate(*candidate,f.input,f.world,reason);
    ASSERT_TRUE(plan) << unsigned(reason);
    EXPECT_LT(plan->speed_at(now),.35);
    EXPECT_DOUBLE_EQ(plan->tracking_speed_at(now,.5,f.limits),.5);
    EXPECT_DOUBLE_EQ(plan->tracking_speed_at(now,0,f.limits),0);
    auto live=f.limits;
    live.obstacle=true;
    EXPECT_DOUBLE_EQ(plan->tracking_speed_at(now,.5,live),plan->speed_at(now));
    live=f.limits;live.clear_m=1.;
    EXPECT_DOUBLE_EQ(plan->tracking_speed_at(now,.5,live),plan->speed_at(now));
    live=f.limits;live.speed_cap_mps=.30;
    EXPECT_DOUBLE_EQ(plan->tracking_speed_at(now,.5,live),.30);
    EXPECT_DOUBLE_EQ(plan->tracking_speed_at(candidate->expires_ns,.5,f.limits),0);

    candidate->kind=PlannerKind::Learned;
    candidate->model_revision=4204;
    PlanGate independent(f.route);
    const auto learned=independent.evaluate(*candidate,f.input,f.world,reason);
    ASSERT_TRUE(learned) << unsigned(reason);
    EXPECT_DOUBLE_EQ(learned->tracking_speed_at(now,.5,f.limits),learned->speed_at(now));
}
TEST(ClassicalPlanner, ExpiredOrUnseenCorridorCannotCarryMotion) {
    Fixture f;
    f.scene.admitted_ns=now-10;
    f.capture=pose(100,now-200000000,1);f.scene.capture=f.capture.stamp;
    f.scene.expires_ns=now;
    EXPECT_FALSE(f.planner.plan(f.input,f.world,1,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Deadline);
    Fixture g;
    g.scene.corridor.clear_to_m=4.99;
    EXPECT_FALSE(g.planner.plan(g.input,g.world,1,g.limits));
    EXPECT_EQ(g.limits.reason,PlanReason::Clearance);
    auto config=f.route.config();
    config.closed_fixture_near_field=false;
    const PlanningRoute public_route({{0,0},{4,0},{8,0}},config);
    Fixture h;
    EXPECT_EQ(public_route.limits(h.input,h.world).reason,PlanReason::Coverage);
}
TEST(PlanSupervisor, GapsKeepStreamIdentityAndRejectReplay) {
    Fixture f;
    PlanGate gate(f.route,true);
    PlanReason reason{};
    auto first=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(first);
    ASSERT_TRUE(gate.evaluate(*first,f.input,f.world,reason));
    EXPECT_FALSE(gate.evaluate(*first,f.input,f.world,reason));
    auto next=f.input;
    next.now_ns+=2*kPlannerPeriodNs;
    f.current=pose(130,next.now_ns,1);
    f.force.expires_ns=next.now_ns+50000000;
    auto advanced=f.planner.plan(next,f.world,3,f.limits);
    ASSERT_TRUE(advanced);
    ASSERT_TRUE(gate.evaluate(*advanced,next,f.world,reason));
    EXPECT_FALSE(gate.evaluate(*first,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Identity);
}

TEST(PlanSupervisor, WallGapRestartsLearnedRecoveryOnAnOriginalSlot) {
    Fixture f;
    PlanGate classical(f.route,true),learned(f.route,true);
    PlanSupervisor supervisor(f.route,true);
    for(unsigned slot:{0U,1U,3U}) {
        const auto at=now+slot*kPlannerPeriodNs;
        f.current=pose(120+slot*5,at,1);
        f.capture=pose(116+slot*5,at-40000000,1);
        f.scene.capture=f.capture.stamp;f.scene.admitted_ns=at;f.scene.expires_ns=at+160000000;
        f.force.source_ns=at-20000000;f.force.expires_ns=at+50000000;
        auto in=f.input;in.now_ns=at;
        auto c=f.planner.plan(in,f.world,slot+1,f.limits);
        ASSERT_TRUE(c);
        PlanReason reason{};
        auto normal=classical.evaluate(*c,in,f.world,reason);
        c->kind=PlannerKind::Learned;c->model_revision=4204;
        auto model=learned.evaluate(*c,in,f.world,reason);
        ASSERT_TRUE(normal && model);
        in.now_ns+=kPlanSlotNs;
        ASSERT_TRUE(supervisor.admit(at,in.now_ns,normal,model));
        ASSERT_TRUE(supervisor.select(in,f.world));
        EXPECT_EQ(supervisor.authority(),PlanAuthority::Classical);
        EXPECT_EQ(supervisor.recovery_count(),slot==1?2u:1u);
    }
}

TEST(PlanSupervisor, ExpiredRepeatedPoseLeavesOnlyItsOwnHistoryPhaseEmpty) {
    Fixture f;
    const auto slot=now+kInterleavedPeriodNs;
    f.current.imu_ns=now-10'600'000;
    auto imu=LocalizationImu{f.current.stamp,.2,0.};
    imu.stamp.source_ns=f.current.imu_ns;
    stratadrive::m7_functional::SampledPose last{f.current,imu,f.scene.pair,f.scene.capture,now};
    const auto repeated=[&]{return last.expired_repeat(slot,f.current,imu,f.scene);};
    ASSERT_TRUE(repeated());
    EXPECT_FALSE(last.expired_repeat(slot+kInterleavedPeriodNs,f.current,imu,f.scene));
    EXPECT_FALSE(last.expired_repeat(now,f.current,imu,f.scene));
    f.current.state[3]+=.1;
    EXPECT_FALSE(repeated());
    f.current=last.pose;
    imu.ax_mps2+=.1;
    EXPECT_FALSE(repeated());
    imu=last.imu;
    ++f.scene.capture.frame;
    EXPECT_FALSE(repeated());
    ++f.scene.capture.source_ns;
    EXPECT_TRUE(repeated());
    ++f.scene.pair.ego;
    EXPECT_FALSE(repeated());
    f.scene.pair=last.pair;
    ++f.scene.capture.clock;
    EXPECT_FALSE(repeated());
    f.scene.capture=last.capture;
    f.scene.expires_ns=slot;
    EXPECT_FALSE(repeated());
}

TEST(PlanSupervisor, EarlyDecisionPreservesLearnedGridAndDeadline) {
    Fixture f;
    PlanSupervisor live(f.route,true,0,PlanDecision::InterleavedWall);
    ASSERT_TRUE(live.admit(now,now+2'000'000,std::nullopt,std::nullopt));
    const auto next=now+kInterleavedPeriodNs;
    EXPECT_TRUE(live.admit(next,next+kPlanSlotNs,std::nullopt,std::nullopt));
    const auto off_grid=next+kPlannerPeriodNs+1;
    EXPECT_FALSE(live.admit(off_grid,off_grid+1,std::nullopt,std::nullopt));
    EXPECT_EQ(live.reason(),PlanReason::Deadline);
    PlanSupervisor late(f.route,true,0,PlanDecision::InterleavedWall);
    EXPECT_FALSE(late.admit(now,now+kPlanSlotNs+1,std::nullopt,std::nullopt));
    PlanSupervisor simulated(f.route,true);
    EXPECT_FALSE(simulated.admit(now,now+2'000'000,std::nullopt,std::nullopt));
}
TEST(PlanSupervisor, InterleavedRecoverySpansTwoModelPeriodsAndRestartsOnTimeout) {
    Fixture f;
    PlanGate classical(f.route,true,kInterleavedPeriodNs),learned(f.route,true,kInterleavedPeriodNs);
    PlanSupervisor live(f.route,true,0,PlanDecision::InterleavedWall);
    constexpr unsigned restore=2*kHistoryPhases;
    static_assert(restore*kInterleavedPeriodNs==100000000);
    for(unsigned slot=0;slot<=2*restore+2;++slot) {
        const auto release=now+slot*kInterleavedPeriodNs;
        f.current=pose(120+slot,release,1);
        f.capture=pose(116+slot,release-40000000,1);
        f.scene.capture=f.capture.stamp;
        f.scene.admitted_ns=release;
        f.scene.expires_ns=release+160000000;
        f.force.source_ns=release-20000000;
        f.force.expires_ns=release+50000000;
        auto in=f.input;
        in.now_ns=release;
        auto candidate=f.planner.plan(in,f.world,slot+1,f.limits);
        ASSERT_TRUE(candidate);
        PlanReason reason{};
        auto c=classical.evaluate(*candidate,in,f.world,reason);
        candidate->kind=PlannerKind::Learned;
        candidate->model_revision=4302;
        auto l=learned.evaluate(*candidate,in,f.world,reason);
        ASSERT_TRUE(c && l);
        in.now_ns+=2000000;
        ASSERT_TRUE(live.admit(release,in.now_ns,c,slot==restore+1?std::nullopt:l));
        ASSERT_TRUE(live.select(in,f.world));
        EXPECT_EQ(live.authority(),slot==restore || slot>=2*restore+2?PlanAuthority::Learned:PlanAuthority::Classical);
    }
}
TEST(PlanSupervisor, MonitorRequiresLiveControllerAndCannotRenewOrSkipNewScene) {
    Fixture f;
    PlanGate classical(f.route,true,kInterleavedPeriodNs),learned(f.route,true,kInterleavedPeriodNs);
    PlanSupervisor live(f.route,true,0,PlanDecision::InterleavedWall);
    const auto issue=[&](unsigned slot) {
        const auto release=now+slot*kInterleavedPeriodNs;
        f.current=pose(120+slot,release,1);
        f.force.source_ns=release-20000000;
        f.force.expires_ns=release+50000000;
        auto in=f.input;
        in.now_ns=release;
        auto candidate=f.planner.plan(in,f.world,slot+1,f.limits);
        ASSERT_TRUE(candidate);
        PlanReason reason{};
        auto c=classical.evaluate(*candidate,in,f.world,reason);
        candidate->kind=PlannerKind::Learned;
        candidate->model_revision=4302;
        auto l=learned.evaluate(*candidate,in,f.world,reason);
        ASSERT_TRUE(c && l);
        in.now_ns+=1000000;
        ASSERT_TRUE(live.admit(release,in.now_ns,c,l));
        ASSERT_TRUE(live.select(in,f.world));
    };
    // The first ten decisions are still recovery, even with a valid observation.
    for(unsigned slot=0;slot<10;++slot)issue(slot);
    const auto anchor=now+100000000;
    EXPECT_FALSE(live.monitor(anchor,f.input,f.world,f.scene.expires_ns,10,4302,anchor+40000000));
    issue(10);
    ASSERT_EQ(live.authority(),PlanAuthority::Learned);
    const auto expiry=f.scene.expires_ns;
    const auto sample=anchor+kInterleavedPeriodNs;
    f.current=pose(131,sample,1);
    auto in=f.input;
    in.now_ns=sample+1000000;
    EXPECT_FALSE(live.monitor(sample,in,f.world,expiry,11,0,expiry));
    EXPECT_FALSE(live.monitor(sample,in,f.world,expiry,12,4302,expiry));
    EXPECT_FALSE(live.monitor(sample,in,f.world,expiry-1,11,4302,expiry));
    EXPECT_FALSE(live.monitor(sample,in,f.world,expiry,11,4302,in.now_ns+20000000));
    ++f.scene.capture.frame;
    EXPECT_FALSE(live.monitor(sample,in,f.world,expiry,11,4302,expiry));
    --f.scene.capture.frame;
    ASSERT_TRUE(live.monitor(sample,in,f.world,expiry,11,4302,in.now_ns+30000000));
    EXPECT_FALSE(live.monitor(sample,in,f.world,expiry,11,4302,expiry));
    EXPECT_EQ(live.admitted_release(),anchor);
    EXPECT_EQ(live.recovery_count(),11U);
    // An invalid feature discovered after monitor must not mask a fallback.
    auto retry=live;
    auto at_sample=in;
    at_sample.now_ns=sample;
    auto candidate=f.planner.plan(at_sample,f.world,12,f.limits);
    ASSERT_TRUE(candidate);
    PlanReason reason{};
    auto backup=classical.evaluate(*candidate,at_sample,f.world,reason);
    ASSERT_TRUE(backup);
    // m1313e: frame 1580 arrived 82,298 ns after release. Frame 1579
    // cannot create a second plan, even while the old request is valid.
    auto duplicate=live;
    auto repeated=at_sample;
    repeated.now_ns+=kInterleavedPeriodNs;
    auto copy=f.planner.plan(repeated,f.world,13,f.limits);
    ASSERT_TRUE(copy);
    EXPECT_FALSE(classical.evaluate(*copy,repeated,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Identity);
    const auto release=repeated.now_ns;
    repeated.now_ns+=1240256;
    EXPECT_FALSE(duplicate.monitor(release,repeated,f.world,expiry,11,4302,repeated.now_ns+20000000,true));
    ASSERT_TRUE(duplicate.monitor(release,repeated,f.world,expiry,11,4302,release+38031035,true));
    EXPECT_EQ(duplicate.admitted_release(),anchor);
    EXPECT_EQ(duplicate.recovery_count(),11U);
    repeated.now_ns+=kInterleavedPeriodNs;
    EXPECT_FALSE(duplicate.monitor(release+kInterleavedPeriodNs,repeated,f.world,expiry,11,4302,expiry));

    ASSERT_TRUE(retry.admit(sample,in.now_ns,backup,std::nullopt));
    ASSERT_TRUE(retry.select(in,f.world));
    EXPECT_EQ(retry.authority(),PlanAuthority::Classical);
    EXPECT_EQ(retry.recovery_count(),0U);
    EXPECT_FALSE(retry.admit(sample,in.now_ns,backup,std::nullopt));
    issue(12);
    EXPECT_EQ(live.authority(),PlanAuthority::Learned);
    issue(14);
    EXPECT_EQ(live.authority(),PlanAuthority::Classical);
    EXPECT_EQ(live.recovery_count(),1U);
}
TEST(PlanSupervisor, M1315hDuplicateRequiresTheDeliveredClassicalSequenceAndRestartsRecovery) {
    Fixture f;
    PlanGate classical(f.route,true,kInterleavedPeriodNs),learned(f.route,true,kInterleavedPeriodNs);
    PlanSupervisor live(f.route,true,0,PlanDecision::InterleavedWall);
    constexpr std::uint64_t slot=950398411377233,release=slot-kPlanSlotNs;
    constexpr std::uint64_t end=950398439486825,expiry=950398470339919;
    f.current=pose(2952,950398398836133,.5);
    f.capture=pose(2940,950398270339919,.5);
    f.scene.capture=f.capture.stamp;
    f.scene.expires_ns=expiry;
    f.scene.admitted_ns=950398382479572;
    f.force.source_ns=950398370368386;
    f.force.expires_ns=950398440368387;
    auto in=f.input;
    in.now_ns=release;
    auto candidate=f.planner.plan(in,f.world,2632,f.limits);
    ASSERT_TRUE(candidate);
    PlanReason reason{};
    auto c=classical.evaluate(*candidate,in,f.world,reason);
    candidate->kind=PlannerKind::Learned;
    candidate->model_revision=4302;
    auto l=learned.evaluate(*candidate,in,f.world,reason);
    ASSERT_TRUE(c && l);
    in.now_ns=950398407599026;
    ASSERT_TRUE(live.admit(release,in.now_ns,c,l));
    ASSERT_TRUE(live.select(in,f.world));
    ASSERT_EQ(live.authority(),PlanAuthority::Classical);
    in.now_ns=950398412259082;
    f.force.source_ns=950398380298049;
    f.force.expires_ns=950398450298050;
    const auto repeat=[&] {return live.monitor(slot,in,f.world,expiry,2632,0,end,true);};
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,2631,0,end,true));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,2632,4302,end,true));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,2632,0,end,false));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,2632,0,in.now_ns+2*kPlanSlotNs,true));
    ++f.scene.capture.frame; EXPECT_FALSE(repeat()); --f.scene.capture.frame;
    ++f.current.stamp.frame; EXPECT_FALSE(repeat()); --f.current.stamp.frame;
    f.force.braking_n=0; EXPECT_FALSE(repeat()); f.force.braking_n=6000;
    ASSERT_EQ(live.recovery_count(),1U);
    ASSERT_TRUE(repeat());
    EXPECT_EQ(live.recovery_count(),0U);
    EXPECT_EQ(live.authority(),PlanAuthority::Classical);
    EXPECT_EQ(live.admitted_release(),release);
    EXPECT_FALSE(repeat());
    in.now_ns+=kPlanSlotNs;
    EXPECT_FALSE(live.monitor(slot+kPlanSlotNs,in,f.world,expiry,2632,0,expiry,true));
}

TEST(PlanSupervisor, M1316dRechecksTheConfirmedPredecessorAndTheDispatchedSuccessor) {
    Fixture f;
    PlanGate classical(f.route,true,kInterleavedPeriodNs),learned(f.route,true,kInterleavedPeriodNs);
    PlanSupervisor live(f.route,true,0,PlanDecision::InterleavedWall);
    constexpr std::uint64_t slot=953933792058964,end=953933830231166,expiry=953933840967719;
    f.capture=pose(3974,953933640967719,.5);
    f.scene.capture=f.capture.stamp;
    f.scene.expires_ns=expiry;
    f.scene.admitted_ns=953933727343354;
    auto in=f.input;
    for(unsigned step:{0U,1U}) {
        const auto release=slot-(2-step)*kPlanSlotNs;
        f.current=step?pose(3988,953933780680441,.5):pose(3986,953933760697553,.5);
        f.force.source_ns=step?953933760697553:953933750734784;
        f.force.expires_ns=step?end:953933820230458;
        in.now_ns=release;
        auto candidate=f.planner.plan(in,f.world,3647+step,f.limits);
        ASSERT_TRUE(candidate);
        ASSERT_EQ(candidate->expires_ns,expiry);
        PlanReason reason{};
        auto c=classical.evaluate(*candidate,in,f.world,reason);
        candidate->kind=PlannerKind::Learned;
        candidate->model_revision=4302;
        auto l=learned.evaluate(*candidate,in,f.world,reason);
        ASSERT_TRUE(c && l);
        in.now_ns=step?953933787473686:953933776778871;
        ASSERT_TRUE(live.admit(release,in.now_ns,c,l));
        ASSERT_TRUE(live.select(in,f.world));
        ASSERT_EQ(live.authority(),PlanAuthority::Classical);
    }
    in.now_ns=953933793098480;
    f.force.source_ns=953933770706878;
    f.force.expires_ns=953933840233442;
    const auto repeat=[&] {return live.monitor(slot,in,f.world,expiry,3647,0,end,true,3648);};
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,3647,0,end,true));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,3646,0,end,true,3648));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,3647,0,end,true,3649));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,3647,0,in.now_ns+2*kPlanSlotNs,true,3648));
    ++f.scene.capture.frame; EXPECT_FALSE(repeat()); --f.scene.capture.frame;
    f.force.braking_n=0; EXPECT_FALSE(repeat()); f.force.braking_n=6000;
    ASSERT_TRUE(repeat());
    EXPECT_EQ(live.admitted_release(),slot-kPlanSlotNs);
    EXPECT_EQ(live.recovery_count(),0U);
    EXPECT_FALSE(repeat());
}

TEST(PlanSupervisor, M1315gOnlyOneVerifiedRepeatCanDeferTheThirdSlotRefresh) {
    Fixture f;
    PlanGate classical(f.route,true,kInterleavedPeriodNs),learned(f.route,true,kInterleavedPeriodNs);
    PlanSupervisor live(f.route,true,0,PlanDecision::InterleavedWall);
    constexpr std::uint64_t slot=949954662757427,anchor=slot-3*kInterleavedPeriodNs;
    constexpr std::uint64_t expiry=949954712757427,request_end=949954700876675;
    for(unsigned step=0;step<=10;++step) {
        const auto release=anchor-(10-step)*kInterleavedPeriodNs;
        f.current=pose(4529+step,step==10?949954621153918ULL:release-12000000,1);
        if(step<10) {
            f.capture=pose(4510+step,release-100000000,1);
        } else {
            f.capture=pose(4531,949954541426178,1);
        }
        f.scene.capture=f.capture.stamp;
        f.scene.expires_ns=f.capture.stamp.source_ns+200000000;
        f.scene.admitted_ns=release;
        f.force.source_ns=release-20000000;
        f.force.expires_ns=release+50000000;
        auto in=f.input;
        in.now_ns=release;
        auto candidate=f.planner.plan(in,f.world,4318+step,f.limits);
        ASSERT_TRUE(candidate);
        PlanReason reason{};
        auto c=classical.evaluate(*candidate,in,f.world,reason);
        candidate->kind=PlannerKind::Learned;
        candidate->model_revision=4302;
        auto l=learned.evaluate(*candidate,in,f.world,reason);
        ASSERT_TRUE(c && l) << step;
        in.now_ns+=1000000;
        ASSERT_TRUE(live.admit(release,in.now_ns,c,l));
        ASSERT_TRUE(live.select(in,f.world));
    }
    ASSERT_EQ(live.authority(),PlanAuthority::Learned);
    auto in=f.input;
    f.current=pose(4540,949954631214832,1);
    in.now_ns=anchor+11000000;
    ASSERT_TRUE(live.monitor(anchor+kPlanSlotNs,in,f.world,expiry,4325,4302,949954680877931));
    f.current=pose(4542,949954650972072,1);
    in.now_ns=anchor+22229000;
    constexpr auto second=anchor+2*kPlanSlotNs;
    EXPECT_FALSE(live.monitor(second,in,f.world,expiry,4328,4302,949954690875543));
    EXPECT_FALSE(live.monitor(second,in,f.world,expiry,4328,4302,in.now_ns+4*kPlanSlotNs));
    // A larger budget still permits history only, with the same third-slot checks.
    ASSERT_TRUE(live.monitor(second,in,f.world,expiry,4328,4302,in.now_ns+4*kPlanSlotNs+1));
    in.now_ns=slot+2117000;
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,4328,4302,request_end));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,4325,4302,request_end,true));
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,4328,4302,in.now_ns+3*kPlanSlotNs,true));
    ++f.scene.capture.frame;
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,4328,4302,request_end,true));
    --f.scene.capture.frame;
    ++f.current.stamp.frame;
    EXPECT_FALSE(live.monitor(slot,in,f.world,expiry,4328,4302,request_end,true));
    --f.current.stamp.frame;
    EXPECT_TRUE(live.monitor(slot,in,f.world,expiry,4328,4302,request_end,true));
    EXPECT_EQ(live.admitted_release(),anchor);
    EXPECT_EQ(live.recovery_count(),11U);
    in.now_ns+=kPlanSlotNs;
    EXPECT_FALSE(live.monitor(slot+kPlanSlotNs,in,f.world,expiry,4328,4302,expiry,true));
}

TEST(PlanSupervisor, M14RefreshBeforeARepeatWhenControllerRequestDoesNotAdvance) {
    Fixture f;
    PlanGate classical(f.route,true,kInterleavedPeriodNs),learned(f.route,true,kInterleavedPeriodNs);
    PlanSupervisor live(f.route,true,0,PlanDecision::InterleavedWall);
    // Recorded timing from w14b, with fixture geometry and validated stand-ins
    // for both proposals. The counterfactual inference is not a wall result.
    constexpr std::uint64_t anchor=1098228563212262, request_end=1098228621244182;
    const auto admit=[&](unsigned sequence,std::uint64_t release) {
        auto in=f.input;
        in.now_ns=release;
        auto candidate=f.planner.plan(in,f.world,sequence,f.limits);
        ASSERT_TRUE(candidate);
        PlanReason reason{};
        auto c=classical.evaluate(*candidate,in,f.world,reason);
        candidate->kind=PlannerKind::Learned;
        candidate->model_revision=4302;
        auto l=learned.evaluate(*candidate,in,f.world,reason);
        ASSERT_TRUE(c && l) << sequence;
        in.now_ns+=5000000;
        ASSERT_TRUE(live.admit(release,in.now_ns,c,l));
        ASSERT_TRUE(live.select(in,f.world));
    };
    for(unsigned i=0;i<=10;++i) {
        const auto release=anchor-(10-i)*kPlanSlotNs;
        f.current=pose(4593+i,i==10?1098228556038794ULL:release-7000000,1);
        f.capture=pose(i==10?4596:4580+i,i==10?1098228482251267ULL:release-100000000,1);
        f.scene.capture=f.capture.stamp;
        f.scene.expires_ns=f.capture.stamp.source_ns+200000000;
        f.scene.admitted_ns=release;
        f.force.source_ns=release-20000000;
        f.force.expires_ns=release+50000000;
        admit(3230+i,release);
    }
    ASSERT_EQ(live.authority(),PlanAuthority::Learned);
    const auto expiry=anchor+kPlanLifetimeNs;
    auto in=f.input;
    f.current=pose(4604,1098228566386110,1);
    f.force.source_ns=1098228553278006;
    f.force.expires_ns=request_end;
    in.now_ns=1098228574473167;
    ASSERT_TRUE(live.monitor(anchor+kPlanSlotNs,in,f.world,expiry,3237,4302,1098228611243070));
    const auto second=anchor+2*kPlanSlotNs;
    f.current=pose(4605,1098228576602135,1);
    f.force.expires_ns=1098228623278007;
    in.now_ns=1098228584333761;
    ASSERT_FALSE(live.monitor(second,in,f.world,expiry,3240,4302,request_end));
    ASSERT_EQ(live.admitted_release(),anchor);
    admit(3242,second);
    ASSERT_EQ(live.authority(),PlanAuthority::Learned);
    f.force.source_ns=1098228563253673;
    f.force.expires_ns=1098228633253674;
    in.now_ns=1098228594332825;
    const auto third=second+kPlanSlotNs;
    const auto extended=second+kPlanLifetimeNs;
    EXPECT_FALSE(live.monitor(third,in,f.world,expiry,3240,4302,request_end,true));
    EXPECT_FALSE(live.monitor(third,in,f.world,extended,3240,4302,in.now_ns+2*kPlanSlotNs,true));
    ASSERT_TRUE(live.monitor(third,in,f.world,extended,3240,4302,request_end,true));
    EXPECT_EQ(live.admitted_release(),second);
}

TEST(PlanSupervisor, ActiveClassicalCanSelectBeforeSlotDeadlineOnNewScene) {
    Fixture f;
    constexpr auto minimum_interval=30'000'000ULL;
    PlanGate gate(f.route,true,minimum_interval);
    PlanSupervisor supervisor(f.route,true,minimum_interval);
    for(unsigned i:{0U,1U}) {
        const std::uint64_t at=now+i*35'000'000ULL;
        f.current=pose(120+i*3,at,1);
        f.capture=pose(116+i*3,at-40'000'000,1);
        f.scene.capture=f.capture.stamp;
        f.scene.admitted_ns=at;
        f.scene.expires_ns=at+160'000'000;
        f.force.source_ns=at-20'000'000;
        f.force.expires_ns=at+50'000'000;
        auto in=f.input;in.now_ns=at;
        auto proposed=f.planner.plan(in,f.world,i+1,f.limits);
        PlanReason reason{};
        ASSERT_TRUE(proposed);
        const auto approved=gate.evaluate(*proposed,in,f.world,reason);
        ASSERT_TRUE(approved);
        in.now_ns+=2'000'000;
        ASSERT_TRUE(supervisor.admit(at,in.now_ns,approved,std::nullopt));
        const auto* selected=supervisor.select(in,f.world);
        ASSERT_NE(selected,nullptr);
        EXPECT_EQ(selected->candidate().expires_ns,std::min(at+kPlanLifetimeNs,f.scene.expires_ns));
    }
    const auto too_soon=now+55'000'000;
    EXPECT_FALSE(supervisor.admit(too_soon,too_soon+2'000'000,std::nullopt,std::nullopt));
    EXPECT_EQ(supervisor.authority(),PlanAuthority::Protection);
}

TEST(PlanSupervisor, M133bLostTrackReachesStoppingEnvelopeBeforeSelection) {
    // Route points [17,46) in m13_endurance30_v1, transformed to planner coordinates.
    // Keep the measured segment and enough road for the full 25 m lookahead.
    PlanningRoute route({
        {-501.16168212890625,-276.7638854980469},{-500.9571228027344,-277.7725830078125},
        {-500.7469787597656,-278.78009033203125},{-500.5312194824219,-279.78643798828125},
        {-500.3099060058594,-280.7915344238281},{-500.08294677734375,-281.7954406738281},
        {-499.8504333496094,-282.79803466796875},{-499.61236572265625,-283.79931640625},
        {-499.36871337890625,-284.79925537109375},{-499.1194763183594,-285.7978210449219},
        {-498.8647155761719,-286.7950134277344},{-498.6044006347656,-287.790771484375},
        {-498.33856201171875,-288.7850341796875},{-498.0671691894531,-289.77783203125},
        {-497.790283203125,-290.7690734863281},{-497.5079040527344,-291.7587890625},
        {-497.2200012207031,-292.74688720703125},{-496.9266052246094,-293.7333984375},
        {-496.6277160644531,-294.7182312011719},{-496.3233642578125,-295.701416015625},
        {-496.0135498046875,-296.682861328125},{-495.6982421875,-297.6626281738281},
        {-495.3775939941406,-298.6405944824219},{-495.0513916015625,-299.6167297363281},
        {-494.7198181152344,-300.591064453125},{-494.3828125,-301.56353759765625},
        {-494.0404357910156,-302.5340881347656},{-493.692626953125,-303.5027770996094},
        {-493.3394470214844,-304.469482421875},
    },{.5,1696,2.860470886230469,3.86,1.2,.94,true});
    ClassicalPlanner planner(route);
    PlanGate gate(route,true,30'000'000);
    PlanSupervisor supervisor(route,true,30'000'000);
    // Original NX times relative to 860226000000000 ns. Only the planner
    // clock advances between candidate admission and the live safety check.
    constexpr std::uint64_t release=610560019, decision=612147053;
    Fixture f;
    f.current=pose(5752,605542258,.5098100733845901);
    f.current.gnss_ns=585351966;
    f.current.state[0]=-501.1851171137053;f.current.state[1]=-276.82711959656064;
    f.current.state[2]=-1.3736410395923182;
    f.current.covariance[2][2]=.00020566171812176596;
    f.capture=pose(5744,525387117,.5143158060114434);
    f.capture.state[0]=-501.194130147458;f.capture.state[1]=-276.7865307776424;
    f.capture.state[2]=-1.3744904568208143;
    f.scene.capture=f.capture.stamp;f.scene.admitted_ns=609289829;f.scene.expires_ns=725387117;
    f.scene.revision=camera_contract(MetricCameraProfile::Nano960Shadow).revision;
    f.scene.corridor={CorridorStatus::ClearObserved,4.9886322021484375,27.988632202148438,
                      27.988632202148438,1.25,{},115,115};
    f.scene.count=1;
    auto& track=f.scene.tracks[0];
    track.track_id=1;track.class_id=2;track.observations=1;
    track.status=TrackStatus::Unavailable;track.reason=TrackReason::Lost;
    track.source_ns=455357803;track.frame=5737;track.expires_ns=655357803;
    track.surface_world_m={-493.92288537425713,-288.9727505936422};
    track.sigma_position_m={.42863111454180314,.6327959874890128};
    track.half_length_m=2.7;track.half_width_m=1.2;track.unknown_speed_bound_mps=8;
    f.force={42,2,575387537,644558700,1000,5000,0,200};
    auto in=f.input;
    in.now_ns=release;
    const auto candidate=planner.plan(in,f.world,1589,f.limits);
    ASSERT_TRUE(candidate) << unsigned(f.limits.reason);
    EXPECT_NEAR(candidate->risk,.05400523803185723,1e-9);
    PlanReason reason{};
    const auto approved=gate.evaluate(*candidate,in,f.world,reason);
    ASSERT_TRUE(approved) << unsigned(reason);
    in.now_ns=release+999751;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::None);
    ++in.now_ns;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::Coverage);
    in.now_ns=decision;
    ASSERT_TRUE(supervisor.admit(release,decision,approved,std::nullopt));
    EXPECT_TRUE(approved->usable(decision,f.current,f.force));
    EXPECT_EQ(supervisor.select(in,f.world),nullptr);
    EXPECT_EQ(supervisor.authority(),PlanAuthority::Protection);
    EXPECT_EQ(supervisor.reason(),PlanReason::Coverage);

    // Both side strips were independently reconstructed with the 960
    // calibration. A fresh run may use that evidence, never clear a latch.
    track.reason=TrackReason::ContinuousSideSurface;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::None);
    EXPECT_EQ(supervisor.select(in,f.world),nullptr);
    PlanGate replay_gate(route,true,30'000'000);
    PlanSupervisor replay_supervisor(route,true,30'000'000);
    auto replay=in;
    replay.now_ns=release;
    const auto replay_candidate=planner.plan(replay,f.world,1589,f.limits);
    ASSERT_TRUE(replay_candidate);
    const auto verified=replay_gate.evaluate(*replay_candidate,replay,f.world,reason);
    ASSERT_TRUE(verified);
    ASSERT_TRUE(replay_supervisor.admit(release,decision,verified,std::nullopt));
    ASSERT_NE(replay_supervisor.select(in,f.world),nullptr);
    EXPECT_EQ(replay_supervisor.authority(),PlanAuthority::Classical);
    EXPECT_EQ(verified->candidate().expires_ns,approved->candidate().expires_ns);
    track.class_id=0;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::Coverage);
    track.class_id=2;
    track.observations=2;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::Coverage);
    track.reason=TrackReason::ContinuousSideDivider;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::None);
    track.class_id=0;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::Coverage);
    track.class_id=2;
    track.observations=3;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::Coverage);
    track.observations=1;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::Coverage);
    track.reason=TrackReason::ContinuousSideSurface;
    f.scene.revision=1;
    EXPECT_EQ(route.limits(in,f.world).reason,PlanReason::Coverage);

    // A control case isolates the lost track from corridor and footprint checks.
    f.scene.revision=approved->candidate().calibration_revision;
    f.scene.count=0;
    EXPECT_EQ(supervisor.check(*approved,in,f.world),PlanReason::None);
    EXPECT_EQ(supervisor.select(in,f.world),nullptr);
}

TEST(PlanSupervisor, SameSlotFallbackRecoversAfterThreeAndProtectionLatches) {
    Fixture f;
    PlanGate classical(f.route,true),learned(f.route,true);
    PlanSupervisor supervisor(f.route);
    for(unsigned slot=1;slot<=9;++slot) {
        const auto time=now+(slot-1)*kPlannerPeriodNs;
        f.current=pose(120+slot*5,time,1);
        f.capture=pose(116+slot*5,time-40000000,1);
        f.scene.capture=f.capture.stamp;f.scene.admitted_ns=time;
        f.scene.status=MetricStatus::Observed;
        f.scene.expires_ns=time+160000000;
        f.force.source_ns=time-20000000;f.force.expires_ns=time+50000000;
        auto input=f.input;input.now_ns=time;
        auto candidate=f.planner.plan(input,f.world,slot,f.limits);
        ASSERT_TRUE(candidate) << slot << ' ' << unsigned(f.limits.reason);
        PlanReason reason;
        auto c=classical.evaluate(*candidate,input,f.world,reason);
        ASSERT_TRUE(c);
        candidate->kind=PlannerKind::Learned;candidate->model_revision=4202;
        auto l=slot==4?std::nullopt:learned.evaluate(*candidate,input,f.world,reason);
        input.now_ns+=kPlanSlotNs;
        if(slot==8)f.scene.status=MetricStatus::Unavailable;
        if(slot==9) {
            EXPECT_FALSE(supervisor.admit(time,input.now_ns,c,l));
            EXPECT_FALSE(supervisor.select(input,f.world));
            EXPECT_EQ(supervisor.authority(),PlanAuthority::Protection);
            break;
        }
        ASSERT_TRUE(supervisor.admit(time,input.now_ns,c,l));
        const auto* p=supervisor.select(input,f.world);
        if(slot==8) {
            EXPECT_FALSE(p);
            EXPECT_EQ(supervisor.authority(),PlanAuthority::Protection);
        } else {
            ASSERT_TRUE(p);
            EXPECT_EQ(p->candidate().sequence,slot);
            EXPECT_EQ(p->candidate().kind,slot==3 || slot==7?PlannerKind::Learned:PlannerKind::Classical);
        }
    }
}
TEST(PlanSupervisor, FallsBackWhenLivePoseHasConsumedTheLearnedSteeringGoal) {
    Fixture f;
    PlanGate classical(f.route,true),learned(f.route,true);
    PlanSupervisor supervisor(f.route);
    for(unsigned slot=1;slot<=3;++slot) {
        const auto time=now+(slot-1)*kPlannerPeriodNs;
        f.current=pose(120+slot*5,time,.35);
        f.capture=pose(116+slot*5,time-40000000,.35);
        f.scene.capture=f.capture.stamp;f.scene.admitted_ns=time;
        f.scene.expires_ns=time+160000000;
        f.force.source_ns=time-20000000;f.force.expires_ns=time+50000000;
        auto input=f.input;input.now_ns=time;
        auto candidate=f.planner.plan(input,f.world,slot,f.limits);
        ASSERT_TRUE(candidate);
        PlanReason reason;
        auto original=classical.evaluate(*candidate,input,f.world,reason);
        ASSERT_TRUE(original);
        candidate->kind=PlannerKind::Learned;candidate->model_revision=4202;
        for(std::size_t i=1;i<candidate->trajectory.size();++i) {
            const auto& previous=candidate->trajectory[i-1];
            const auto speed=std::max(0.,previous.v_mps-.055);
            candidate->trajectory[i]={previous.x_m+.05*(previous.v_mps+speed),0,0,speed};
        }
        candidate->target_speed_mps=candidate->trajectory[2].v_mps;
        auto short_plan=learned.evaluate(*candidate,input,f.world,reason);
        ASSERT_TRUE(short_plan) << unsigned(reason);
        input.now_ns+=kPlanSlotNs;
        ASSERT_TRUE(supervisor.admit(time,input.now_ns,original,short_plan));
        ASSERT_TRUE(supervisor.select(input,f.world));
        if(slot!=3)continue;
        EXPECT_EQ(supervisor.authority(),PlanAuthority::Learned);
        input.now_ns=time+40000000;
        f.current=pose(139,input.now_ns,.35);
        f.current.state[0]=.022;
        EXPECT_EQ(supervisor.check(*short_plan,input,f.world),PlanReason::None);
        ASSERT_NE(supervisor.select(input,f.world),nullptr);
        EXPECT_EQ(supervisor.authority(),PlanAuthority::Classical);
        EXPECT_EQ(supervisor.reason(),PlanReason::Route);
        f.scene.status=MetricStatus::Unavailable;
        EXPECT_EQ(supervisor.select(input,f.world),nullptr);
        EXPECT_EQ(supervisor.authority(),PlanAuthority::Protection);
    }
}
TEST(PlanSupervisor, LiveSceneMustSupportStoppingAndNextWholeSlot) {
    Fixture f;
    PlanSupervisor supervisor(f.route);
    auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    PlanReason reason;
    const auto approved=f.gate.evaluate(*candidate,f.input,f.world,reason);
    ASSERT_TRUE(approved);
    auto current=f.input;
    current.now_ns=now+kPlanSlotNs;
    f.capture=pose(117,now-30000000,1);
    f.scene.capture=f.capture.stamp;f.scene.admitted_ns=current.now_ns;
    f.scene.expires_ns=f.capture.stamp.source_ns+200000000;
    f.scene.corridor.clear_to_m=6.6;
    EXPECT_EQ(supervisor.check(*approved,current,f.world),PlanReason::None);
    f.scene.corridor.clear_to_m=5.1;
    EXPECT_EQ(supervisor.check(*approved,current,f.world),PlanReason::Clearance);
    EXPECT_FALSE(supervisor.admit(now,now+kPlanSlotNs+1,approved,std::nullopt));
    EXPECT_EQ(supervisor.authority(),PlanAuthority::Protection);
}
void set_static_obstacle(Fixture& f) {
    f.scene.corridor.status=CorridorStatus::DetectedObject;
    f.scene.corridor.clear_to_m=8.5;
    f.scene.corridor.first_obstacle_m=8.5;
    auto& track=f.scene.tracks[0];
    f.scene.count=1;track.class_id=2;track.observations=5;track.track_id=1;
    track.status=TrackStatus::PositionVelocity;track.source_ns=f.scene.capture.source_ns;
    track.frame=f.scene.capture.frame;track.expires_ns=f.scene.expires_ns;
    track.surface_world_m={8.75,0};track.sigma_position_m={.1,.1};
    track.half_width_m=.8;track.half_length_m=2;
}
TEST(PlanSupervisor, RecheckStopWhileAnEarlierCruiseIsStillFresh) {
    Fixture f;
    f.current.state[3]=1.5;
    PlanSupervisor supervisor(f.route);
    auto cruise=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(cruise);
    ASSERT_FALSE(cruise->normal_stop);
    PlanReason reason{};
    auto approved=f.gate.evaluate(*cruise,f.input,f.world,reason);
    ASSERT_TRUE(approved);
    auto proposal=*cruise;
    proposal.kind=PlannerKind::Learned;
    proposal.model_revision=4204;
    PlanGate independent(f.route);
    const auto learned=independent.evaluate(proposal,f.input,f.world,reason);
    ASSERT_TRUE(learned);
    auto live=f.input;
    live.now_ns=now+kPlanSlotNs;
    ASSERT_TRUE(supervisor.admit(now,live.now_ns,approved,std::nullopt));
    ASSERT_TRUE(supervisor.select(live,f.world));
    ASSERT_GT(approved->tracking_speed_at(live.now_ns,2.,f.limits),0.);
    f.capture=pose(117,now-30000000,1);
    f.scene.capture=f.capture.stamp;
    f.scene.admitted_ns=live.now_ns;
    f.scene.expires_ns=f.capture.stamp.source_ns+200000000;
    set_static_obstacle(f);
    const auto stop=f.planner.plan(live,f.world,2,f.limits);
    ASSERT_TRUE(stop) << unsigned(f.limits.reason);
    ASSERT_TRUE(f.limits.stop && stop->normal_stop);
    ASSERT_TRUE(approved->usable(live.now_ns,live.pose,live.force));
    EXPECT_EQ(supervisor.check(*approved,live,f.world),PlanReason::Shape);
    EXPECT_EQ(supervisor.check(*learned,live,f.world),PlanReason::Shape);
    EXPECT_DOUBLE_EQ(learned->tracking_speed_at(live.now_ns,2.,f.limits),0.);
    EXPECT_DOUBLE_EQ(approved->tracking_speed_at(live.now_ns,2.,f.limits),0.);
    EXPECT_EQ(supervisor.select(live,f.world),nullptr);
    EXPECT_EQ(supervisor.authority(),PlanAuthority::Protection);

    // A newly validated stop is still selectable. A later clear scene
    // cannot turn an existing stop plan back into a cruise reference.
    PlanGate refreshed(f.route);
    const auto braking=refreshed.evaluate(*stop,live,f.world,reason);
    ASSERT_TRUE(braking) << unsigned(reason);
    PlanSupervisor fresh(f.route);
    auto decision=live;
    decision.now_ns+=kPlanSlotNs;
    ASSERT_TRUE(fresh.admit(live.now_ns,decision.now_ns,braking,std::nullopt));
    const auto* selected=fresh.select(decision,f.world);
    ASSERT_TRUE(selected) << unsigned(fresh.reason());
    EXPECT_TRUE(selected->candidate().normal_stop);
    EXPECT_EQ(fresh.authority(),PlanAuthority::Classical);
    auto clear=f.limits;
    clear.stop=false;
    EXPECT_DOUBLE_EQ(selected->tracking_speed_at(decision.now_ns,2.,clear),0.);
}
TEST(ClassicalPlanner, StaticStopRequiresRealClearanceAndForce) {
    Fixture f;
    f.current.state[3]=1.5;
    set_static_obstacle(f);
    const auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    EXPECT_TRUE(candidate->normal_stop);
    EXPECT_FALSE(f.limits.moving_lead);
    EXPECT_LT(candidate->trajectory[10].v_mps,1.0);
    PlanReason reason{};
    EXPECT_TRUE(f.gate.evaluate(*candidate,f.input,f.world,reason)) << unsigned(reason);
    f.force.braking_n=100;
    EXPECT_FALSE(f.planner.plan(f.input,f.world,2,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Force);
}
}

TEST(ClassicalPlanner, SceneClipsAuthorityAndLiveCapacityCanRevokeIt) {
    Fixture f;
    f.capture=pose(103,now-170000000,1);f.scene.capture=f.capture.stamp;
    f.scene.expires_ns=f.capture.stamp.source_ns+200000000;
    auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    EXPECT_EQ(candidate->expires_ns,now+30000000);
    PlanReason reason{};
    const auto valid=f.gate.evaluate(*candidate,f.input,f.world,reason);
    ASSERT_TRUE(valid) << unsigned(reason);
    auto excessive=*candidate;
    excessive.expires_ns=now+80000000;
    PlanGate other(f.route);
    EXPECT_FALSE(other.evaluate(excessive,f.input,f.world,reason));
    EXPECT_EQ(reason,PlanReason::Deadline);
    f.force.braking_n=1700;
    EXPECT_FALSE(valid->usable(now,f.current,f.force));
    f.force.braking_n=6000;
    f.current.wheel_ns=now-30000000;
    EXPECT_TRUE(valid->usable(now,f.current,f.force));
    --f.current.wheel_ns;
    EXPECT_FALSE(valid->usable(now,f.current,f.force));
    f.current.wheel_ns=now;
    f.current.imu_ns=now-20000000;
    EXPECT_TRUE(valid->usable(now,f.current,f.force));
    --f.current.imu_ns;
    EXPECT_FALSE(valid->usable(now,f.current,f.force));
}

TEST(ClassicalPlanner, Straight20PacesOnlyConfirmedLeadsAndKeepsBrakingClearance) {
    const auto points=straight20_points();
    PlannerRouteConfig config;
    config.speed_cap_mps=20./3.6;
    config.mass_kg=1696;
    config.revision=PlannerRouteConfig::kStraight20Revision;
    config.closed_fixture_near_field=true;
    PlanningRoute route(points,config);
    ClassicalPlanner planner(route);
    Fixture f;
    f.current.state={points[0].x_m,points[0].y_m,-.000341,3.6,0};
    f.capture.state=f.current.state;
    f.capture.state[0]-=.144;
    f.scene.corridor={CorridorStatus::DetectedObject,4.99,16.99,25,1.45,16.99,161,161};
    f.scene.count=1;
    auto& track=f.scene.tracks[0];
    track.track_id=1;track.class_id=2;track.observations=4;track.status=TrackStatus::PositionVelocity;
    track.source_ns=f.scene.capture.source_ns;track.frame=f.scene.capture.frame;track.expires_ns=f.scene.expires_ns;
    track.surface_world_m={points[0].x_m+17.5,points[0].y_m};track.velocity_world_mps={3.6,0};
    track.sigma_position_m={.1,.1};track.sigma_velocity_mps={.1,.1};
    track.half_length_m=2;track.half_width_m=1;track.unknown_speed_bound_mps=8;
    track.image_box={2,.9,1100,600,1450,850};
    auto plan=planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(plan);
    ASSERT_TRUE(f.limits.moving_lead);
    EXPECT_LT(plan->target_speed_mps,3.6);
    EXPECT_FALSE(plan->normal_stop);
    track.observations=3;
    plan=planner.plan(f.input,f.world,2,f.limits);
    ASSERT_TRUE(plan);
    EXPECT_FALSE(f.limits.moving_lead);
    EXPECT_GT(plan->target_speed_mps,3.6);
    track.observations=4;
    f.current.state[3]=5.5;
    EXPECT_FALSE(planner.plan(f.input,f.world,3,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Clearance);
}

TEST(ClassicalPlanner, DepthOnlyLossBrakesWithoutCreditingPastLeadVelocity) {
    const auto points=straight20_points();
    PlannerRouteConfig config;
    config.speed_cap_mps=20./3.6;
    config.mass_kg=1696;
    config.revision=PlannerRouteConfig::kStraight20Revision;
    config.closed_fixture_near_field=true;
    PlanningRoute route(points,config);
    ClassicalPlanner planner(route);
    Fixture f;
    f.current.state={points[0].x_m,points[0].y_m,-.000341,5.5,0};
    f.capture.state=f.current.state;
    f.capture.state[0]-=.22;
    f.scene.corridor={CorridorStatus::UnassociatedObject,4.99,25.99,27.99,1.45,25.99,161,161};
    f.scene.status=MetricStatus::Incomplete;
    f.scene.count=1;
    auto& t=f.scene.tracks[0];
    t.track_id=1;t.class_id=2;t.observations=5;t.status=TrackStatus::Unavailable;
    t.reason=TrackReason::DepthConfirmedLoss;
    t.frame=106;t.source_ns=now-140000000;t.expires_ns=t.source_ns+200000000;
    t.velocity_world_mps={3.6,0};t.unknown_speed_bound_mps=8;
    t.surface_world_m={points[0].x_m+26.,points[0].y_m};
    auto plan=planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(plan);
    EXPECT_FALSE(f.limits.moving_lead);
    EXPECT_EQ(f.limits.lead_speed_mps,0.);
    EXPECT_NEAR(f.limits.clear_m-f.limits.obstacle_gap_m,.62,1e-8);
    EXPECT_LT(plan->target_speed_mps,5.5);
    f.scene.corridor.clear_to_m=23.99;
    f.scene.corridor.first_obstacle_m=23.99;
    EXPECT_FALSE(planner.plan(f.input,f.world,2,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Clearance);
    t.reason=TrackReason::Lost;
    EXPECT_FALSE(planner.plan(f.input,f.world,3,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
    f.scene.count=0;
    EXPECT_FALSE(planner.plan(f.input,f.world,4,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
}

TEST(ClassicalPlanner, MovingLeadKeepsPaceAndLostTrackClosesPlan) {
    Fixture f;
    f.current.state[3]=1.2;
    f.scene.corridor.status=CorridorStatus::DetectedObject;
    f.scene.corridor.clear_to_m=7.99;
    f.scene.corridor.first_obstacle_m=7.99;
    f.scene.count=1;
    auto& track=f.scene.tracks[0];
    track.track_id=1;track.class_id=2;track.observations=5;track.status=TrackStatus::PositionVelocity;
    track.source_ns=f.scene.capture.source_ns;track.frame=f.scene.capture.frame;track.expires_ns=f.scene.expires_ns;
    track.surface_world_m={8.2,0};track.velocity_world_mps={1.,0};
    track.sigma_position_m={.1,.1};track.sigma_velocity_mps={.1,.1};
    track.half_length_m=2;track.half_width_m=1;track.unknown_speed_bound_mps=8;
    track.image_box={2,.9,1100,600,1450,850};
    auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    EXPECT_FALSE(candidate->normal_stop);
    EXPECT_TRUE(f.limits.moving_lead);
    EXPECT_DOUBLE_EQ(f.limits.lead_speed_mps,1.);
    PlanReason reason{};
    EXPECT_TRUE(f.gate.evaluate(*candidate,f.input,f.world,reason)) << unsigned(reason);
    track.status=TrackStatus::Unavailable;
    track.reason=TrackReason::Lost;
    EXPECT_FALSE(f.planner.plan(f.input,f.world,2,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
}

TEST(ClassicalPlanner, FollowingTrajectoryBrakesBeforeEndOfLastObservedCell) {
    Fixture f;
    f.current.state[3]=1.662;
    f.scene.corridor.clear_to_m=6.922;
    f.scene.corridor.status=CorridorStatus::DetectedObject;
    f.scene.corridor.first_obstacle_m=6.922;
    f.scene.count=1;
    auto& track=f.scene.tracks[0];
    track.track_id=1;track.class_id=2;track.observations=5;track.status=TrackStatus::PositionVelocity;
    track.source_ns=f.scene.capture.source_ns;track.frame=f.scene.capture.frame;track.expires_ns=f.scene.expires_ns;
    track.surface_world_m={7.8,0};track.velocity_world_mps={1.016,0};
    track.sigma_position_m={.22,.22};track.sigma_velocity_mps={.1,.1};
    track.half_length_m=2;track.half_width_m=.9;
    const auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    EXPECT_LT(candidate->trajectory.back().x_m+1,f.limits.clear_m);
    PlanReason reason{};
    EXPECT_TRUE(f.gate.evaluate(*candidate,f.input,f.world,reason)) << unsigned(reason);
}

TEST(ClassicalPlanner, OccludedLostBoxKeepsTheCurrentDepthObstacle) {
    Fixture f;
    f.current.state[3]=1.45;
    f.scene.corridor.clear_to_m=11.99;
    f.scene.corridor.status=CorridorStatus::DetectedObject;
    f.scene.corridor.first_obstacle_m=11.99;
    f.scene.count=2;
    auto& visible=f.scene.tracks[0];
    visible.track_id=13;visible.class_id=2;visible.observations=5;
    visible.status=TrackStatus::PositionVelocity;
    visible.source_ns=f.scene.capture.source_ns;visible.frame=f.scene.capture.frame;visible.expires_ns=f.scene.expires_ns;
    visible.surface_world_m={12.03,.08};visible.sigma_position_m={.17,.33};visible.sigma_velocity_mps={.17,.11};
    visible.half_width_m=1.2;visible.half_length_m=2.7;visible.image_box={2,.63,1154,673,1385,883};
    auto& lost=f.scene.tracks[1];
    lost.track_id=14;lost.class_id=0;lost.observations=1;
    lost.status=TrackStatus::Unavailable;lost.reason=TrackReason::Lost;
    lost.source_ns=now-192000000;lost.frame=f.scene.capture.frame-1;
    lost.expires_ns=lost.source_ns+200000000;
    lost.surface_world_m={12.15,-.23};lost.sigma_position_m={.15,.33};
    lost.half_width_m=.45;lost.half_length_m=.45;lost.unknown_speed_bound_mps=3;
    lost.image_box={0,.60,1281,700,1341,740};
    auto candidate=f.planner.plan(f.input,f.world,1,f.limits);
    ASSERT_TRUE(candidate);
    EXPECT_TRUE(f.limits.obstacle);
    EXPECT_LT(f.limits.obstacle_gap_m,visible.surface_world_m.x-f.route.config().front_m);
    lost.image_box.x2=1450;
    EXPECT_FALSE(f.planner.plan(f.input,f.world,2,f.limits));
    EXPECT_EQ(f.limits.reason,PlanReason::Coverage);
}
