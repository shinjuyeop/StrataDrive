#include "actuator_socketcan.hpp"
#include "bms_receiver.hpp"
#include "m4_owner_network.hpp"

#include <gtest/gtest.h>
#include <chrono>
#include <stdexcept>
#include <string>
#include <thread>

namespace {
using namespace stratadrive;
using namespace stratadrive::can;
constexpr std::uint64_t kMs = 1000000, kStart = 1000*kMs;

// Real Linux CAN FD transport, logical ECU clocks. The receive wait only
// bounds the test harness and must never enter the command lifetime.
struct Bus {
    socketcan::Endpoint tx, rx;
    Bus(const char* name, std::uint16_t id) : tx(name), rx(name, id) {}
    socketcan::Frame transfer(const socketcan::Frame& frame) {
        const auto start = socketcan::monotonic_time_ns();
        tx.send(frame);
        do {
            if (auto received = rx.receive()) {
                EXPECT_EQ(received->dropped_frames, 0U);
                EXPECT_EQ(received->frame.can_id, frame.can_id);
                return received->frame;
            }
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        } while (socketcan::monotonic_time_ns() - start < 100*kMs);
        throw std::runtime_error("missing vCAN frame");
    }
};

struct BatteryBus {
    Bus bus;
    BmsTxState tx;
    BmsReceiver receiver;
    BmsMessage message;
    explicit BatteryBus(BmsFrameKind kind)
        : bus("vcan_rear", static_cast<std::uint16_t>(kind)), tx{kind},
          receiver({kind, {{0, 1000}, {-500, 500}, {-60, 200}, 200000}}) {
        message.kind = kind;
        message.epoch = 1;
        message.causal_sequence = 7;
        message.local_state = ActuatorLocalState::Normal;
        message.origin = ActuatorOrigin::NormalPath;
    }
    auto deliver(unsigned ms, const BmsParentContext* parent = nullptr) {
        message.source_time_ns = kStart + ms*kMs;
        const auto frame = encode_bms_frame(message, tx).value();
        ++message.sequence;
        const auto received = socketcan::to_bms(bus.transfer(socketcan::to_socketcan(frame)));
        const auto result = receiver.receive(received, message.source_time_ns, parent);
        EXPECT_EQ(result.decision, ActuatorReceiveDecision::Accepted);
        return result;
    }
};

TEST(ControlBoundaryVcan, NewEnvelopesCannotRenewTheSameLimitBatch) {
    for (const auto kind : {BmsFrameKind::PowerLimits, BmsFrameKind::DriveBatteryLimits}) {
        SCOPED_TRACE(static_cast<unsigned>(kind));
        BatteryBus b(kind);
        ASSERT_TRUE(b.receiver.start_session(1, kStart));
        b.message.content = BmsPowerLimits{120000, 200000, BmsLimitReason::Nominal,
                                           BmsLimitReason::Nominal, kStart};
        for (unsigned ms : {0U, 20U, 40U, 60U, 70U}) {
            const auto result = b.deliver(ms);
            EXPECT_EQ(result.usable_rx_advanced, ms == 0);
            for (unsigned i : {0U, 1U}) {
                EXPECT_EQ(result.quality[i], BmsFieldQuality::Usable);
                EXPECT_EQ(b.receiver.last_usable_rx_time_ns(i), kStart);
            }
        }
        const auto sample = b.receiver.current_sample(kStart + 71*kMs);
        ASSERT_TRUE(sample);
        for (unsigned i : {0U, 1U}) EXPECT_EQ(sample->quality[i], BmsFieldQuality::Stale);
        EXPECT_EQ(b.receiver.poll(kStart + 80*kMs - 1), ActuatorReceiverHealth::Receiving);
        EXPECT_EQ(b.receiver.poll(kStart + 80*kMs), ActuatorReceiverHealth::Timeout);
    }
}

TEST(ControlBoundaryVcan, InhibitPreservesThePowerStatusHighWaterMark) {
    BatteryBus b(BmsFrameKind::DrivePermission);
    ASSERT_TRUE(b.receiver.start_session(1, kStart));
    const BmsParentContext parent{1, 7, kStart, kStart + 80*kMs};
    const auto allowed = [&](std::uint64_t now) {
        return bms_permission_allows_normal(b.receiver.current_sample(now).value());
    };
    b.message.content = BmsDriveGrant{BmsDrivePermission::AllowNormal, 12, kStart, kStart, kStart + 70*kMs};
    ASSERT_TRUE(b.deliver(0, &parent).usable_rx_advanced);
    EXPECT_TRUE(allowed(kStart));
    b.message.origin = ActuatorOrigin::LocalProtection;
    b.message.content = BmsDriveGrant{BmsDrivePermission::Inhibit, 0, 0, 0, kStart + 80*kMs};
    ASSERT_TRUE(b.deliver(10).usable_rx_advanced);
    EXPECT_FALSE(allowed(kStart + 10*kMs));
    b.message.origin = ActuatorOrigin::NormalPath;
    b.message.content = BmsDriveGrant{BmsDrivePermission::AllowNormal, 11, kStart, kStart, kStart + 70*kMs};
    EXPECT_EQ(b.deliver(20, &parent).quality[0], BmsFieldQuality::Invalid);
    EXPECT_EQ(b.receiver.last_usable_rx_time_ns(0), kStart + 10*kMs);
    EXPECT_FALSE(allowed(kStart + 20*kMs));
    // Isolate grant expiry from the independent 50 ms parent age check.
    const auto fresh = kStart + 30*kMs;
    const auto expiry = kStart + 45*kMs;
    b.message.content = BmsDriveGrant{BmsDrivePermission::AllowNormal, 13, fresh, fresh, expiry};
    ASSERT_TRUE(b.deliver(30, &parent).usable_rx_advanced);
    EXPECT_TRUE(allowed(expiry - 1));
    EXPECT_FALSE(allowed(expiry));
}

class SteeringReplacementVcan : public ::testing::TestWithParam<int> {
protected:
    static constexpr std::uint32_t epoch = 42;
    Bus bus{"vcan_front", kSteeringCommandId};
    SteeringTxState tx{SteeringFrameKind::Command};
    simulation::m4_detail::Clock clock{false};
    transport::RunGate gate;
    transport::LeafLink link;
    std::array<runtime::LatestSnapshot<simulation::OwnerSensors>, session::kRoleCount> sensors;
    std::array<runtime::LatestSnapshot<simulation::OwnerActuation>, transport::kLeaves> outputs;
    simulation::BmsGateChannel bms;
    std::vector<simulation::M4Event> events;
    transport::Protection observer;
    simulation::m4_detail::PhysicalOwner plant{clock, gate, sensors, outputs, clock.logical, events, observer, epoch};
    simulation::AsyncLeafOwner leaf{transport::Leaf::Steering, clock, gate, link, sensors[2], outputs[0], bms};

