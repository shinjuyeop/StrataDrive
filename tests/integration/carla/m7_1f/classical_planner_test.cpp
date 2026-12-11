#include "plan_supervisor.hpp"

#include <gtest/gtest.h>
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
TEST(ClassicalPlanner, StaticStopRequiresRealClearanceAndForce) {
    Fixture f;
    f.current.state[3]=1.5;
    f.scene.corridor.status=CorridorStatus::DetectedObject;
    f.scene.corridor.clear_to_m=8.5;
    f.scene.corridor.first_obstacle_m=8.5;
    auto& track=f.scene.tracks[0];
    f.scene.count=1;track.class_id=2;track.observations=5;track.track_id=1;
    track.status=TrackStatus::PositionVelocity;track.source_ns=f.scene.capture.source_ns;
    track.frame=f.scene.capture.frame;track.expires_ns=f.scene.expires_ns;
    track.surface_world_m={8.75,0};track.sigma_position_m={.1,.1};
    track.half_width_m=.8;track.half_length_m=2;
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
