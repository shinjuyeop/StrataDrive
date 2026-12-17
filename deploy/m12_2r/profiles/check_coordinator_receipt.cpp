// Build separately against the frozen profile and its unmodified in-process port.
#include "tests/unit/vehicle_coordinator_test.cpp"

namespace {
class ReceiptClock : public CoordinatorTest {
protected:
    void same_turn() {
        normal();
        // w13se. Lifecycle enqueue started 2,464 ns after the speed sample.
        port.now = ns(45) + 2464;
        ASSERT_EQ(coordinator.receive_lifecycle(root(45), port.now), central::CoordinatorReceive::Accepted);
        port.now = ns(45) + 3872;
    }
};

TEST_F(ReceiptClock, ReusingTurnStartAfterLifecycleLatchesClockError) {
    ASSERT_NO_FATAL_FAILURE(same_turn());
    const auto count = port.vehicles.size();
    EXPECT_EQ(coordinator.receive_vehicle(vehicle(45, 2), ns(45)), central::CoordinatorReceive::Latched);
    EXPECT_EQ(coordinator.decision().fault, central::CoordinatorFault::ClockError);
    EXPECT_EQ(port.vehicles.size(), count);
    EXPECT_GT(port.protections, 0u);
}

TEST_F(ReceiptClock, SamplingReceiptKeepsOriginalSourceAndEarlierExpiry) {
    ASSERT_NO_FATAL_FAILURE(same_turn());
    auto request = vehicle(45, 2);
    request.expires_at_ns = ns(90);
    const central::VehicleInputDependency input{ns(43), ns(90)};
    ASSERT_EQ(coordinator.receive_vehicle(request, port.now_ns(), input), central::CoordinatorReceive::Accepted);
    EXPECT_EQ(port.vehicles.back().source_time_ns, ns(45));
    EXPECT_EQ(port.vehicles.back().expires_at_ns, ns(90));
    EXPECT_EQ(coordinator.decision().fault, central::CoordinatorFault::None);
}

TEST_F(ReceiptClock, ExpiredDuringLifecycleCannotBeRenewedByReceipt) {
    ASSERT_NO_FATAL_FAILURE(same_turn());
    const auto count = port.vehicles.size();
    auto request = vehicle(45, 2);
    request.expires_at_ns = port.now_ns();
    EXPECT_EQ(coordinator.receive_vehicle(request, port.now_ns()), central::CoordinatorReceive::Rejected);
    EXPECT_EQ(port.vehicles.size(), count);
}

TEST_F(ReceiptClock, LaterReadCannotHideAnActualClockReversal) {
    ASSERT_NO_FATAL_FAILURE(same_turn());
    port.now = ns(45) + 2463;
    EXPECT_EQ(coordinator.receive_vehicle(vehicle(45, 2), port.now_ns()), central::CoordinatorReceive::Latched);
    EXPECT_EQ(coordinator.decision().fault, central::CoordinatorFault::ClockError);
}
}  // namespace