    void tick() {
        // Consume feedback as the peer would, independently of command delivery.
        while (link.reports.pop()) {}
        EXPECT_FALSE(link.failed());
        clock.logical += kMs;
        plant.step();
    }
    transport::LeafRequest request(transport::LeafOperation operation) {
        transport::LeafRequest r;
        r.epoch = epoch;
        r.token = 1;
        r.sent_ns = clock.logical;
        r.deadline_ns = clock.logical + 20*kMs;
        r.operation = operation;
        return r;
    }
    void command(std::uint32_t sequence, std::uint64_t expiry) {
        auto r = request(transport::LeafOperation::Frame);
        central::VehicleRequest root{epoch, sequence, clock.logical, clock.logical + 60*kMs, .2, .02, 0, false};
        r.command = central::CommandContext{root, clock.logical, expiry};
        SteeringMessage m;
        m.kind = SteeringFrameKind::Command;
        m.epoch = epoch;
        m.sequence = sequence;
        m.source_time_ns = clock.logical;
        m.local_state = ActuatorLocalState::Normal;
        m.origin = ActuatorOrigin::NormalPath;
        m.angle_rad = sequence ? -.054 : .2;
        const auto frame = encode_steering_frame(m, tx);
        ASSERT_TRUE(frame);
        r.frame = socketcan::to_steering(bus.transfer(socketcan::to_socketcan(*frame)));
        ASSERT_TRUE(link.work.push(r));
        leaf.service();
    }
    void SetUp() override {
        plant.step();
        tick();
        const auto now = clock.logical;
        const session::Plan plan{epoch, now, now + 2000*kMs, now + 20*kMs, now + 40*kMs};
        ASSERT_EQ(leaf.prepare(plan), session::Preparation::Ready);
        while (clock.logical < plan.enable_ns) tick();
        ASSERT_TRUE(leaf.initialize(plan));
        gate.release(epoch);
        for (int i = 0; i < 10; ++i) { tick(); leaf.service(); }
        ASSERT_TRUE(link.work.push(request(transport::LeafOperation::Arm)));
        leaf.service();
    }
};

TEST_P(SteeringReplacementVcan, FreshFrameCannotBridgeAnAuthorityGap) {
    const auto expiry = clock.logical + 20*kMs + 1;
    ASSERT_NO_FATAL_FAILURE(command(0, expiry));
    ASSERT_EQ(leaf.received_commands(), 1U);
    for (int i = 0; i < 19; ++i) { tick(); leaf.service(); }
    tick();
    ASSERT_FALSE(leaf.faulted());
    ASSERT_TRUE(gate.allows(epoch));
    // Keep the same physical tick and vary service across the original boundary.
    clock.logical += static_cast<unsigned>(GetParam() + 1);
    ASSERT_NO_FATAL_FAILURE(command(1, clock.logical + 30*kMs));
    const bool gap = GetParam() >= 0;
    EXPECT_EQ(leaf.received_commands(), gap ? 1U : 2U);
    EXPECT_EQ(leaf.faulted(), gap);
    EXPECT_EQ(gate.allows(epoch), !gap);
    EXPECT_EQ(link.protection.acknowledged(epoch), gap);
    const auto output = outputs[0].read();
    ASSERT_TRUE(output && output->steering);
    EXPECT_EQ(output->steering->mode, gap ? steering::ActuationMode::Hold : steering::ActuationMode::Target);
    ASSERT_EQ(leaf.expiry_observation().has_value(), gap);
    if (gap) {
        const auto& event = *leaf.expiry_observation();
        ASSERT_TRUE(event.accepted.command);
        EXPECT_EQ(event.accepted.command->parent.sequence, 0U);
        EXPECT_EQ(event.observed_ns, clock.logical);
    }
    tick();
    const auto first = sensors[2].read().value().angle.value();
    // The plant starts at +0.1 rad with a 50 ms actuator delay. Observe
    // both queued targets. Only a still-authorized peer may send more work.
    std::uint32_t sequence = 2;
    for (int i = 1; i <= 80; ++i) {
        if (!gap && i % 20 == 0) {
            ASSERT_NO_FATAL_FAILURE(command(sequence++, clock.logical + 30*kMs));
        } else if (!gap) {
            leaf.service();
        }
        tick();
        if (gap) { EXPECT_DOUBLE_EQ(sensors[2].read().value().angle.value().angle_rad, first.angle_rad); }
    }
    EXPECT_EQ(leaf.faulted(), gap);
    ASSERT_TRUE(plant.ok());
    EXPECT_EQ(leaf.received_commands(), gap ? 1U : sequence);
    const auto last = sensors[2].read().value().angle.value();
    ASSERT_GT(last.source_time_ns, first.source_time_ns);
    ASSERT_GT(first.angle_rad, 0);
    RecordProperty("first_rad", std::to_string(first.angle_rad));
    RecordProperty("last_rad", std::to_string(last.angle_rad));
    if (gap) {
        EXPECT_DOUBLE_EQ(last.angle_rad, first.angle_rad);
    } else {
        EXPECT_LT(last.angle_rad, first.angle_rad);
    }
}
INSTANTIATE_TEST_SUITE_P(OffsetNs, SteeringReplacementVcan, ::testing::Values(-1, 0, 1));
}  // namespace
