#include "vehicle_coordinator.hpp"
#include "control_diagnostics.hpp"

#include <gtest/gtest.h>
#include <algorithm>
#include <string>
#include <vector>

namespace {
using namespace stratadrive;
constexpr std::uint64_t kStart=1000000000,kMs=1000000;
std::uint64_t ns(std::uint32_t ms) { return kStart+ms*kMs; }
class Port : public central::CoordinatorPort {
public:
    std::uint64_t now{kStart}, power_delay_ns{0}, health_delay_ns{0}; std::uint32_t epoch{3};
    bool ready{true},health{true},arm_ok{true},power_ok{true},commands_ok{true},root_ok{true},stop_ok{true},protect_ok{true};
    std::size_t protections{0},arms{0},handoffs{0};
    std::vector<std::string> events;
    std::optional<central::VehicleManagementOutput> sent_power;
    std::vector<central::AllocatedCommands> commands;
    std::vector<central::LifecycleRequest> lifecycles; std::vector<central::VehicleRequest> vehicles;
    std::optional<central::TransportFaultObservation> transport;
    std::optional<central::TransportFaultObservation> transport_observation() const noexcept override { return transport; }
    std::uint64_t now_ns() noexcept override { return now; }
    bool session_ready(central::CoordinatorSession s) noexcept override { return ready && s.epoch==epoch; }
    bool healthy(std::uint32_t e) noexcept override { events.emplace_back("health"); now+=health_delay_ns; return health && e==epoch; }
    bool authorize_lifecycle(const central::LifecycleRequest& r) noexcept override { events.emplace_back("lifecycle"); lifecycles.push_back(r); return root_ok; }
    bool authorize_vehicle(const central::VehicleRequest& r) noexcept override { events.emplace_back("vehicle"); vehicles.push_back(r); return root_ok; }
    bool arm(std::uint32_t) noexcept override { events.emplace_back("arm"); ++arms; return arm_ok; }
    bool deliver_power(const central::VehicleManagementOutput& p) noexcept override { events.emplace_back("power"); sent_power=p; now+=power_delay_ns; return power_ok; }
    std::optional<can::BmsCurrentSample> current_permission() noexcept override {
        events.emplace_back("permission");
        if(!sent_power) return std::nullopt;
        return can::BmsCurrentSample{sent_power->drive_permission,{can::BmsFieldQuality::Usable,can::BmsFieldQuality::NotApplicable,can::BmsFieldQuality::NotApplicable}};
    }
    bool deliver_commands(const central::AllocatedCommands& c) noexcept override { events.emplace_back("commands"); commands.push_back(c); return commands_ok; }
    bool select_stop(const central::NormalStopPlan&) noexcept override { events.emplace_back("stop"); ++handoffs; return stop_ok; }
    bool protect() noexcept override { events.emplace_back("protect"); ++protections; return protect_ok; }
};
template<class M> void meta(M& m,std::uint32_t ms) {
    m.epoch=3; m.sequence=ms/10; m.source_time_ns=ns(ms); m.origin=can::ActuatorOrigin::NormalPath; m.local_state=can::ActuatorLocalState::Normal;
}
central::NormalDriveReadinessInputs feedback(std::uint32_t ms,bool ready) {
    central::NormalDriveReadinessInputs in; in.epoch=3; in.session_enable_ns=kStart;
    in.front.health.emplace(); in.rear.health.emplace(); meta(*in.front.health,ms); meta(*in.rear.health,ms);
    in.front.health->phase=in.rear.health->phase=zone::ZonePhase::Ready;
    in.rear.health->scope=zone::ZoneScope::Rear; in.front.health->ready_for_normal=in.rear.health->ready_for_normal=true;
    in.front.steering_actual.emplace(); meta(*in.front.steering_actual,ms); in.front.steering_actual->kind=can::SteeringFrameKind::Actual; in.front.steering_actual->angle_rad=0;
    in.front.brake_actual.emplace(); meta(*in.front.brake_actual,ms); in.front.brake_actual->kind=can::BrakeFrameKind::Actual; in.front.brake_actual->pressure_pa=100000;
    in.rear.drive_actual.emplace(); meta(*in.rear.drive_actual,ms); in.rear.drive_actual->kind=can::DriveFrameKind::Actual;
    in.rear.drive_actual->torque_nm=0; in.rear.drive_actual->wheel_speed=can::DriveWheelSpeed{0,ns(ms)};
    can::BmsMessage power,limits; meta(power,ms); meta(limits,ms); power.kind=can::BmsFrameKind::PowerStatus; limits.kind=can::BmsFrameKind::PowerLimits;
    can::BmsPowerStatus p; p.state=ready?can::BmsPowerState::HvReady:can::BmsPowerState::Off; p.positive_contactor_closed=p.negative_contactor_closed=ready;
    p.precharge_contactor_closed=false; p.hv_bus_voltage_v=ready?400:0; p.condition_bits=7; p.condition_validity=31; p.input_time_ns=ns(ms); power.content=p;
    limits.content=can::BmsPowerLimits{30000,80000,can::BmsLimitReason::Nominal,can::BmsLimitReason::Nominal,ns(ms)};
    const can::BmsQualities q{can::BmsFieldQuality::Usable,can::BmsFieldQuality::Usable,can::BmsFieldQuality::NotApplicable};
    in.rear.power_status=can::BmsCurrentSample{power,q}; in.rear.power_limits=can::BmsCurrentSample{limits,q}; return in;
}
class CoordinatorTest : public ::testing::Test {
protected:
    Port port; central::VehicleCoordinator coordinator{port}; std::uint32_t lifecycle_sequence{0};
    void SetUp() override { ASSERT_TRUE(coordinator.start_session({3,kStart})); }
    central::LifecycleRequest root(std::uint32_t ms) { return {{3,lifecycle_sequence++,ns(ms),ns(ms+60)},can::BmsPowerAction::Enable}; }
    central::VehicleRequest vehicle(std::uint32_t ms,std::uint32_t sequence=0) { return {3,sequence,ns(ms),ns(ms+60),.2,0,0,false}; }
    void request(std::uint32_t ms) { port.now=ns(ms); ASSERT_EQ(coordinator.receive_lifecycle(root(ms),port.now),central::CoordinatorReceive::Accepted); }
    central::NormalDriveReadinessInputs inputs(std::uint32_t ms,bool ready=true) {
        auto in=feedback(ms,ready);
        if(port.sent_power) { in.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
            std::get<can::BmsPowerStatus>(in.rear.power_status->message.content).accepted_request_source_time_ns=port.sent_power->power_request.source_time_ns; }
        return in;
    }
    void tick(std::uint32_t ms,bool ready=true) { port.now=ns(ms); ASSERT_TRUE(coordinator.tick(inputs(ms,ready),port.now)); }
    void normal() {
        request(10); tick(10,false); request(20); tick(20); ASSERT_TRUE(coordinator.decision().normal_armed);
        ASSERT_EQ(coordinator.receive_vehicle(vehicle(20),port.now),central::CoordinatorReceive::Accepted);
        request(30); tick(30); ASSERT_EQ(coordinator.receive_vehicle(vehicle(30,1),port.now),central::CoordinatorReceive::Accepted); tick(40); ASSERT_FALSE(port.commands.empty());
    }
    central::NormalStopRequest stop(std::uint32_t ms,std::uint32_t sequence=0) { return {{3,sequence,ns(ms),ns(ms+60)},0}; }
};
TEST(Coordinator, BeforeTrustedInitNoPortsOrOutputsAreUsed) {
    Port port; central::VehicleCoordinator c{port}; EXPECT_FALSE(c.tick({},kStart));
    EXPECT_EQ(c.receive_lifecycle({{3,0,kStart,kStart+60*kMs},can::BmsPowerAction::Enable},kStart),central::CoordinatorReceive::NotInitialized);
    EXPECT_TRUE(port.events.empty()); EXPECT_FALSE(c.start_session({0,kStart}));
}
TEST_F(CoordinatorTest, StopAgeBetweenManagementReleasesKeepsOriginalRootAndImmediateDiagnosticCause) {
    diagnostics::EventQueue queue(10,20);diagnostics::ControlDiagnostics hook(queue,{10,20,diagnostics::Domain::Simulation,7,1});
    ASSERT_TRUE(hook.start_session(3,kStart));
    normal();port.now=ns(41);const auto original=stop(41);
    ASSERT_EQ(coordinator.receive_stop(original,port.now),central::CoordinatorReceive::Accepted);
    for(unsigned t:{50U,60U,70U,80U,90U})tick(t);
    ASSERT_EQ(coordinator.decision().fault,central::CoordinatorFault::None);
    const auto jobs=port.commands.size(),powers=port.lifecycles.size();
    port.now=ns(91);coordinator.tick(inputs(91),port.now,false);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::None);
    // No new management job is due. The original50ms age is exclusive here.
    port.now=ns(91)+1;coordinator.tick(inputs(91),port.now,false);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::Stop);
    EXPECT_EQ(coordinator.decision().stop.fault,central::NormalStopFault::RequestLost);
    EXPECT_TRUE(coordinator.decision().protection_selected);
    EXPECT_EQ(port.commands.size(),jobs);EXPECT_EQ(port.lifecycles.size(),powers);
    const auto& fault=coordinator.normal_stop().fault_observations()[0];
    ASSERT_TRUE(fault);ASSERT_TRUE(fault->request);
    EXPECT_EQ(fault->observed_ns,ns(91)+1);
    EXPECT_EQ(fault->request->identity.source_time_ns,original.identity.source_time_ns);
    EXPECT_EQ(fault->request->identity.expires_at_ns,original.identity.expires_at_ns);
    hook.observe(coordinator,ns(92));hook.observe(coordinator,ns(93));
    diagnostics::Ledger ledger;diagnostics::Event event;std::optional<diagnostics::Event> root_event;
    while(queue.pop(event)) {
        ASSERT_EQ(ledger.record(event),diagnostics::Result::Accepted);
        if(event.kind==diagnostics::Kind::Fault)root_event=event;
    }
    ASSERT_EQ(ledger.records().size(),1U);ASSERT_TRUE(root_event);
    EXPECT_EQ(static_cast<unsigned>(root_event->key.code),0x1105U);
    EXPECT_EQ(root_event->times[2].ns,ns(91)+1);
    EXPECT_EQ(root_event->command.source.ns,original.identity.source_time_ns);
    EXPECT_EQ(root_event->command.expiry.ns,original.identity.expires_at_ns);
    EXPECT_EQ(ledger.records()[0].count,1U);
}
TEST(Coordinator, DeferredExternalAllocationCannotAdmitAStaleReleaseAndThenSkipTheCurrentSlot) {
    struct DeferredPort final:Port {
        bool withheld{false};std::uint64_t checked_release{0};
        bool allocation_ready(const central::VehicleManagementOutput& out,std::uint64_t release) noexcept override {
            checked_release=release;
            const auto& grant=std::get<can::BmsDriveGrant>(out.drive_permission.content);
            return !withheld && grant.expires_at_ns>release+18*kMs;
        }
    } port;
    central::VehicleCoordinator core(port,{true,central::CommandRenewal::Host10ms});
    ASSERT_TRUE(core.start_session({3,kStart}));
    for(unsigned t:{10U,20U}) {
        port.withheld=t==20;port.now=ns(t);
        ASSERT_EQ(core.receive_lifecycle({{3,t/10-1,ns(t),ns(t+60)},can::BmsPowerAction::Enable},port.now),central::CoordinatorReceive::Accepted);
        auto in=feedback(t,t==20);
        if(t==20)in.front.steering_actual->source_time_ns=ns(9);
        if(port.sent_power){in.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
            std::get<can::BmsPowerStatus>(in.rear.power_status->message.content).accepted_request_source_time_ns=port.sent_power->power_request.source_time_ns;}
        ASSERT_TRUE(core.tick(in,port.now));
    }
    ASSERT_TRUE(core.decision().normal_armed);
    ASSERT_EQ(core.receive_vehicle({3,0,ns(20),ns(80),.2,0,0,false},port.now),central::CoordinatorReceive::Accepted);
    // The 20ms grant is delivered only after the 30ms allocation slot starts.
    // Its original39ms+1 expiry supports20ms+18ms but not30ms+18ms.
    // It must not qualify against the older waiting slot and then record30ms.
    ASSERT_EQ(std::get<can::BmsDriveGrant>(port.sent_power->drive_permission.content).expires_at_ns,ns(39)+1);
    port.withheld=false;port.now=ns(34);
    core.tick(feedback(34,true),port.now,false);
    EXPECT_EQ(port.checked_release,ns(30));
    EXPECT_TRUE(port.commands.empty());
    EXPECT_EQ(core.decision().fault,central::CoordinatorFault::None);
    // A genuinely new management grant and request can serve the current slot.
    port.now=ns(36);
    ASSERT_EQ(core.receive_lifecycle({{3,2,ns(36),ns(96)},can::BmsPowerAction::Enable},port.now),central::CoordinatorReceive::Accepted);
    ASSERT_EQ(core.receive_vehicle({3,1,ns(36),ns(96),.2,0,0,false},port.now),central::CoordinatorReceive::Accepted);
    auto in=feedback(36,true);in.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
    std::get<can::BmsPowerStatus>(in.rear.power_status->message.content).accepted_request_source_time_ns=port.sent_power->power_request.source_time_ns;
    core.tick(in,port.now);
    ASSERT_EQ(port.commands.size(),1U);EXPECT_EQ(port.checked_release,ns(30));
    EXPECT_EQ(port.commands.back().parent.source_time_ns,ns(36));
    EXPECT_EQ(core.next_allocation_ns(),ns(40));
}
TEST(Coordinator, DeferredAllocationPassesOriginalDueAndCurrentReleaseWithoutReusingACompletedJob) {
    struct DelayedPort final:Port {
        bool withheld{false};std::uint64_t checked_due{0},checked_release{0};
        bool allocation_ready(const central::VehicleManagementOutput& out,std::uint64_t release,std::uint64_t due) noexcept override {
            checked_due=due;checked_release=release;
            return !withheld && out.drive_permission.source_time_ns>=due &&
                std::get<can::BmsDriveGrant>(out.drive_permission.content).expires_at_ns>release+18*kMs;
        }
    } port;
    central::VehicleCoordinator core(port,{true,central::CommandRenewal::Host10ms});
    ASSERT_TRUE(core.start_session({3,kStart}));
    for(unsigned t:{10U,20U}) {
        port.withheld=t==20;port.now=ns(t);
        ASSERT_EQ(core.receive_lifecycle({{3,t/10-1,ns(t),ns(t+60)},can::BmsPowerAction::Enable},port.now),central::CoordinatorReceive::Accepted);
        auto in=feedback(t,t==20);
        if(port.sent_power){in.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
            std::get<can::BmsPowerStatus>(in.rear.power_status->message.content).accepted_request_source_time_ns=port.sent_power->power_request.source_time_ns;}
        core.tick(in,port.now);
    }
    ASSERT_TRUE(core.decision().normal_armed);
    ASSERT_EQ(core.receive_vehicle({3,0,ns(20),ns(80),.2,0,0,false},port.now),central::CoordinatorReceive::Accepted);
    port.withheld=false;port.now=ns(34);core.tick(feedback(34,true),port.now,false);
    EXPECT_EQ(port.checked_due,ns(20));EXPECT_EQ(port.checked_release,ns(30));
    EXPECT_GT(std::get<can::BmsDriveGrant>(port.sent_power->drive_permission.content).expires_at_ns,ns(48));
    EXPECT_EQ(core.decision().fault,central::CoordinatorFault::None);
    ASSERT_EQ(port.commands.size(),1U);EXPECT_EQ(port.checked_due,ns(20));EXPECT_EQ(port.checked_release,ns(30));
    EXPECT_EQ(core.next_allocation_ns(),ns(40));
    EXPECT_EQ(port.commands.back().parent.source_time_ns,ns(20));
    port.now=ns(40);core.tick(feedback(40,true),port.now,false);
    EXPECT_EQ(port.checked_due,ns(40));EXPECT_EQ(port.commands.size(),1U);
}
TEST(Coordinator, HostAllocationOnManagementGridAcceptsTheCurrentGrantDespiteEnablePhase) {
    struct PhasedPort final:Port {
        bool withheld{false};std::uint64_t checked_due{0};
        bool allocation_ready(const central::VehicleManagementOutput& out,std::uint64_t release,std::uint64_t due) noexcept override {
            checked_due=due;
            return !withheld && out.drive_permission.source_time_ns>=due &&
                std::get<can::BmsDriveGrant>(out.drive_permission.content).expires_at_ns>release+18*kMs;
        }
    } port;
    central::VehicleCoordinator core(port,{true,central::CommandRenewal::Host10ms});
    ASSERT_TRUE(core.align_allocation_releases(4*kMs));
    const auto enable=kStart+451751;
    port.now=enable;
    ASSERT_TRUE(core.start_session({3,enable}));
    EXPECT_FALSE(core.align_allocation_releases(6*kMs));
    EXPECT_EQ(core.next_allocation_ns(),ns(14));
    const auto input=[&](unsigned t) {
        auto in=feedback(t,t>=24);
        in.session_enable_ns=enable;
        if(port.sent_power) {
            in.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
            std::get<can::BmsPowerStatus>(in.rear.power_status->message.content).accepted_request_source_time_ns=
                port.sent_power->power_request.source_time_ns;
        }
        return in;
    };
    for(unsigned t:{14U,24U}) {
        port.withheld=t==24;
        port.now=ns(t)+211964;
        ASSERT_EQ(core.receive_lifecycle({{3,(t-14)/10,port.now,port.now+60*kMs},can::BmsPowerAction::Enable},port.now),
                  central::CoordinatorReceive::Accepted);
        core.tick(input(t),port.now);
    }
    ASSERT_TRUE(core.decision().normal_armed);
    ASSERT_EQ(core.receive_vehicle({3,0,port.now,port.now+60*kMs,.2,0,0,false},port.now),central::CoordinatorReceive::Accepted);
    port.withheld=false;
    port.now=ns(24)+453458;
    core.tick(input(24),port.now,false);
    ASSERT_EQ(port.commands.size(),1U);
    EXPECT_EQ(core.next_allocation_ns(),ns(34));
    // This actual grant precedes the old enable-relative 34.451751ms slot.
    // It was issued on the current management slot and retains its own expiry.
    port.now=ns(34)+211964;
    core.tick(input(34),port.now);
    ASSERT_EQ(port.commands.size(),2U);
    EXPECT_EQ(port.checked_due,ns(34));
    EXPECT_EQ(core.next_allocation_ns(),ns(44));
    EXPECT_EQ(core.decision().fault,central::CoordinatorFault::None);
}
TEST(Coordinator, PermissionCallbackCrossingAReleaseCannotMoveAnAlreadyCheckedJobToThatSlot) {
    struct DelayedPort final:Port {
        std::uint64_t delay{0};
        std::optional<can::BmsCurrentSample> current_permission() noexcept override {
            auto sample=Port::current_permission();now+=delay;return sample;
        }
    } port;
    central::VehicleCoordinator core(port,{true,central::CommandRenewal::Host10ms});
    ASSERT_TRUE(core.start_session({3,kStart}));
    const auto input=[&](unsigned t) {
        auto in=feedback(t,t>=20);
        if(port.sent_power){in.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
            std::get<can::BmsPowerStatus>(in.rear.power_status->message.content).accepted_request_source_time_ns=port.sent_power->power_request.source_time_ns;}
        return in;
    };
    for(unsigned t:{10U,20U}) {
        port.now=ns(t);
        ASSERT_EQ(core.receive_lifecycle({{3,t/10-1,ns(t),ns(t+60)},can::BmsPowerAction::Enable},port.now),central::CoordinatorReceive::Accepted);
        core.tick(input(t),port.now);
    }
    ASSERT_TRUE(core.decision().normal_armed);
    ASSERT_EQ(core.receive_vehicle({3,0,ns(20),ns(80),.2,0,0,false},port.now),central::CoordinatorReceive::Accepted);
    port.now=ns(34);port.delay=7*kMs;
    core.tick(input(34),port.now);
    EXPECT_EQ(port.now,ns(41));EXPECT_TRUE(port.commands.empty());
    EXPECT_EQ(core.decision().fault,central::CoordinatorFault::None);
    EXPECT_EQ(core.next_allocation_ns(),ns(30));
}
TEST(Coordinator, ExplicitMassRadiusAndDerivedProvenanceReachAllocation) {
    for(bool calibrated:{false,true}) {
        Port port;central::AllocationConfig config;
        if(calibrated){config.mass_kg=1696;config.wheel_radius_m=.355;}
        central::VehicleCoordinator c(port,{},config);ASSERT_TRUE(c.start_session({3,kStart}));
        for(unsigned t=10;t<=40;t+=10) {
            port.now=ns(t);
            ASSERT_EQ(c.receive_lifecycle({{3,t/10-1,ns(t),ns(t+60)},can::BmsPowerAction::Enable},port.now),central::CoordinatorReceive::Accepted);
            auto f=feedback(t,t>=20);f.front.brake_actual->pressure_pa=0;
            if(port.sent_power){f.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
                std::get<can::BmsPowerStatus>(f.rear.power_status->message.content).accepted_request_source_time_ns=port.sent_power->power_request.source_time_ns;}
            ASSERT_TRUE(c.tick(f,port.now));
            if(t==20){ASSERT_EQ(c.receive_vehicle({3,0,ns(20),ns(50)+1,.2,0,0,false},port.now,
                central::VehicleInputDependency{ns(10),ns(70)+1}),central::CoordinatorReceive::Accepted);}
        }
        ASSERT_FALSE(port.commands.empty());const auto& out=port.commands.back();
        // 0.2 * 1696 * .355 = 120.416 Nm, encoded on the 0.1 Nm grid.
        EXPECT_NEAR(*out.drive.torque_nm,calibrated?120.4:60.,1e-9);
        EXPECT_EQ(out.parent.source_time_ns,ns(20));EXPECT_EQ(out.oldest_input_time_ns,ns(10));
    }
}
TEST_F(CoordinatorTest, StartupPermissionArmAndTwentyMillisecondAllocationFollowOneOwnerOrder) {
    normal(); EXPECT_EQ(port.arms,1U); EXPECT_EQ(port.commands.size(),1U);
    const auto& c=port.commands.front(); EXPECT_EQ(c.parent.sequence,1U); EXPECT_EQ(c.parent.source_time_ns,ns(30)); EXPECT_EQ(c.steering.source_time_ns,ns(40));
    const std::vector<std::string> tail{"health","power","permission","commands"};
    ASSERT_GE(port.events.size(),tail.size()); EXPECT_EQ(std::vector<std::string>(port.events.end()-4,port.events.end()),tail);
}
TEST_F(CoordinatorTest, VehicleCannotArmBeforeReadinessAndActiveShutdownRequiresControlledStop) {
    EXPECT_EQ(coordinator.receive_vehicle(vehicle(10),kStart),central::CoordinatorReceive::NotReady); normal();
    auto shutdown=root(40); shutdown.action=can::BmsPowerAction::Shutdown;
    EXPECT_EQ(coordinator.receive_lifecycle(shutdown,port.now),central::CoordinatorReceive::StopRequired);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::None);
}
TEST_F(CoordinatorTest, DuplicatesAndRejectedMutationDoNotReauthorizeOrRenewRoots) {
    port.now=ns(10); auto r=root(10); ASSERT_EQ(coordinator.receive_lifecycle(r,port.now),central::CoordinatorReceive::Accepted);
    EXPECT_EQ(coordinator.receive_lifecycle(r,port.now),central::CoordinatorReceive::Unchanged); EXPECT_EQ(port.lifecycles.size(),1U);
    r.identity.expires_at_ns+=kMs; EXPECT_EQ(coordinator.receive_lifecycle(r,port.now),central::CoordinatorReceive::Rejected); EXPECT_EQ(port.lifecycles.size(),1U);
}
TEST_F(CoordinatorTest, MissingStartupFeedbackUsesBoundedWaitAndCannotBeHealedByFreshInputs) {
    for(std::uint32_t ms=10;ms<=80;ms+=10) { port.now=ns(ms); auto in=feedback(ms,false); in.front.brake_actual.reset(); coordinator.tick(in,port.now); }
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::Management); EXPECT_EQ(port.protections,1U); tick(90,false);
    EXPECT_FALSE(coordinator.decision().management.normal_allowed); EXPECT_EQ(port.protections,1U);
}
TEST_F(CoordinatorTest, SourceLossAndWrongSessionCloseTheNormalPathBeforeAnyNewDelivery) {
    normal(); const auto count=port.commands.size(); auto in=inputs(50); in.front.health.reset(); port.now=ns(50);
    coordinator.tick(in,port.now); EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::Management);
    EXPECT_EQ(port.commands.size(),count); EXPECT_FALSE(coordinator.decision().management.normal_allowed);
}
TEST_F(CoordinatorTest, WrongFeedbackEpochProtectsBeforePowerOutput) {
    port.now=ns(10); auto in=feedback(10,false); in.epoch=4; coordinator.tick(in,port.now);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::SessionMismatch); EXPECT_FALSE(port.sent_power); EXPECT_EQ(port.protections,1U);
}
TEST_F(CoordinatorTest, RootDeliveryFailureLatchesAndCannotBeRetriedByPacketFlood) {
    port.root_ok=false; port.protect_ok=false; port.now=ns(10); const auto r=root(10);
    EXPECT_EQ(coordinator.receive_lifecycle(r,port.now),central::CoordinatorReceive::Latched);
    for(int i=0;i<20;++i) EXPECT_EQ(coordinator.receive_lifecycle(r,port.now),central::CoordinatorReceive::Latched);
    EXPECT_EQ(port.protections,1U); tick(10,false); EXPECT_EQ(port.protections,2U);
    port.protect_ok=true; tick(20,false); EXPECT_EQ(port.protections,3U); tick(30,false); EXPECT_EQ(port.protections,3U);
}
TEST_F(CoordinatorTest, PartialArmFailureSelectsProtectionAndSendsNoAllowNormal) {
    request(10); tick(10,false); request(20); port.arm_ok=false; tick(20);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::Arm); EXPECT_EQ(port.protections,1U);
    ASSERT_TRUE(port.sent_power); EXPECT_EQ(std::get<can::BmsDriveGrant>(port.sent_power->drive_permission.content).permission,can::BmsDrivePermission::Inhibit);
}
TEST_F(CoordinatorTest, PowerAndCommandFailuresDoNotRetryNormalOutput) {
    normal(); port.commands_ok=false; request(50); tick(50); port.now=ns(60);
    ASSERT_EQ(coordinator.receive_vehicle(vehicle(60,2),port.now),central::CoordinatorReceive::Accepted); tick(60);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::CommandDelivery); EXPECT_EQ(port.protections,1U);
    const auto count=port.commands.size(); tick(70); EXPECT_EQ(port.commands.size(),count);
}
TEST_F(CoordinatorTest, PowerDeliveryFailureSkipsAllocationAndSelectsProtection) {
    port.power_ok=false; request(10); tick(10,false); EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::PowerDelivery);
    EXPECT_TRUE(port.commands.empty()); EXPECT_EQ(port.protections,1U);
}
TEST_F(CoordinatorTest, CallbackOverrunAndClockRollbackNeverDispatchLaterNormalCommands) {
    port.power_delay_ns=31*kMs; request(10); tick(10,false); EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::ControlDeadline);
    EXPECT_TRUE(port.commands.empty()); coordinator.tick({},ns(9)); EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::ClockError);
}
TEST_F(CoordinatorTest, QuietRequestRenewalCannotReplaceAnOverdueRunnable) {
    request(10); tick(10,false); port.now=ns(41);
    EXPECT_EQ(coordinator.receive_lifecycle(root(41),port.now),central::CoordinatorReceive::Latched);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::ControlDeadline);
}
TEST_F(CoordinatorTest, RestartRequiresNewerEpochAndParticipantPreflightWithoutClearingFaultOnFailure) {
    coordinator.request_protection(kStart); EXPECT_FALSE(coordinator.start_session({3,kStart}));
    EXPECT_FALSE(coordinator.start_session({4,kStart})); EXPECT_NE(coordinator.decision().fault,central::CoordinatorFault::None);
    port.epoch=4; port.ready=false; EXPECT_FALSE(coordinator.start_session({4,kStart}));
    port.ready=true; EXPECT_TRUE(coordinator.start_session({4,kStart})); EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::None);
    EXPECT_EQ(coordinator.receive_lifecycle({{3,0,kStart,kStart+60*kMs},can::BmsPowerAction::Enable},kStart),central::CoordinatorReceive::Rejected);
}
TEST_F(CoordinatorTest, StopOwnsIssuerContinuationAndBlocksNormalIngressBeforeHandoff) {
    normal(); port.now=ns(50); ASSERT_EQ(coordinator.receive_stop(stop(50),port.now),central::CoordinatorReceive::Accepted);
    EXPECT_EQ(coordinator.receive_vehicle(vehicle(50,1),port.now),central::CoordinatorReceive::Stopping);
    EXPECT_EQ(coordinator.receive_lifecycle(root(50),port.now),central::CoordinatorReceive::Stopping);
    tick(50); ASSERT_FALSE(port.lifecycles.empty()); EXPECT_EQ(port.lifecycles.back().identity.sequence,3U);
    EXPECT_EQ(port.lifecycles.back().identity.source_time_ns,ns(50)); EXPECT_EQ(port.handoffs,0U);
    for(std::uint32_t ms=60;ms<=110;ms+=10) {
        port.now=ns(ms); ASSERT_EQ(coordinator.receive_stop(stop(ms,ms/10-5),port.now),central::CoordinatorReceive::Accepted); tick(ms);
        EXPECT_EQ(std::get<can::BmsPowerRequest>(port.sent_power->power_request.content).action,can::BmsPowerAction::Enable);
    }
    EXPECT_EQ(coordinator.decision().stop.state,central::NormalStopState::PowerDown); EXPECT_EQ(port.handoffs,1U);
}
TEST_F(CoordinatorTest, StopBesideNewNormalRootsWaitsForStrictlyNewSourceAndSuppressesPropulsion) {
    normal(); request(50); ASSERT_EQ(coordinator.receive_vehicle(vehicle(50,2),port.now),central::CoordinatorReceive::Accepted);
    ASSERT_EQ(coordinator.receive_stop(stop(50),port.now),central::CoordinatorReceive::Accepted); const auto before=port.commands.size(); tick(50);
    EXPECT_EQ(port.commands.size(),before); tick(60); EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::None);
    ASSERT_GT(port.commands.size(),before); EXPECT_LE(port.commands.back().parent.acceleration_mps2,0);
}
TEST_F(CoordinatorTest, HandoffFailureNeverAcknowledgesShutdownAndProtectsAllParticipants) {
    normal(); port.stop_ok=false; port.now=ns(50); ASSERT_EQ(coordinator.receive_stop(stop(50),port.now),central::CoordinatorReceive::Accepted);
    for(std::uint32_t ms=50;ms<=110;ms+=10) {
        port.now=ns(ms); if(ms>50) { ASSERT_EQ(coordinator.receive_stop(stop(ms,ms/10-5),port.now),central::CoordinatorReceive::Accepted); } tick(ms);
    }
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::Handoff); EXPECT_EQ(coordinator.decision().stop.state,central::NormalStopState::HandoffPending);
    EXPECT_EQ(port.protections,1U); EXPECT_EQ(std::get<can::BmsPowerRequest>(port.sent_power->power_request.content).action,can::BmsPowerAction::Enable);
}
TEST_F(CoordinatorTest, DiagnosticsLinksActualHandoffRejectionAfterProtectionWithoutDuplicatingDtc) {
    diagnostics::EventQueue queue(10,20); diagnostics::ControlDiagnostics hook(queue,{10,20,diagnostics::Domain::Simulation,7,1});
    central::SpeedRequest speed; ASSERT_TRUE(hook.start_session(3,kStart)); normal();
    port.stop_ok=false; port.now=ns(50); ASSERT_EQ(coordinator.receive_stop(stop(50),port.now),central::CoordinatorReceive::Accepted);
    for(std::uint32_t ms=50;ms<=110;ms+=10) {
        port.now=ns(ms); if(ms>50) { ASSERT_EQ(coordinator.receive_stop(stop(ms,ms/10-5),port.now),central::CoordinatorReceive::Accepted); }
        tick(ms);
    }
    ASSERT_EQ(port.protections,1U); hook.observe(speed,coordinator,ns(200)); hook.observe(speed,coordinator,ns(210));
    diagnostics::Ledger ledger; diagnostics::Event e; std::optional<diagnostics::Event> selection;
    while(queue.pop(e)) { ASSERT_EQ(ledger.record(e),diagnostics::Result::Accepted); if(e.kind==diagnostics::Kind::ProtectionAck) selection=e; }
    ASSERT_EQ(ledger.records().size(),1U); const auto& r=ledger.records().front();
    EXPECT_EQ(r.key.code,diagnostics::Code::Handoff); EXPECT_EQ(r.key.component,3U); EXPECT_EQ(r.first_detected.ns,ns(110)); EXPECT_EQ(r.count,1U);
    ASSERT_TRUE(selection); EXPECT_TRUE(selection->related==r.first_event); EXPECT_EQ(selection->times[4].ns,ns(110)); EXPECT_FALSE(selection->times[3].present);
    EXPECT_TRUE(selection->stop_lease.present); EXPECT_EQ(coordinator.decision().stop.state,central::NormalStopState::HandoffPending);
}
TEST_F(CoordinatorTest, DiagnosticsQueueOverflowCannotDelayExistingProtectionSelection) {
    diagnostics::EventQueue queue(10,20); diagnostics::ControlDiagnostics hook(queue,{10,20,diagnostics::Domain::Simulation,7,1});
    central::SpeedRequest speed; ASSERT_TRUE(hook.start_session(3,kStart));
    for(std::size_t i=1;i<diagnostics::EventQueue::kCapacity;++i) {
        diagnostics::Event e; e.id={10,20,i+100}; ASSERT_TRUE(queue.publish(e));
    }
    normal(); port.stop_ok=false; port.now=ns(50); ASSERT_EQ(coordinator.receive_stop(stop(50),port.now),central::CoordinatorReceive::Accepted);
    for(std::uint32_t ms=50;ms<=110;ms+=10) {
        port.now=ns(ms); if(ms>50) { ASSERT_EQ(coordinator.receive_stop(stop(ms,ms/10-5),port.now),central::CoordinatorReceive::Accepted); }
        tick(ms);
    }
    ASSERT_EQ(port.protections,1U); ASSERT_TRUE(coordinator.decision().protection_selected);
    hook.observe(speed,coordinator,ns(200)); EXPECT_FALSE(hook.healthy()); EXPECT_GT(queue.health().dropped,0U);
    EXPECT_EQ(coordinator.fault_observation()->detected_ns,ns(110));
}
TEST_F(CoordinatorTest, DiagnosticsNeverClaimsSelectionWhenProtectionPortRejects) {
    diagnostics::EventQueue queue(10,20); diagnostics::ControlDiagnostics hook(queue,{10,20,diagnostics::Domain::Simulation,7,1});
    central::SpeedRequest speed; ASSERT_TRUE(hook.start_session(3,kStart)); normal();
    port.protect_ok=false; port.now=ns(50); coordinator.request_protection(port.now); hook.observe(speed,coordinator,ns(60));
    EXPECT_FALSE(coordinator.decision().protection_selected); diagnostics::Event e;
    while(queue.pop(e)) EXPECT_NE(e.kind,diagnostics::Kind::ProtectionSelected);
}
TEST_F(CoordinatorTest, LostStopIntentCannotBeRenewedAfterItsPreviousAuthorityExpired) {
    normal(); port.now=ns(50); ASSERT_EQ(coordinator.receive_stop(stop(50),port.now),central::CoordinatorReceive::Accepted);
    for(std::uint32_t ms=50;ms<=100;ms+=10) tick(ms);
    port.now=ns(110); EXPECT_EQ(coordinator.receive_stop(stop(110,1),port.now),central::CoordinatorReceive::Latched);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::Stop); EXPECT_EQ(port.protections,1U);
}
TEST_F(CoordinatorTest, CallbackJitterCanSkipAnEarlyManagementTickWithoutRestampingOrStarvingAllocation) {
    request(10); port.health_delay_ns=2*kMs; tick(10,false); ASSERT_TRUE(port.sent_power);
    const auto source=port.sent_power->power_request.source_time_ns; EXPECT_EQ(source,ns(12));
    request(20); port.health_delay_ns=kMs; tick(20); EXPECT_EQ(port.sent_power->power_request.source_time_ns,source);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::None);
    request(30); tick(30); EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::None);
    EXPECT_TRUE(coordinator.decision().normal_armed); EXPECT_EQ(port.arms,1U);
}
TEST_F(CoordinatorTest, ExpiredAllocationSupportIsPropagatedImmediatelyWhenANewRootArrives) {
    normal(); request(50); tick(50); tick(60); port.now=ns(61);
    EXPECT_EQ(coordinator.receive_vehicle(vehicle(61,2),port.now),central::CoordinatorReceive::Latched);
    EXPECT_EQ(coordinator.decision().fault,central::CoordinatorFault::Allocation); EXPECT_EQ(port.protections,1U);
    ASSERT_TRUE(coordinator.fault_observation());
    EXPECT_EQ(coordinator.fault_observation()->allocation_fault,central::AllocationFault::RequestLost);
    diagnostics::EventQueue queue(10,20);diagnostics::ControlDiagnostics hook(queue,{10,20,diagnostics::Domain::Simulation,7,1});
    ASSERT_TRUE(hook.start_session(3,kStart));hook.observe(coordinator,ns(80));hook.observe(coordinator,ns(90));
    diagnostics::Ledger ledger;diagnostics::Event event;
    while(queue.pop(event))ASSERT_EQ(ledger.record(event),diagnostics::Result::Accepted);
    ASSERT_EQ(ledger.records().size(),1U);const auto& record=ledger.records().front();
    EXPECT_EQ(record.key.code,diagnostics::Code::CentralControl);EXPECT_EQ(record.count,1U);
    EXPECT_EQ(record.first_detected.ns,ns(61));
    const auto found=std::find_if(ledger.events().begin(),ledger.events().end(),[](const auto& e){return e.kind==diagnostics::Kind::Fault;});
    ASSERT_NE(found,ledger.events().end());EXPECT_EQ(found->native_reason,0x10004U);EXPECT_FALSE(found->unmapped);EXPECT_FALSE(found->cause_unknown);
    EXPECT_TRUE(found->command.present);EXPECT_EQ(found->command.source.ns,ns(30));
}
TEST_F(CoordinatorTest, TransportFirstStopAckTimeoutKeepsOriginalCauseAndTimestamp) {
    normal();port.now=ns(51);
    port.transport=central::TransportFaultObservation{central::AsyncTransportFault::ResultTimeout,{3,kStart},ns(50),6,123,ns(30),ns(50),true};
    coordinator.request_protection(port.now);
    diagnostics::EventQueue queue(10,20);diagnostics::ControlDiagnostics hook(queue,{10,20,diagnostics::Domain::Simulation,7,1});
    ASSERT_TRUE(hook.start_session(3,kStart));hook.observe(coordinator,ns(80));
    diagnostics::Event event;unsigned faults=0;
    while(queue.pop(event))if(event.kind==diagnostics::Kind::Fault){
        ++faults;EXPECT_EQ(event.key.code,diagnostics::Code::Handoff);EXPECT_EQ(event.native_reason,0x20007U);
        EXPECT_EQ(event.times[static_cast<unsigned>(diagnostics::Time::Detected)].ns,ns(50));
        EXPECT_EQ(event.times[static_cast<unsigned>(diagnostics::Time::Violation)].ns,ns(50));
        EXPECT_TRUE(event.command.present);EXPECT_EQ(event.command.sequence,123U);
        EXPECT_EQ(event.command.source.ns,ns(30));EXPECT_EQ(event.command.expiry.ns,ns(50));EXPECT_FALSE(event.unmapped);EXPECT_FALSE(event.cause_unknown);
    }
    EXPECT_EQ(faults,1U);
}
TEST(CoordinatorDiagnosticsRecovery, NativeStopFailuresRequireNewEpochCompleteAndIdenticalConfiguration) {
    using F=central::NormalStopFault;
    for(const auto fault:{F::RequestLost,F::BrakingTimeout,F::HandoffExpired,F::StopEvidenceLost,F::ShutdownTimeout,F::ControlDeadline,F::ClockError}) {
        SCOPED_TRACE(static_cast<int>(fault));
        const central::NormalStopConfig cfg{1,60*kMs,200*kMs,100*kMs,10*kMs};
        central::NormalStop failed(cfg);ASSERT_TRUE(failed.start_session(3,kStart));
        const auto old_request=[](unsigned t){return central::NormalStopRequest{{3,t/10,ns(t),ns(t+60)},0};};
        ASSERT_TRUE(failed.begin(old_request(10),{1,1},ns(10)));
        central::VehicleManagementDecision management;management.state=central::VehicleManagementState::Normal;management.normal_allowed=true;
        for(unsigned t=10;t<=220 && failed.decision().fault==F::None;t+=10) {
            if(t>10 && fault!=F::RequestLost)failed.receive_request(old_request(t),ns(t));
            auto in=feedback(t,true);
            if(fault==F::BrakingTimeout || (fault==F::StopEvidenceLost && t>=80))in.rear.drive_actual->wheel_speed->value_rad_s=10;
            const auto plan=failed.tick(in,management,ns(t));
            if(t==10 && fault==F::ClockError){failed.tick(in,management,ns(9));break;}
            if(t==10 && fault==F::ControlDeadline){failed.tick(feedback(41,true),management,ns(41));break;}
            if(plan && plan->state==central::NormalStopState::HandoffPending && fault==F::ShutdownTimeout) {
                ASSERT_TRUE(failed.acknowledge_handoff(plan->lease,ns(t)));management.normal_allowed=false;management.state=central::VehicleManagementState::Stopping;
            }
        }
        ASSERT_EQ(failed.decision().fault,fault);
        for(unsigned variant=0;variant<4;++variant) {
            SCOPED_TRACE(variant);
            diagnostics::EventQueue q(10,20);diagnostics::ControlDiagnostics hook(q,{10,20,diagnostics::Domain::Simulation,7,1});
            diagnostics::Ledger ledger;diagnostics::Event e;std::optional<diagnostics::Key> key;
            auto drain=[&] {while(q.pop(e)){EXPECT_EQ(ledger.record(e),diagnostics::Result::Accepted);if(e.kind==diagnostics::Kind::Fault)key=e.key;}};
            ASSERT_TRUE(hook.start_session(3,kStart));hook.observe(failed,ns(230));drain();ASSERT_TRUE(key);
            Port port;port.epoch=4;port.now=ns(1000);auto next_cfg=cfg;if(variant==1)next_cfg.braking_timeout_ns+=kMs;
            central::VehicleCoordinator core(port,{}, {},next_cfg);ASSERT_TRUE(core.start_session({4,ns(1000)}));
            if(variant!=2) { ASSERT_TRUE(hook.start_session(4,ns(1000))); }
            hook.observe(core,ns(1000));drain();EXPECT_NE(ledger.find(*key)->condition,diagnostics::Condition::Passed);
            central::NormalDriveReadinessInputs current;
            for(unsigned t=1010;t<=1140;t+=10) {
                port.now=ns(t);auto in=feedback(t,t<1120 && t>=1020);in.epoch=4;in.session_enable_ns=ns(1000);
                in.front.health->epoch=in.rear.health->epoch=in.front.steering_actual->epoch=in.front.brake_actual->epoch=in.rear.drive_actual->epoch=4;
                in.rear.power_status->message.epoch=in.rear.power_limits->message.epoch=4;
                if(port.sent_power){in.rear.power_status->message.causal_sequence=port.sent_power->power_request.sequence;
                    std::get<can::BmsPowerStatus>(in.rear.power_status->message.content).accepted_request_source_time_ns=port.sent_power->power_request.source_time_ns;}
                if(t<1050) {
                    ASSERT_EQ(core.receive_lifecycle({{4,t/10-101,ns(t),ns(t+60)},can::BmsPowerAction::Enable},port.now),central::CoordinatorReceive::Accepted);
                } else ASSERT_EQ(core.receive_stop({{4,t/10-105,ns(t),ns(t+60)},0},port.now),central::CoordinatorReceive::Accepted);
                ASSERT_TRUE(core.tick(in,port.now));current=in;
                if(t==1020 || t==1030) { ASSERT_EQ(core.receive_vehicle({4,t/10-102,ns(t),ns(t+60),.2,0,0,false},port.now),central::CoordinatorReceive::Accepted); }
                if(t<1120 || variant!=3) {hook.observe(core,port.now);drain();}
                if(t<1120) { EXPECT_NE(ledger.find(*key)->condition,diagnostics::Condition::Passed); }
            }
            ASSERT_EQ(core.decision().stop.state,central::NormalStopState::Complete);
            if(variant==3){hook.observe(core,ns(1200));drain();}
            EXPECT_EQ(ledger.find(*key)->condition==diagnostics::Condition::Passed,variant==0 && fault!=F::ClockError);
            EXPECT_FALSE(ledger.find(*key)->cleared);EXPECT_EQ(ledger.find(*key)->count,1U);EXPECT_TRUE(ledger.complete());
            const auto evidence=hook.stop_clear_evidence(core,current,ns(1140));
            EXPECT_EQ(bool(evidence),variant==0 && fault!=F::ClockError);
            auto missing=current;missing.front.brake_actual.reset();EXPECT_FALSE(hook.stop_clear_evidence(core,missing,ns(1140)));
            EXPECT_FALSE(hook.stop_clear_evidence(core,current,ns(1200)));
            if(evidence) {
                diagnostics::Clear clear{{10,99,1},{10,4},*evidence,false,{{*key,ledger.find(*key)->revision}}};
                EXPECT_EQ(ledger.clear(clear),diagnostics::Result::Accepted);EXPECT_TRUE(ledger.find(*key)->cleared);
                EXPECT_EQ(core.decision().stop.state,central::NormalStopState::Complete);EXPECT_FALSE(core.decision().normal_armed);
            }
        }
    }
}
TEST_F(CoordinatorTest, SpeedControlRecoveryRequiresAcceptedNativeRequestAfterNewSession) {
    diagnostics::EventQueue q(10,20);diagnostics::ControlDiagnostics hook(q,{10,20,diagnostics::Domain::Simulation,7,1});
    central::SpeedRequest failed;ASSERT_TRUE(failed.start_session(2,kStart));
    auto old=*feedback(10,true).rear.drive_actual;old.epoch=2;
    EXPECT_FALSE(failed.step(ns(10),12,old,true));ASSERT_EQ(failed.fault(),central::SpeedRequestFault::Controller);
    ASSERT_TRUE(hook.start_session(2,kStart));hook.observe(failed,ns(10));
    diagnostics::Ledger ledger;diagnostics::Event e;std::optional<diagnostics::Key> key;
    auto drain=[&] {while(q.pop(e)){ASSERT_EQ(ledger.record(e),diagnostics::Result::Accepted);if(e.kind==diagnostics::Kind::Fault)key=e.key;}};
    drain();ASSERT_TRUE(key);ASSERT_EQ(key->code,diagnostics::Code::CentralControl);
    ASSERT_TRUE(hook.start_session(3,kStart));request(10);tick(10,false);request(20);tick(20);
    central::SpeedRequest current;ASSERT_TRUE(current.start_session(3,kStart));const auto in=inputs(20);
    const auto accepted=current.step(ns(20),0,in.rear.drive_actual,true);ASSERT_TRUE(accepted);
    hook.observe_speed_recovery(current,coordinator,in,ns(20));drain();EXPECT_NE(ledger.find(*key)->condition,diagnostics::Condition::Passed);
    ASSERT_EQ(coordinator.receive_vehicle(*accepted,ns(20)),central::CoordinatorReceive::Accepted);
    hook.observe_speed_recovery(current,coordinator,in,ns(20));drain();EXPECT_EQ(ledger.find(*key)->condition,diagnostics::Condition::Passed);
    EXPECT_FALSE(ledger.find(*key)->cleared);EXPECT_EQ(ledger.find(*key)->count,1U);EXPECT_TRUE(ledger.complete());
}
}  // namespace
