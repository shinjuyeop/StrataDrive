#include "ordered_spool.hpp"
#include "../../../../interfaces/common/async_evidence.hpp"
#include "../../../../simulation/runtime/rolling_execution_watch.hpp"
#include <gtest/gtest.h>
#include <filesystem>
#include <sstream>

namespace {
using stratadrive::runtime::AsyncEvidence;
struct TemporaryFolder {
    char path[40] = "/tmp/stratadrive-stream-XXXXXX";
    TemporaryFolder() { if (!mkdtemp(path)) throw std::runtime_error("mkdtemp"); }
    ~TemporaryFolder() { std::filesystem::remove_all(path); }
};

TEST(StreamEvidence, PreservesConcurrentProducerOrderAndReportsWriterFailure) {
    std::vector<int> saved;
    AsyncEvidence<int, 4096> evidence([&](int row) { saved.push_back(row); });
    std::array<std::thread,4> threads;
    std::atomic<bool> accepted{true};
    for (int producer=0; producer<4; ++producer)
        threads[producer]=std::thread([&,producer] {
            for (int index=0; index<1000; ++index)
                if (!evidence.append(producer*1000+index)) accepted=false;
        });
    for (auto& thread:threads) thread.join();
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(evidence.finish());
    ASSERT_EQ(saved.size(),4000u);
    std::array<int,4> counts{};
    for (auto row:saved) EXPECT_EQ(row%1000,counts.at(row/1000)++);
    AsyncEvidence<int> failing([](int) { throw std::runtime_error("write failed"); });
    ASSERT_TRUE(failing.append(1));
    EXPECT_FALSE(failing.finish());
}

TEST(StreamEvidence, WatchdogRejectsMissingSlotAfterRingWrapAndExportsOriginalTimes) {
    using namespace stratadrive::simulation;
    TemporaryFolder folder;
    constexpr std::uint64_t origin=1000000000;
    constexpr std::size_t count=520, missing=511;
    RollingJobs jobs(std::string(folder.path)+"/watch",origin,origin+count*native_period,3);
    EXPECT_EQ(jobs.next_wake(origin+1900000,origin+2000000),origin);
    EXPECT_EQ(jobs.next_wake(origin+2000000,origin+2200000),origin+2200000);
    std::vector<std::uint64_t> misses;
    for (std::size_t n=0;n<count;++n) {
        const auto release=origin+n*native_period;
        if (n!=missing) {
            auto job=jobs.begin(release+100,release);
            ASSERT_TRUE(job);
            jobs.finish(job,release+500,20);
        }
        const auto deadline=jobs.miss(release+500);
        if(deadline) misses.push_back(deadline);
        if(n%80==0)std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
    ASSERT_EQ(misses,(std::vector<std::uint64_t>{origin+missing*native_period+native_deadline}));
    std::ostringstream rows;
    jobs.export_rows(rows,origin+count*native_period,misses[0],misses[0]+500);
    const auto csv=rows.str();
    EXPECT_EQ(std::count(csv.begin(),csv.end(),'\n'),count);
    EXPECT_NE(csv.find("3,511,2022000000,2026000000,0,0,0,2026000500,0"),std::string::npos);
}

// Replay the service-loop return around Front slot 23346 in the M12-4 curve.
// The owner's polling grid and the independent monitor share the original release.
TEST(StreamEvidence, FrontServiceReturnAtStartWindowBoundary) {
    using namespace stratadrive::simulation;
    TemporaryFolder folder;
    constexpr std::uint64_t release = 275339821270056ULL;
    constexpr std::uint64_t boundary = release + native_period;
    constexpr std::uint64_t deadline = release + native_deadline;
    for (auto returned : {boundary - 1, boundary, boundary + 1, boundary + 12244}) {
        SCOPED_TRACE(returned);
        RollingJobs jobs(std::string(folder.path) + "/" + std::to_string(returned),
                         release, deadline + native_period, 0);
        const auto poll = M4ReleaseGrid{release, 200000}.after(returned);
        const auto requested = jobs.next_wake(returned, poll);
        const auto actual = std::max(returned, requested) + 6940;
        const auto slot = jobs.begin(actual, requested);
        ASSERT_TRUE(slot);
        const bool original_slot = returned < boundary;
        EXPECT_EQ(requested, original_slot ? release : boundary + 200000);
        EXPECT_EQ(*slot, original_slot ? 0U : 1U);
        jobs.finish(slot, actual + 30000, 30000);
        EXPECT_EQ(jobs.miss(deadline - 1), 0U);
        EXPECT_EQ(jobs.miss(deadline), original_slot ? 0U : deadline);
    }
}

TEST(StreamEvidence, StationaryFrontServicesPendingReleaseOnlyBeforeItsDeadline) {
    using namespace stratadrive::simulation;
    TemporaryFolder folder;
    constexpr std::uint64_t release = 275339821270056ULL;
    constexpr auto deadline = release + native_deadline;
    for (auto returned : {release + native_period, deadline - 30000,
                          deadline - 29999, deadline, deadline + 1}) {
        SCOPED_TRACE(returned);
        RollingJobs jobs(std::string(folder.path) + "/" + std::to_string(returned),
                         release, deadline + native_period, 0);
        const auto poll = M4ReleaseGrid{release, 200000}.after(returned);
        const auto wake = jobs.next_wake(returned, poll, OwnerStartWindow::UntilDeadline);
        EXPECT_EQ(wake, returned < deadline ? release : poll);
        const auto start = std::max(wake, returned);
        const auto slot = jobs.begin(start, wake);
        ASSERT_TRUE(slot);
        jobs.finish(slot, start + 30000, 30000);
        EXPECT_EQ(*slot == 0, returned < deadline);
        EXPECT_EQ(jobs.miss(deadline), returned + 30000 <= deadline ? 0U : deadline);
        EXPECT_FALSE(jobs.begin(start + 30000, wake));
    }
}

}
