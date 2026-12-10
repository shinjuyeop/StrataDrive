#include "native_execution_watch.hpp"
#include <gtest/gtest.h>

namespace {
using namespace stratadrive::simulation;
constexpr std::uint64_t start = 100000000;
constexpr std::uint64_t generation = 1;

class NativeContinuity : public ::testing::Test {
protected:
    std::filesystem::path directory;
    std::unique_ptr<NativeWatchChannel> publisher;
    std::unique_ptr<NativeMonitorObserver> independent;

    void SetUp() override {
        setenv("STRATADRIVE_M12_TIMING_PROFILE", "bounded-v1", 1);
        setenv("STRATADRIVE_CARLA_PLANT", "1", 1);
        setenv("STRATADRIVE_CARLA_STREAM", "1", 1);
        setenv("STRATADRIVE_BOUNDED_CLOCK", "1", 1);
        setenv("STRATADRIVE_TARGET_MPS", "0.5", 1);
        auto temp = (std::filesystem::temp_directory_path() / "m12-native-watch-XXXXXX").string();
        ASSERT_TRUE(mkdtemp(temp.data()));
        directory = temp;
        const auto path = (directory / "watch.bin").string();
        publisher = std::make_unique<NativeWatchChannel>(path, true);
        independent = std::make_unique<NativeMonitorObserver>(path);
        ASSERT_TRUE(publisher->bounded());
        auto& state = publisher->get();
        state.enable = start;
        state.stop = start + 100000000;
        state.epoch = 42;
        state.generation = generation;
    }

    void TearDown() override {
        independent.reset();
        publisher.reset();
        if (!directory.empty()) std::filesystem::remove_all(directory);
    }
};

TEST_F(NativeContinuity, PeerDetectsMonitorSilenceWhileControlStillCompletes) {
    auto& mapping = *publisher->bounded();
    mapping.owner_progress.finish(start + 6000000, start, control_continuity_ns);
    EXPECT_EQ(watch_continuity(mapping, generation, start + 8000000, false), 0u);
    EXPECT_EQ(independent->poll(start + 7999999), 0u);
    EXPECT_EQ(independent->poll(start + 8000000), 42u);
    EXPECT_EQ(mapping.shared.fault_deadline, start + 8000000);
}

TEST_F(NativeContinuity, MonitorDetectsControlSilenceBeforeInputCanResume) {
    auto& mapping = *publisher->bounded();
    mapping.monitor_progress.finish(start + 6000000, start, monitor_continuity_ns);
    EXPECT_EQ(watch_continuity(mapping, generation, start + 9999999, false), 0u);
    EXPECT_EQ(watch_continuity(mapping, generation, start + 10000000, false), 42u);
    mapping.owner_progress.finish(start + 10000001, start, control_continuity_ns);
    EXPECT_EQ(independent->poll(start + 10000002), 42u);
    EXPECT_EQ(mapping.shared.fault_deadline, start + 10000000);
}

TEST_F(NativeContinuity, OperatingControlLimitAllowsShortWaitButCatchesSustainedSilence) {
    auto& mapping = *publisher->bounded();
    setenv("STRATADRIVE_M13_EXECUTION", "service-v2", 1);
    NativeMonitorObserver operating{(directory / "watch.bin").string()};
    const auto operating_limit = native_control_continuity_limit();
    unsetenv("STRATADRIVE_M13_EXECUTION");
    ASSERT_EQ(operating_limit, 20000000u);
    EXPECT_EQ(native_control_continuity_limit(), control_continuity_ns);

    mapping.monitor_progress.finish(start + 6000000, start, monitor_continuity_ns);
    mapping.monitor_progress.finish(start + 12000000, start, monitor_continuity_ns);
    mapping.monitor_progress.finish(start + 18000000, start, monitor_continuity_ns);
    EXPECT_EQ(operating.poll(start + 16474788), 0u);
    EXPECT_EQ(operating.poll(start + operating_limit - 1), 0u);
    EXPECT_EQ(operating.poll(start + operating_limit), 42u);
    EXPECT_EQ(mapping.shared.fault_deadline, start + operating_limit);
}

TEST_F(NativeContinuity, LegacyFileCannotBeOpenedAsBoundedOrViceVersa) {
    const auto path = (directory / "watch.bin").string();
    unsetenv("STRATADRIVE_M12_TIMING_PROFILE");
    EXPECT_THROW(NativeMonitorObserver{path}, std::runtime_error);
    const auto legacy = (directory / "strict.bin").string();
    NativeWatchChannel strict(legacy, true);
    EXPECT_EQ(std::filesystem::file_size(legacy), 160056u);
    setenv("STRATADRIVE_M12_TIMING_PROFILE", "bounded-v1", 1);
    EXPECT_THROW(NativeMonitorObserver{legacy}, std::runtime_error);
}
}  // namespace
