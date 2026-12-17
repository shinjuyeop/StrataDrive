#include "native_admission.hpp"
#include <gtest/gtest.h>
namespace {
using namespace stratadrive::m7_native;
constexpr Time due=1000000000000ULL;
Output mixed(){
    Output out;
    out.normal=true;
    out.parent_sequences={31,31,32};
    return out;
}
TEST(M13Cohort,RequireProgressWithinSlotAndAuthority) {
    auto out=mixed();
    auto wait=[&](Time delta,Time cap,Time first,Time next) {
        return wait_for_matching_parents(out,due,due+delta,due+cap,2000000,first,next);
    };
    EXPECT_TRUE(wait(2499999,9000000,0,0));
    EXPECT_FALSE(wait(2500000,9000000,0,0));
    EXPECT_FALSE(wait(2500000,9000000,0,1));
    EXPECT_FALSE(wait(2500000,9000000,2,2));
    EXPECT_FALSE(wait(2500000,9000000,2,1));
    EXPECT_TRUE(wait(2500000,9000000,2,3));
    EXPECT_TRUE(wait(6999999,9000000,2,3));
    EXPECT_FALSE(wait(7000000,9000000,2,3));
    EXPECT_TRUE(wait(7999999,14000000,2,3));
    EXPECT_FALSE(wait(8000000,14000000,2,3));
    EXPECT_FALSE(wait(13000000,12000000,2,3));
    EXPECT_FALSE(wait_for_matching_parents(out,due,due-1,due+9000000,2000000,2,3));
}
TEST(M13Cohort,OnlyAdjacentParentsOnEligibleNormalMotion) {
    auto out=mixed();
    auto wait=[&] {return wait_for_matching_parents(out,due,due+3200000,due+10000000,2000000,1,2);};
    EXPECT_TRUE(wait());
    out.parent_sequences={32,31,32};
    EXPECT_TRUE(wait());
    out.parent_sequences={32,32,32};
    EXPECT_FALSE(wait());
    out.parent_sequences={32,30,31};
    EXPECT_FALSE(wait());
    out.parent_sequences={0,1,1};
    EXPECT_FALSE(wait());
    out=mixed();out.normal_stop=true;
    EXPECT_FALSE(wait());
    out=mixed();out.protection=true;
    EXPECT_FALSE(wait());
    out=mixed();out.normal=false;
    EXPECT_FALSE(wait());
}
}
