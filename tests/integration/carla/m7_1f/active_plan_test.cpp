#include "active_plan.hpp"
#include "applied_batch.hpp"
#include <gtest/gtest.h>

namespace {
using namespace stratadrive;
constexpr std::uint64_t ms=1000000;

TEST(WallActivePlan, RetainDuplicateSlotForControllerOnlyWhileOriginalAuthorityCoversBothSteps) {
    // m1319c. The next controller root was issued 2.217 ms after readiness.
    constexpr auto release=958916559737932ULL, previous=958916554007624ULL;
    constexpr auto ready=958916561746074ULL, controller=958916563759292ULL;
    constexpr auto end=958916590950917ULL, root_end=958916596805549ULL;
    auto defer=[](auto now,auto slot,auto due,auto prior,auto expiry,auto request) {
        return central::defer_active_repeat(now,slot,due,prior,expiry,request);
    };
    EXPECT_TRUE(defer(ready,release,controller,previous,end,root_end));
    EXPECT_FALSE(defer(controller,release,controller,previous,end,root_end));
    EXPECT_FALSE(defer(ready,release,controller,previous,release+20*ms,root_end));
    EXPECT_FALSE(defer(ready,release,controller,previous,end,end-1));
    EXPECT_FALSE(defer(ready,release,release+5500000,previous,end,root_end));
    EXPECT_FALSE(defer(ready,release,controller,release,end,root_end));
    EXPECT_FALSE(defer(ready,release,controller,0,end,root_end));
    EXPECT_FALSE(defer(ready+10*ms,release+10*ms,controller+10*ms,previous,end,root_end));
    EXPECT_FALSE(defer(release-1,release,controller,previous,end,root_end));
}

m12::ActivePlanPacket position(std::uint64_t frame,std::uint64_t at) {
    m12::ActivePlanPacket p{};
    p.kind=m12::ActivePlanPacket::Pose;
    p.epoch=42;p.frame=frame;p.source=at;
    p.imu=p.wheel=at;p.gnss=at-30*ms;
    return p;
}
m12::ActivePlanPacket plan() {
    auto p=position(200,995*ms);
    p.kind=m12::ActivePlanPacket::Plan;
    p.sequence=1;p.release=1000*ms;p.decision=1010*ms;p.expiry=1080*ms;
    p.scene_source=920*ms;p.scene_expiry=1120*ms;p.force_source=990*ms;
    p.goal_x=.8;p.target=.45;p.minimum_deceleration=.3;
    return p;
}
central::AvailableForce force() {
    return {42,2,997*ms,1071*ms,900,5000,-30,210};
}

TEST(WallActivePlan, M1315hFreshMotionCanUseTheSamePowerDeadlineOnlyForTheNewClassicalPlan) {
    constexpr std::uint64_t end=950398439486825,source=950398370368386,slot=950398404214991;
    constexpr std::uint64_t dispatch=950398408066212,scene_end=950398470339919;
    m12::ActiveReference old{{1,2951,950398380298049,0,0,0},{1,0},end,2631,0,.5,1,scene_end,1};
    auto next=old;
    next.pose.sequence=2952;
    next.pose.source_ns=950398398836133;
    next.sequence=2632;
    central::AvailableForce prior{1,source,source,end,1000,5000,0,200,central::ForceProfile::ReceiverPowerLimits};
    auto power=prior;
    power.expires_ns=next.expiry=950398440368387;
    const auto allow=[&](std::uint64_t at=950398408066212) {
        return m12::classical_power_handoff(old,next,at,end,prior,power);
    };
    EXPECT_FALSE(allow());
    power.expires_ns=next.expiry=std::min(power.expires_ns,prior.expires_ns);
    EXPECT_TRUE(allow());
    EXPECT_EQ(m12::active_release(slot,dispatch,end,allow(),false),m12::ActiveRelease::Publish);
    EXPECT_EQ(m12::active_release(slot,dispatch,end,allow(),true),m12::ActiveRelease::Protect);
    EXPECT_EQ(m12::active_release(slot,950398408812386,end,allow(),false),m12::ActiveRelease::Hold);
    EXPECT_FALSE(allow(end-20*ms));
    const auto good=next;
    next.sequence=2631; EXPECT_FALSE(allow());next=good;
    next.pose=old.pose; EXPECT_FALSE(allow());next=good;
    next.target=.3; EXPECT_FALSE(allow());next=good;
    ++next.scene_expiry; EXPECT_FALSE(allow());next=good;
    next.model=4302; EXPECT_FALSE(allow());next=good;
    --power.braking_n; EXPECT_FALSE(allow());power=prior;
    ++power.source_ns; EXPECT_FALSE(allow());
}

TEST(WallActivePlan, UsesOriginalPoseAndStopsAtEarliestAuthorityEnd) {
    m12::ActivePlanState s;
    s.start_epoch(42);
    const auto p=plan();
    ASSERT_TRUE(s.ingest(p,1011*ms,false));
    ASSERT_TRUE(s.ingest(position(201,1005*ms),1011*ms,false));
    const auto a=s.select(1015*ms,1017*ms,201,1005*ms,force());
    ASSERT_TRUE(a);
    EXPECT_EQ(a->sequence,p.sequence);
    EXPECT_EQ(a->pose.source_ns,1005*ms);
    EXPECT_DOUBLE_EQ(a->target,.45);
    EXPECT_EQ(a->expiry,1065*ms+1);
    EXPECT_FALSE(s.select(1015*ms,1017*ms,201,1006*ms,force()));
    EXPECT_FALSE(s.select(1028*ms,1028*ms,201,1005*ms,force()));
    auto reduced=force();
    reduced.braking_n=1;
    EXPECT_FALSE(s.select(1015*ms,1017*ms,201,1005*ms,reduced));
}

TEST(WallActivePlan, RenewalAndEpochOrderingPreserveExistingAuthority) {
    m12::ActivePlanState s;
    s.start_epoch(42);
    auto p=plan();
    ASSERT_TRUE(s.ingest(p,1011*ms,true));
    EXPECT_FALSE(s.ingest(p,1011*ms,true));
    ASSERT_TRUE(s.ingest(position(205,1045*ms),1060*ms,true));
    ASSERT_TRUE(s.ingest(position(206,1055*ms),1060*ms,true));
    p.sequence=2;p.model=4204;p.release+=50*ms;p.decision+=50*ms;
    p.expiry=1120*ms;p.source=1045*ms;p.frame=205;
    EXPECT_FALSE(s.ingest(p,1061*ms,false));
    ASSERT_TRUE(s.ingest(p,1061*ms,true));
    const auto old=s.select(1059*ms,1060*ms,206,1055*ms,force());
    ASSERT_TRUE(old);
    EXPECT_EQ(old->sequence,1u);
    const auto next=s.select(1060*ms,1060*ms,206,1055*ms,force());
    ASSERT_TRUE(next);
    EXPECT_EQ(next->model,4204u);
    p.kind=m12::ActivePlanPacket::Invalidate;p.decision++;
    ASSERT_TRUE(s.ingest(p,1061*ms,true));
    EXPECT_FALSE(s.select(1060*ms,1061*ms,206,1055*ms,force()));
    s.start_epoch(43);
    EXPECT_FALSE(s.ingest(p,1061*ms,true));
}

TEST(WallActivePlan, M134bPoseAgeWitnessIdentifiesTheExaminedFrame) {
    // NX time relative to 862741000000000. The old run did not record
    // which pose Central examined. Compare two input orders at one slot.
    constexpr std::uint64_t check=755419099, physical=750986142;
    auto anchor=position(23995,730853849);
    anchor.gnss=701085641;
    auto p=plan();
    p.frame=anchor.frame;p.source=anchor.source;p.sequence=6815;
    p.release=740232118;p.decision=746532180;p.expiry=820232118;
    p.scene_source=640911717;p.scene_expiry=840911717;p.force_source=701085641;
    auto available=force();
    available.source_ns=740938286;available.expires_ns=810309057;
    m12::ActivePlanState s;
    s.start_epoch(42);
    ASSERT_TRUE(s.ingest(anchor,740232118,false));
    ASSERT_TRUE(s.ingest(p,749749718,false));
    const m12::ActivePlanPacket* examined=nullptr;
    m12::ActiveRejection why{};
    EXPECT_FALSE(s.select(check,check,23997,physical,available,&why,&examined));
    EXPECT_EQ(why,m12::ActiveRejection::PoseAge);
    ASSERT_NE(examined,nullptr);
    EXPECT_EQ(examined->frame,23995u);
    EXPECT_EQ(check-examined->imu,24565250u);
    auto updated=position(23997,physical);
    updated.gnss=physical;
    ASSERT_TRUE(s.ingest(updated,check,false));
    const auto ready=s.select(check,check,23997,physical,available,&why,&examined);
    ASSERT_TRUE(ready);
    EXPECT_EQ(ready->expiry,available.expires_ns);
    ASSERT_NE(examined,nullptr);
    EXPECT_EQ(examined->frame,23997u);
    EXPECT_FALSE(s.select(check,check,23997,physical-1,available,&why,&examined));
    EXPECT_EQ(why,m12::ActiveRejection::PoseIdentity);
    EXPECT_EQ(examined,nullptr);
}

TEST(WallActivePlan, Cc90aPreservesDueJobUntilAnExtendingRequestArrives) {
    // NX time from central-1.transport.csv, relative to 640612000000000.
    constexpr std::uint64_t held=899407179, ready=894433380, accepted=895025340;
    constexpr std::uint64_t replacement=939485466, next_release=902407179;
    EXPECT_TRUE(central::await_active_replacement(ready,held,held));
    EXPECT_FALSE(central::await_active_replacement(accepted,held,replacement));
    EXPECT_LT(accepted,held);
    EXPECT_GT(next_release,held);
    EXPECT_FALSE(central::await_active_replacement(held,held,held));
    EXPECT_FALSE(central::await_active_replacement(ready,held,held-1));
    EXPECT_FALSE(central::await_active_replacement(held-10*ms-1,held,held));
}

TEST(WallActivePlan, M132eRetainsTheDueAllocationForPlan1881) {
    // Original NX monotonic times relative to 824317000000000 ns.
    constexpr std::uint64_t sent=369217502, ready=385817995, release=385391939;
    constexpr std::uint64_t controller=389010058, held=401089560, next=release+10*ms;
    constexpr std::uint64_t accepted=392800894, replacement=432489545;
    constexpr std::uint64_t grant_source=386404674, grant_end=426579968;
    EXPECT_FALSE(central::await_active_replacement(ready,held,held));
    EXPECT_TRUE(central::reserve_active_allocation(ready,release,controller,sent,held,held));
    EXPECT_FALSE(central::reserve_active_allocation(accepted,release,controller,sent,held,replacement));
    EXPECT_FALSE(central::await_active_replacement(accepted,held,replacement));
    EXPECT_GT(accepted,grant_source);
    EXPECT_LT(accepted,controller+central::carla_late_input_wait_ns);
    EXPECT_LT(accepted,next);
    EXPECT_LT(grant_source,next);
    EXPECT_GT(grant_end-release,central::permission_support(central::CommandRenewal::Host10ms));
    EXPECT_LT(held-next,10*ms);
}

TEST(WallActivePlan, AReservationCannotReplaceFreshWorkOrCrossTheFollowingSlot) {
    constexpr auto slot=100*ms, end=slot+16*ms;
    const auto reserve=[&](std::uint64_t previous,std::uint64_t controller,std::uint64_t expiry) {
        return central::reserve_active_allocation(slot+ms,slot,controller,previous,expiry,expiry);
    };
    EXPECT_TRUE(reserve(slot-19*ms,slot+5*ms,end));
    EXPECT_FALSE(reserve(slot-20*ms,slot+5*ms,end));
    EXPECT_FALSE(reserve(slot+1,slot+5*ms,end));
    EXPECT_FALSE(reserve(slot-ms,slot+10*ms-central::carla_late_input_wait_ns,end));
    EXPECT_FALSE(reserve(slot-ms,slot, end));
    EXPECT_FALSE(reserve(slot-ms,slot+5*ms,slot+20*ms+1));
    EXPECT_FALSE(reserve(slot-ms,slot+5*ms,slot+11*ms));
    EXPECT_FALSE(reserve(slot-ms,slot+5*ms,slot+ms));
    EXPECT_FALSE(central::reserve_active_allocation(slot,slot,slot+ms,slot-ms,end,end+1));
    EXPECT_FALSE(central::reserve_active_allocation(slot-1,slot,slot+ms,slot-ms,end,end));
}

TEST(WallActivePlan, S131aObservesReplacementBeforeCommittingTheSlot) {
    // First comparison run on the pinned board, relative to 814569000000000.
    constexpr std::uint64_t slot=394657776, first=394826435, offered=397514729, end=410741532;
    EXPECT_TRUE(m12::await_new_plan(first,end,end,true));
    EXPECT_EQ(m12::active_release(slot,first,end,false,false),m12::ActiveRelease::Wait);
    EXPECT_FALSE(m12::await_new_plan(offered,end,474874341,false));
    EXPECT_EQ(m12::active_release(slot,offered,end,true,false),m12::ActiveRelease::Publish);
    EXPECT_EQ(m12::active_release(slot,offered,end,true,true),m12::ActiveRelease::Protect);
    EXPECT_FALSE(m12::await_new_plan(first,end,end-1,true));
    EXPECT_FALSE(m12::await_new_plan(first,end,end,false));
    EXPECT_FALSE(m12::await_new_plan(end,end,end,true));
}

TEST(WallActivePlan, M1310bDifferentSequenceCannotExtendTheSameScene) {
    // Recorded Controller and planner timestamps. The dispatch is the earliest
    // possible recheck, not evidence of alternate physical admission.
    constexpr std::uint64_t slot=906591064470542, first=906591064478410;
    constexpr std::uint64_t end=906591080460325, dispatch=906591065867647;
    m12::ActiveReference prior{};
    prior.sequence=2210;prior.expiry=end;prior.scene_expiry=end;
    prior.target=.5;prior.minimum_deceleration=1;
    auto next=prior;
    next.sequence=2211;
    EXPECT_FALSE(m12::await_new_plan(first,end,end,false));
    ASSERT_TRUE(m12::same_scene_refresh(prior,next));
    const bool ready=!m12::await_new_plan(first,end,next.expiry,m12::same_scene_refresh(prior,next));
    EXPECT_EQ(m12::active_release(slot,first,end,ready,false),m12::ActiveRelease::Wait);
    EXPECT_EQ(m12::active_release(slot,first,end,ready,true),m12::ActiveRelease::Protect);
    EXPECT_EQ(m12::active_release(slot,slot+4500000,end,ready,false),m12::ActiveRelease::Hold);
    EXPECT_EQ(m12::active_release(slot,end,end,ready,false),m12::ActiveRelease::Protect);
    auto change=next;
    change.model=4302;
    EXPECT_FALSE(m12::same_scene_refresh(prior,change));
    change=next;change.target=.3;
    EXPECT_FALSE(m12::same_scene_refresh(prior,change));
    change=next;change.minimum_deceleration=.8;
    EXPECT_FALSE(m12::same_scene_refresh(prior,change));
    change=next;--change.expiry;
    EXPECT_FALSE(m12::same_scene_refresh(prior,change));
    next.sequence=2213;next.expiry=906591141072756;next.scene_expiry=906591150339873;
    EXPECT_FALSE(m12::same_scene_refresh(prior,next));
    EXPECT_FALSE(m12::await_new_plan(dispatch,end,next.expiry,false));
    EXPECT_EQ(m12::active_release(slot,dispatch,end,true,false),m12::ActiveRelease::Publish);
}

TEST(WallActivePlan, Aim13c7RecordedOrderFitsTheBounded100HzRelease) {
    // NX timestamps in aim13c7/live-plan.jsonl and central-1.events.csv,
    // rebased at 623224000000000 ns. The new plan is offered after the
    // intervening 100 Hz slot and before the original request expires.
    constexpr std::uint64_t old_expiry=454496426, old_slot=438934286;
    constexpr std::uint64_t fast_slot=old_slot+10*ms, next_50hz=old_slot+20*ms;
    constexpr std::uint64_t offered=451052818, allocation_fault=456749725;
    m12::ActivePlanState state;
    state.start_epoch(42);
    auto old=position(454,394522808);
    old.kind=m12::ActivePlanPacket::Plan;
    old.sequence=28;old.release=403736426;old.decision=406066129;old.expiry=old_expiry;
    old.scene_source=254496426;old.scene_expiry=old_expiry;old.force_source=374570931;
    old.goal_x=.697;old.target=.412735849;old.minimum_deceleration=1.;
    ASSERT_TRUE(state.ingest(old,406691467,false));
    ASSERT_TRUE(state.ingest(position(458,434639578),435821341,false));
    const central::AvailableForce current{42,2,424689426,493759782,1000,5000,0,200};
    ASSERT_TRUE(state.select(old_slot,old_slot,458,434639578,current));
    const auto too_short=state.select(fast_slot,fast_slot,458,434639578,current);
    EXPECT_FALSE(too_short);
    EXPECT_EQ(m12::active_release(fast_slot,fast_slot,old_expiry,bool(too_short),false),m12::ActiveRelease::Wait);

    auto replacement=old;
    replacement.frame=458;replacement.source=434639578;replacement.sequence=29;
    replacement.release=448736426;replacement.decision=450224879;replacement.expiry=528736426;
    replacement.scene_source=354527809;replacement.scene_expiry=554527809;replacement.force_source=424689426;
    ASSERT_TRUE(state.ingest(replacement,offered,false));
    EXPECT_FALSE(state.select(fast_slot,offered,458,434639578,current));
    const auto selected=state.select(offered,offered,458,434639578,current);
    ASSERT_TRUE(selected);
    EXPECT_EQ(selected->sequence,29u);
    EXPECT_EQ(selected->expiry,493759782u);
    EXPECT_EQ(m12::active_release(fast_slot,offered,old_expiry,true,false),m12::ActiveRelease::Publish);
    EXPECT_LT(old_expiry,allocation_fault);
    EXPECT_LT(allocation_fault,next_50hz);
    EXPECT_EQ(m12::active_release(fast_slot,old_expiry,old_expiry,true,false),m12::ActiveRelease::Protect);
    EXPECT_EQ(m12::active_release(fast_slot,offered,old_expiry,true,true),m12::ActiveRelease::Protect);
    EXPECT_EQ(m12::active_release(fast_slot,fast_slot+4500000,old_expiry,false,false),m12::ActiveRelease::Hold);
}
} // namespace

TEST(WallActivePlan, StopWaitsForAppliedProofNotLaterSocketArrival) {
    stratadrive::m12::AppliedHistory history;
    history.sent(100, {7029,7029,7030});
    history.sent(101, {7030,7030,7030});
    EXPECT_FALSE(history.lookup(7317,100).matches(90,7030));
    EXPECT_FALSE(history.lookup(7317,0).matches(90,7030));
    EXPECT_FALSE(history.lookup(7317,102).matches(90,7030));
    const auto selected=history.lookup(7318,101);
    EXPECT_TRUE(selected.matches(90,7030));
    EXPECT_FALSE(selected.matches(102,7030));
    EXPECT_FALSE(selected.matches(90,7031));
    for (unsigned i=0;i<128;++i) history.sent(102+i,{7031,7031,7031});
    EXPECT_FALSE(history.lookup(7319,101).matches(90,7030));
    history.sent(300,{0,0,0});
    EXPECT_TRUE(history.lookup(7320,300).matches(290,0));
}
