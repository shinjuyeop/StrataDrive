#include "active_plan.hpp"
#include <gtest/gtest.h>

namespace {
using namespace stratadrive;
constexpr std::uint64_t ms=1000000;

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
} // namespace
