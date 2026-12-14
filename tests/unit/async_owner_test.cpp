#include "async_coordinator_port.hpp"
#include "async_zone_owner.hpp"
#include "command_renewal.hpp"

#include <gtest/gtest.h>
#include <memory>
#include <vector>

namespace {
using namespace stratadrive;
constexpr std::uint64_t kMs=1000000,kStart=1000000000;
TEST(CarlaControllerInput, OnlyAnOriginalPairCanSupplyAWaitingRelease) {
    using central::CarlaControllerInput;
    using central::carla_controller_input;
    constexpr auto release=kStart+40*kMs;
    constexpr auto wheel=release-170000;
    EXPECT_EQ(carla_controller_input(release,release,wheel,wheel,false,false),CarlaControllerInput::Wait);
    EXPECT_EQ(carla_controller_input(release,release+3800000,wheel,wheel,true,true),CarlaControllerInput::Ready);
    EXPECT_EQ(carla_controller_input(release,release+3800000,wheel,wheel-10*kMs,true,true),CarlaControllerInput::Wait);
    EXPECT_EQ(carla_controller_input(release,release+4*kMs,wheel,wheel,true,true),CarlaControllerInput::Ready);
    EXPECT_EQ(carla_controller_input(release,release+4*kMs+1,wheel,wheel,true,true),CarlaControllerInput::Hold);
    EXPECT_EQ(carla_controller_input(release,release+4*kMs,release+1,release+1,true,true),CarlaControllerInput::Hold);
    EXPECT_EQ(carla_controller_input(release,release+4*kMs,release-26*kMs,release-26*kMs,false,true),CarlaControllerInput::Hold);
    EXPECT_EQ(carla_controller_input(release,release+4*kMs,release-26*kMs-1,wheel,true,true),CarlaControllerInput::Invalid);
}

TEST(CarlaControllerInput, LatePairUsesOnlyTheBoundedCurrentSlot) {
    using central::CarlaControllerInput;
    using central::carla_controller_input;
    constexpr auto release=100*kMs;
    constexpr auto late=release+1*kMs;
    constexpr auto deadline=release+central::carla_late_input_wait_ns;
    EXPECT_EQ(carla_controller_input(release,deadline,late,late,true,true,true),CarlaControllerInput::Ready);
    EXPECT_EQ(carla_controller_input(release,deadline+1,late,late,true,true,true),CarlaControllerInput::Hold);
    EXPECT_EQ(carla_controller_input(release,deadline,late,late,false,true,true),CarlaControllerInput::Hold);
    EXPECT_EQ(carla_controller_input(release,deadline,late,late-1,true,true,true),CarlaControllerInput::Hold);
    EXPECT_EQ(carla_controller_input(release,deadline,deadline+1,deadline+1,true,true,true),CarlaControllerInput::Invalid);
}
class Clock : public transport::Clock {
public:
    std::uint64_t now{kStart};
    std::uint64_t now_ns() noexcept override { return now; }
};
struct AsyncOwnerTest : ::testing::Test {
    Clock clock; transport::RunGate gate;
    std::unique_ptr<transport::ZoneLink> front{std::make_unique<transport::ZoneLink>()},rear{std::make_unique<transport::ZoneLink>()};
    central::AsyncCoordinatorPort port{clock,gate,*front,*rear};
    void initialize() { ASSERT_TRUE(port.initialize({3,clock.now})); gate.release(3); }
    void ack(transport::ZoneLink& link,const transport::ZoneRequest& r,bool accepted=true,std::size_t frames=0) {
        ASSERT_TRUE(link.results.push({r.epoch,r.token,clock.now,transport::operation(r.work),accepted,frames}));
    }
};
TEST_F(AsyncOwnerTest, EvCapabilityDependencyKeepsItsOriginalSeventyMillisecondBudget) {
    initialize();clock.now=kStart+50*kMs;
    can::DriveMessage m;m.kind=can::DriveFrameKind::Actual;m.epoch=3;m.sequence=0;
    m.source_time_ns=clock.now;m.local_state=can::ActuatorLocalState::Normal;m.origin=can::ActuatorOrigin::NormalPath;
    m.torque_nm=0;m.wheel_speed=can::DriveWheelSpeed{5,clock.now};
    m.regen_capability=can::DriveRegenCapability{200,clock.now,clock.now-40*kMs};m.regen_limit_reason=can::DriveRegenLimitReason::Nominal;
    can::DriveTxState tx{can::DriveFrameKind::Actual};const auto frame=can::encode_drive_frame(m,tx);ASSERT_TRUE(frame);
    ASSERT_TRUE(rear->feedback.push(*frame));port.service();const auto f=port.feedback();
    ASSERT_TRUE(f.rear.drive_actual);ASSERT_TRUE(f.rear.drive_actual->torque_nm);ASSERT_TRUE(f.rear.drive_actual->wheel_speed);
    ASSERT_TRUE(f.rear.drive_actual->regen_capability);
    EXPECT_EQ(f.rear.drive_actual->regen_capability->input_time_ns,kStart+10*kMs);
    // The capability source/torque age remains30ms; no stale-data revival.
    clock.now+=30*kMs+1;EXPECT_FALSE(port.feedback().rear.drive_actual);
}
TEST_F(AsyncOwnerTest, SessionAndGlobalGatePrecedeAllNormalIngress) {
    const central::LifecycleRequest root{{3,0,kStart,kStart+60*kMs},can::BmsPowerAction::Enable};
    EXPECT_FALSE(port.authorize_lifecycle(root)); ASSERT_TRUE(port.initialize({3,kStart}));
    EXPECT_FALSE(port.authorize_lifecycle(root)); EXPECT_EQ(port.arm_status(3),central::OperationStatus::Rejected);
    gate.release(3); EXPECT_TRUE(port.authorize_lifecycle(root)); EXPECT_TRUE(rear->work.pop());
    gate.close(); EXPECT_FALSE(port.authorize_lifecycle(root)); EXPECT_FALSE(front->work.pop());
}
TEST_F(AsyncOwnerTest, FeedbackServicesThisIterationBeforeTakingTheManagementSnapshot) {
    initialize();
    can::SteeringTxState tx{can::SteeringFrameKind::Actual};
    can::SteeringMessage actual;actual.kind=can::SteeringFrameKind::Actual;actual.epoch=3;
    actual.source_time_ns=kStart;actual.local_state=can::ActuatorLocalState::Normal;
    actual.origin=can::ActuatorOrigin::NormalPath;actual.angle_rad=0;
    const auto old=can::encode_steering_frame(actual,tx);ASSERT_TRUE(old);
    ASSERT_TRUE(front->feedback.push(*old));port.service();
    clock.now=kStart+16*kMs;
    actual.sequence=1;actual.source_time_ns=kStart+10*kMs;actual.angle_rad=.1;
    const auto fresh=can::encode_steering_frame(actual,tx);ASSERT_TRUE(fresh);
    ASSERT_TRUE(front->feedback.push(*fresh));
    // Same order as the native owner: receive -> feedback -> coordinator tick.
    // Previously healthy() consumed this frame only AFTER the snapshot, so a
    // management release could issue another grant limited by the old Actual.
    const auto snapshot=port.feedback();ASSERT_TRUE(snapshot.front.steering_actual);
    EXPECT_EQ(snapshot.front.steering_actual->source_time_ns,kStart+10*kMs);
    EXPECT_EQ(snapshot.front.steering_actual->sequence,1U);
    EXPECT_TRUE(port.healthy(3));
    // Reading again cannot turn the packet into a newly timed measurement.
    ++clock.now;const auto again=port.feedback();ASSERT_TRUE(again.front.steering_actual);
    EXPECT_EQ(again.front.steering_actual->source_time_ns,actual.source_time_ns);
    clock.now=actual.source_time_ns+30*kMs+1;
    EXPECT_FALSE(port.feedback().front.steering_actual);
}
TEST_F(AsyncOwnerTest, FeedbackServiceStillRejectsAResultAtItsOriginalDeadline) {
    initialize();ASSERT_EQ(port.arm_status(3),central::OperationStatus::Pending);
    const auto request=front->work.pop();ASSERT_TRUE(request);
    clock.now=request->deadline_ns;ack(*front,*request);
    const auto snapshot=port.feedback();
    EXPECT_EQ(snapshot.epoch,3U);EXPECT_TRUE(port.transport_fault());
    EXPECT_EQ(port.fault(),central::AsyncTransportFault::ResultLate);
    EXPECT_FALSE(gate.allows(3));EXPECT_TRUE(front->protection.pending(3));
    EXPECT_TRUE(rear->protection.pending(3));EXPECT_FALSE(port.healthy(3));
}
TEST_F(AsyncOwnerTest, ArmNeedsTwoCorrelatedAcksAndDoesNotResendWhilePending) {
    initialize(); EXPECT_EQ(port.arm_status(3),central::OperationStatus::Pending);
    const auto f=front->work.pop(),r=rear->work.pop(); ASSERT_TRUE(f); ASSERT_TRUE(r);
    ack(*front,*f); port.service(); EXPECT_EQ(port.arm_status(3),central::OperationStatus::Pending); EXPECT_FALSE(front->work.pop());
    ack(*rear,*r); port.service(); EXPECT_EQ(port.arm_status(3),central::OperationStatus::Accepted);
}
TEST_F(AsyncOwnerTest, NegativePartialArmClosesGateAndSignalsBothZones) {
    initialize(); port.arm_status(3); const auto f=front->work.pop(),r=rear->work.pop(); ASSERT_TRUE(f); ASSERT_TRUE(r);
    ack(*front,*f); ack(*rear,*r,false); port.service();
    EXPECT_TRUE(port.transport_fault()); EXPECT_FALSE(gate.allows(3)); EXPECT_TRUE(front->protection.pending(3)); EXPECT_TRUE(rear->protection.pending(3));
    EXPECT_FALSE(port.protect()); front->protection.selected.store(3); rear->protection.selected.store(3); EXPECT_TRUE(port.protect());
}
TEST_F(AsyncOwnerTest, MissingOrLateTxResultCannotRenewTheOriginalDeadline) {
    initialize(); port.arm_status(3); const auto f=front->work.pop(); ASSERT_TRUE(f);
    clock.now=f->deadline_ns; ack(*front,*f); port.service(); EXPECT_TRUE(port.transport_fault()); EXPECT_FALSE(gate.allows(3));
}
TEST_F(AsyncOwnerTest, StopAckTimeoutPreservesOriginalTransportDetectorAcrossLateAckAndClockFailure) {
    initialize();central::NormalStopPlan plan{};plan.lease={3,4,kStart,kStart+60*kMs};
    ASSERT_EQ(port.stop_status(plan),central::OperationStatus::Pending);
    const auto f=front->work.pop(),r=rear->work.pop();ASSERT_TRUE(f);ASSERT_TRUE(r);
    ack(*rear,*r);port.service();clock.now=f->deadline_ns-1;port.service();
    EXPECT_FALSE(port.transport_observation());EXPECT_TRUE(gate.allows(3));
    clock.now=f->deadline_ns;port.service();const auto fault=port.transport_observation();ASSERT_TRUE(fault);
    EXPECT_EQ(fault->fault,central::AsyncTransportFault::ResultTimeout);EXPECT_TRUE(fault->stop_handoff);
    EXPECT_EQ(fault->detected_ns,f->deadline_ns);EXPECT_EQ(fault->token,f->token);
    EXPECT_EQ(fault->sent_ns,f->sent_ns);EXPECT_EQ(fault->deadline_ns,f->deadline_ns);
    EXPECT_FALSE(gate.allows(3));ack(*front,*f);port.service();clock.now=kStart-1;port.service();
    ASSERT_TRUE(port.transport_observation());EXPECT_EQ(port.transport_observation()->fault,fault->fault);
    EXPECT_EQ(port.transport_observation()->detected_ns,fault->detected_ns);
}
TEST_F(AsyncOwnerTest, ActiveStopRequiresTheSettledPhysicalCommandBeforeFirstLeaseOnly) {
    central::AsyncCoordinatorPort host{clock,gate,*front,*rear,central::CommandRenewal::Host10ms};
    ASSERT_TRUE(host.initialize({3,kStart}));gate.release(3);
    host.active_physical_intervals(true);
    central::AllocatedCommands commands{};
    commands.parent={3,0,kStart,kStart+50*kMs};
    commands.expires_at_ns=kStart+30*kMs;
    commands.steering.source_time_ns=kStart;
    commands.steering.sequence=commands.brake.sequence=7029;
    commands.drive.sequence=7030;
    EXPECT_FALSE(host.deliver_commands(commands));
    commands.steering.sequence=commands.brake.sequence=7030;
    ASSERT_TRUE(host.deliver_commands(commands));
    const auto front_command=front->work.pop();ASSERT_TRUE(front_command);
    ack(*front,*front_command,true,2);host.service();
    const auto rear_command=rear->work.pop();ASSERT_TRUE(rear_command);
    central::NormalStopPlan plan{};plan.lease={3,4,kStart,kStart+50*kMs};
    host.physical_selection(kStart);
    EXPECT_EQ(host.stop_status(plan),central::OperationStatus::Pending);
    EXPECT_FALSE(front->work.pop());
    ack(*rear,*rear_command,true,1);host.service();
    host.physical_selection(kStart-1);
    EXPECT_EQ(host.stop_status(plan),central::OperationStatus::Pending);
    EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
    clock.now+=10*kMs;
    host.physical_selection(kStart);
    EXPECT_EQ(host.stop_status(plan),central::OperationStatus::Pending);
    const auto f=front->work.pop(),r=rear->work.pop();ASSERT_TRUE(f);ASSERT_TRUE(r);
    ack(*front,*f);ack(*rear,*r);host.service();host.physical_selection(0);
    EXPECT_EQ(host.stop_status(plan),central::OperationStatus::Accepted);
    EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
}
TEST_F(AsyncOwnerTest, WrongZoneOrOperationResultLatchesProtection) {
    initialize(); port.arm_status(3); const auto f=front->work.pop(); ASSERT_TRUE(f);
    ack(*rear,*f); port.service(); EXPECT_TRUE(port.transport_fault());
}
TEST_F(AsyncOwnerTest, FrontTxMustSucceedBeforeRearCommandIsEvenQueued) {
    initialize(); central::AllocatedCommands commands; commands.parent={3,0,kStart,kStart+60*kMs}; commands.expires_at_ns=kStart+30*kMs;
    ASSERT_TRUE(port.deliver_commands(commands)); EXPECT_FALSE(rear->work.pop()); const auto f=front->work.pop(); ASSERT_TRUE(f);
    ack(*front,*f,false,1); port.service(); EXPECT_FALSE(rear->work.pop()); EXPECT_TRUE(port.transport_fault());
}
TEST_F(AsyncOwnerTest, CommandResultsHaveExactFrameCountsAndRearFollowsFront) {
    initialize(); central::AllocatedCommands commands; commands.parent={3,0,kStart,kStart+60*kMs}; commands.expires_at_ns=kStart+30*kMs;
    ASSERT_TRUE(port.deliver_commands(commands)); const auto f=front->work.pop(); ASSERT_TRUE(f); ack(*front,*f,true,2); port.service();
    const auto r=rear->work.pop(); ASSERT_TRUE(r); EXPECT_EQ(std::get<central::ScopedCommands>(r->work).index(),1U);
    ack(*rear,*r,true,1); port.service(); EXPECT_EQ(port.completed_batches(),1U); EXPECT_FALSE(port.transport_fault());
}
TEST_F(AsyncOwnerTest, PendingAllocationDoesNotRenewResultOrConsumeAnotherBatch) {
    initialize(); central::AllocatedCommands commands; commands.parent={3,0,kStart,kStart+60*kMs}; commands.expires_at_ns=kStart+30*kMs;
    ASSERT_TRUE(port.deliver_commands(commands));const auto f=front->work.pop();ASSERT_TRUE(f);
    const central::VehicleManagementOutput output{};
    clock.now=f->deadline_ns-1;EXPECT_FALSE(port.allocation_ready(output,clock.now));
    EXPECT_FALSE(port.deliver_commands(commands));EXPECT_FALSE(front->work.pop());EXPECT_TRUE(gate.allows(3));
    clock.now=f->deadline_ns;port.service();
    EXPECT_EQ(port.fault(),central::AsyncTransportFault::ResultTimeout);EXPECT_FALSE(gate.allows(3));
    ack(*front,*f,true,2);port.service();EXPECT_FALSE(rear->work.pop());EXPECT_FALSE(gate.allows(3));
    ++clock.now;EXPECT_FALSE(port.initialize({3,clock.now}));ASSERT_TRUE(port.initialize({4,clock.now}));
    ack(*front,*f,true,2);port.service();EXPECT_FALSE(port.transport_fault());EXPECT_FALSE(gate.allows(4));
    EXPECT_FALSE(rear->work.pop());EXPECT_TRUE(port.commands_settled());
}
TEST_F(AsyncOwnerTest, NewVehicleAuthorityCannotOvertakeRearOfAnInFlightBatch) {
    initialize();central::AllocatedCommands commands;
    commands.parent={3,20,kStart,kStart+60*kMs};commands.expires_at_ns=kStart+40*kMs;
    ASSERT_TRUE(port.deliver_commands(commands));const auto f=front->work.pop();ASSERT_TRUE(f);
    clock.now=kStart+6*kMs;
    const central::VehicleRequest next{3,21,clock.now,clock.now+60*kMs};
    ASSERT_TRUE(port.authorize_vehicle(next));EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
    clock.now=kStart+10*kMs;ack(*front,*f,true,2);port.service();
    const auto r=rear->work.pop();ASSERT_TRUE(r);
    ASSERT_TRUE(std::holds_alternative<central::ScopedCommands>(r->work));
    const auto& old=std::get<central::RearCommands>(std::get<central::ScopedCommands>(r->work));
    EXPECT_EQ(old.parent.sequence,20U);EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
    clock.now=kStart+15*kMs;ack(*rear,*r,true,1);port.service();
    const auto nf=front->work.pop(),nr=rear->work.pop();ASSERT_TRUE(nf);ASSERT_TRUE(nr);
    for(const auto& request:{*nf,*nr}) {
        ASSERT_TRUE(std::holds_alternative<central::VehicleRequest>(request.work));
        EXPECT_TRUE(central::same_vehicle_request(std::get<central::VehicleRequest>(request.work),next));
        EXPECT_GT(request.token,r->token);EXPECT_EQ(request.sent_ns,kStart+6*kMs);
        EXPECT_EQ(request.deadline_ns,kStart+26*kMs); // not flush time +20ms
    }
    EXPECT_TRUE(port.commands_settled());EXPECT_EQ(port.completed_batches(),1U);
    EXPECT_FALSE(port.transport_fault());
}
TEST_F(AsyncOwnerTest, DeferredAuthorityExpiresWithoutRenewalOrLateResurrection) {
    initialize();central::AllocatedCommands commands;
    commands.parent={3,20,kStart,kStart+60*kMs};commands.expires_at_ns=kStart+40*kMs;
    ASSERT_TRUE(port.deliver_commands(commands));const auto f=front->work.pop();ASSERT_TRUE(f);
    clock.now=kStart+kMs;ASSERT_TRUE(port.authorize_vehicle({3,21,clock.now,clock.now+60*kMs}));
    clock.now=kStart+10*kMs;ack(*front,*f,true,2);port.service();const auto r=rear->work.pop();ASSERT_TRUE(r);
    clock.now=kStart+21*kMs-1;port.service();EXPECT_FALSE(port.transport_fault());
    clock.now++;port.service();EXPECT_TRUE(port.transport_fault());EXPECT_FALSE(gate.allows(3));
    EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
    ack(*rear,*r,true,1);port.service();EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
    clock.now++;ASSERT_TRUE(port.initialize({4,clock.now}));gate.release(4);port.service();
    EXPECT_TRUE(port.commands_settled());EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
}
TEST_F(AsyncOwnerTest, DeferredAuthorityQueueIsBoundedAndNeverOverwritesAnEarlierRoot) {
    initialize();central::AllocatedCommands commands;
    commands.parent={3,0,kStart,kStart+60*kMs};commands.expires_at_ns=kStart+30*kMs;
    ASSERT_TRUE(port.deliver_commands(commands));const auto f=front->work.pop();ASSERT_TRUE(f);
    for(unsigned i=1;i<=transport::kBudget;++i) {
        ++clock.now;ASSERT_TRUE(port.authorize_vehicle({3,i,clock.now,clock.now+60*kMs}));
    }
    ++clock.now;EXPECT_FALSE(port.authorize_vehicle({3,99,clock.now,clock.now+60*kMs}));
    EXPECT_TRUE(port.transport_fault());EXPECT_FALSE(gate.allows(3));
    ack(*front,*f,true,2);port.service();EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
}
TEST_F(AsyncOwnerTest, NewEpochDiscardsOldResultWithoutReopeningGate) {
    initialize(); port.arm_status(3); const auto old=front->work.pop(); ASSERT_TRUE(old); gate.close(); clock.now+=kMs;
    ASSERT_TRUE(port.initialize({4,clock.now})); ack(*front,*old); port.service();
    EXPECT_FALSE(port.transport_fault()); EXPECT_FALSE(gate.allows(4)); EXPECT_EQ(port.arm_status(3),central::OperationStatus::Rejected);
}
TEST_F(AsyncOwnerTest, AllocationWaitsForReceivedGrantAndUsesItsOriginalIssuedParent) {
    initialize();
    central::VehicleManagementOutput out;
    out.power_request.kind=can::BmsFrameKind::PowerRequest;
    out.drive_permission.kind=can::BmsFrameKind::DrivePermission;
    for(auto* message:{&out.power_request,&out.drive_permission}) {
        message->epoch=3; message->source_time_ns=kStart; message->local_state=can::ActuatorLocalState::Normal; message->origin=can::ActuatorOrigin::NormalPath;
    }
    out.power_request.content=can::BmsPowerRequest{can::BmsPowerAction::Enable,kStart+60*kMs,kStart};
    out.drive_permission.content=can::BmsDriveGrant{can::BmsDrivePermission::AllowNormal,0,kStart,kStart,kStart+60*kMs};
    out.power_parent=out.permission_parent=can::BmsParentContext{3,0,kStart,kStart+60*kMs};
    ASSERT_TRUE(port.deliver_power(out)); EXPECT_FALSE(port.allocation_ready(out,kStart)); EXPECT_FALSE(port.current_permission());
    can::BmsTxState tx{can::BmsFrameKind::DrivePermission}; const auto frame=can::encode_bms_frame(out.drive_permission,tx); ASSERT_TRUE(frame);
    ASSERT_TRUE(rear->feedback.push(*frame)); port.service(); EXPECT_TRUE(port.allocation_ready(out,kStart));
    const auto first=port.received_permission_parent(); ASSERT_TRUE(first); EXPECT_EQ(first->sequence,0U); EXPECT_EQ(first->source_time_ns,kStart);
    clock.now+=10*kMs; auto newer=out; newer.drive_permission.sequence=1; newer.drive_permission.source_time_ns=clock.now; newer.drive_permission.causal_sequence=1;
    newer.permission_parent=can::BmsParentContext{3,1,clock.now,clock.now+60*kMs};
    ASSERT_TRUE(port.deliver_power(newer)); EXPECT_FALSE(port.allocation_ready(newer,clock.now));
    const auto still_first=port.received_permission_parent(); ASSERT_TRUE(still_first); EXPECT_EQ(still_first->sequence,0U);
}
// Saved normal failure: next release=532747851408166, latest grant
// source=532747855410737, expiry=532747871338563 (69,603ns short).
TEST_F(AsyncOwnerTest, ReadinessRequiresCurrentUsableGrantWithoutRestamping) {
    initialize();
    central::VehicleManagementOutput out;
    for(auto* m:{&out.power_request,&out.drive_permission}) {
        m->epoch=3; m->source_time_ns=kStart; m->local_state=can::ActuatorLocalState::Normal;
        m->origin=can::ActuatorOrigin::NormalPath;
    }
    out.power_request.kind=can::BmsFrameKind::PowerRequest;
    out.drive_permission.kind=can::BmsFrameKind::DrivePermission;
    out.power_request.content=can::BmsPowerRequest{can::BmsPowerAction::Enable,kStart+60*kMs,kStart};
    out.drive_permission.content=can::BmsDriveGrant{can::BmsDrivePermission::AllowNormal,0,kStart,kStart,kStart+30*kMs};
    out.power_parent=out.permission_parent=can::BmsParentContext{3,0,kStart,kStart+60*kMs};
    ASSERT_TRUE(port.deliver_power(out));const auto request=rear->work.pop();ASSERT_TRUE(request);
    can::BmsTxState tx{can::BmsFrameKind::DrivePermission};const auto frame=can::encode_bms_frame(out.drive_permission,tx);ASSERT_TRUE(frame);
    clock.now=kStart+kMs;ack(*rear,*request,true,2);ASSERT_TRUE(rear->feedback.push(*frame));port.service();
    clock.now=kStart+6*kMs;
    ASSERT_TRUE(port.current_permission());
    EXPECT_FALSE(port.allocation_ready(out,clock.now)); // Preserve the release phase contract.
    EXPECT_TRUE(port.allocation_ready(out,kStart));
    EXPECT_EQ(port.current_permission()->message.source_time_ns,kStart);
    EXPECT_EQ(std::get<can::BmsDriveGrant>(port.current_permission()->message.content).expires_at_ns,kStart+30*kMs);
    // Do not turn the observed 69,603ns shortfall into a synthetic longer grant.
    const auto short_release=kStart+10*kMs+69603;
    clock.now=short_release;EXPECT_FALSE(port.allocation_ready(out,short_release));
    clock.now=kStart+30*kMs;EXPECT_FALSE(port.allocation_ready(out,kStart)); // Was true on metadata identity alone.
    EXPECT_FALSE(port.allocation_ready(out,short_release));
    ASSERT_TRUE(port.current_permission()); // Expired current view is canonical unavailable.
    EXPECT_FALSE(can::bms_permission_allows_normal(*port.current_permission()));
    EXPECT_EQ(std::get<can::BmsDriveGrant>(out.drive_permission.content).expires_at_ns,kStart+30*kMs);
}
TEST_F(AsyncOwnerTest, LateUnusedGrantKeepsDueFreshnessAndCurrentSlotSupportSeparate) {
    central::AsyncCoordinatorPort delayed{clock,gate,*front,*rear,central::CommandRenewal::Host10ms};
    ASSERT_TRUE(delayed.initialize({3,kStart}));gate.release(3);
    central::VehicleManagementOutput out;
    clock.now=kStart+5*kMs;
    for(auto* m:{&out.power_request,&out.drive_permission}) {
        m->epoch=3;m->source_time_ns=clock.now;m->local_state=can::ActuatorLocalState::Normal;
        m->origin=can::ActuatorOrigin::NormalPath;
    }
    out.power_request.kind=can::BmsFrameKind::PowerRequest;out.drive_permission.kind=can::BmsFrameKind::DrivePermission;
    out.power_request.content=can::BmsPowerRequest{can::BmsPowerAction::Enable,kStart+65*kMs,clock.now};
    out.drive_permission.content=can::BmsDriveGrant{can::BmsDrivePermission::AllowNormal,0,clock.now,clock.now,kStart+30*kMs};
    out.power_parent=out.permission_parent=can::BmsParentContext{3,0,clock.now,kStart+65*kMs};
    ASSERT_TRUE(delayed.deliver_power(out));const auto request=rear->work.pop();ASSERT_TRUE(request);
    can::BmsTxState tx{can::BmsFrameKind::DrivePermission};const auto frame=can::encode_bms_frame(out.drive_permission,tx);ASSERT_TRUE(frame);
    clock.now=kStart+11*kMs;ack(*rear,*request,true,2);ASSERT_TRUE(rear->feedback.push(*frame));delayed.service();
    ASSERT_TRUE(delayed.current_permission());
    EXPECT_TRUE(delayed.allocation_ready(out,kStart+10*kMs,kStart));
    EXPECT_FALSE(delayed.allocation_ready(out,kStart+10*kMs)); // Legacy caller remains conservative.
    EXPECT_FALSE(delayed.allocation_ready(out,kStart+10*kMs,kStart+6*kMs)); // Not fresh for this due job.
    EXPECT_FALSE(delayed.allocation_ready(out,kStart+10*kMs,kStart+11*kMs)); // Invalid release ordering.
    clock.now=kStart+12*kMs;
    EXPECT_FALSE(delayed.allocation_ready(out,clock.now,kStart)); // Exactly18ms is insufficient.
    EXPECT_EQ(delayed.current_permission()->message.source_time_ns,kStart+5*kMs);
    EXPECT_EQ(std::get<can::BmsDriveGrant>(delayed.current_permission()->message.content).expires_at_ns,kStart+30*kMs);
    EXPECT_TRUE(gate.allows(3));EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
}
TEST(AllocationPhase, StartupUsesTheCurrentSlotAfterAPendingJobCrossesItsRelease) {
    using central::controller_start_ready;
    EXPECT_FALSE(controller_start_ready(kStart, kStart+5*kMs-1, kStart, kStart+kMs));
    EXPECT_TRUE(controller_start_ready(kStart, kStart+5*kMs, kStart, kStart+kMs));
    EXPECT_FALSE(controller_start_ready(kStart, kStart+11*kMs, kStart+10*kMs, kStart+kMs));
    EXPECT_FALSE(controller_start_ready(kStart, kStart+15*kMs, kStart+10*kMs, kStart+kMs));
    EXPECT_TRUE(controller_start_ready(kStart, kStart+15*kMs, kStart+10*kMs, kStart+11*kMs));
    EXPECT_FALSE(controller_start_ready(kStart, kStart+15*kMs, kStart+4*kMs, kStart+11*kMs));
    EXPECT_FALSE(controller_start_ready(kStart, kStart+15*kMs, kStart+16*kMs, kStart+11*kMs));
    EXPECT_FALSE(controller_start_ready(kStart, kStart+15*kMs, kStart+10*kMs, kStart+16*kMs));
}
TEST(AllocationPhase, HeldWheelMustAdvanceOriginalAuthorityAndCoverBothHorizons) {
    constexpr auto due = kStart + 12*kMs;
    constexpr auto now = due + 2*kMs;
    constexpr auto lifetime = 30*kMs + 1;
    constexpr auto grant = kStart + 40*kMs;
    constexpr auto previous = kStart + 25*kMs;
    constexpr auto root = kStart + lifetime;
    using central::wheel_covers_allocation;
    // This is the first integer nanosecond beyond the nominal 18 ms horizon.
    EXPECT_TRUE(wheel_covers_allocation(kStart, lifetime, due, now, previous, grant, root));
    EXPECT_FALSE(wheel_covers_allocation(kStart-1, lifetime, due, now, previous, grant, root));
    EXPECT_FALSE(wheel_covers_allocation(kStart, lifetime, due, now, kStart+lifetime, grant, root));
    EXPECT_FALSE(wheel_covers_allocation(kStart, lifetime, due, now, previous, due+18*kMs, root));
    EXPECT_FALSE(wheel_covers_allocation(kStart, lifetime, due, kStart+lifetime-14*kMs, previous, grant, root));
    EXPECT_TRUE(wheel_covers_allocation(kStart, lifetime, due, kStart+lifetime-14*kMs-1, previous, grant, root));
    EXPECT_FALSE(wheel_covers_allocation(kStart, lifetime, due, due-1, previous, grant, root));
    EXPECT_FALSE(wheel_covers_allocation(now+1, lifetime, due, now, previous, grant, root));
    EXPECT_FALSE(wheel_covers_allocation(0, lifetime, due, now, previous, grant, root));
    // The initial candidate lost 3.937 ms on frame 389 by selecting an old wheel.
    EXPECT_FALSE(wheel_covers_allocation(kStart, lifetime, due, now, previous, grant, root+1));
    EXPECT_TRUE(wheel_covers_allocation(kStart, lifetime, due, now, previous, root, grant));
    constexpr auto max = std::numeric_limits<std::uint64_t>::max();
    EXPECT_FALSE(wheel_covers_allocation(max-1, lifetime, max-1, max, previous, max, max));
}
TEST_F(AsyncOwnerTest, M132eWaitsWithoutPublishingAndRequiresTheActualNewGrant) {
    central::AsyncCoordinatorPort host{clock,gate,*front,*rear,central::CommandRenewal::Host10ms};
    ASSERT_TRUE(host.initialize({3,kStart}));gate.release(3);
    host.require_remote_wheel_headroom();
    constexpr auto base=kStart-360*kMs;
    constexpr auto expiry=base+401089560, due=base+375391939, slot=base+385391939;
    clock.now=base+369180476;
    const central::VehicleRequest root{3,27,clock.now,expiry};
    ASSERT_TRUE(host.authorize_vehicle(root));
    const auto af=front->work.pop(),ar=rear->work.pop();ASSERT_TRUE(af);ASSERT_TRUE(ar);
    ack(*front,*af);ack(*rear,*ar);host.service();
    central::AllocatedCommands batch;
    batch.parent=root;batch.expires_at_ns=expiry;
    batch.steering.source_time_ns=clock.now=base+369217502;
    ASSERT_TRUE(host.deliver_commands(batch));
    const auto f=front->work.pop();ASSERT_TRUE(f);ack(*front,*f,true,2);host.service();
    const auto r=rear->work.pop();ASSERT_TRUE(r);ack(*rear,*r,true,1);host.service();
    ASSERT_TRUE(host.commands_settled());

    central::VehicleManagementOutput out;
    out.power_request.kind=can::BmsFrameKind::PowerRequest;
    out.drive_permission.kind=can::BmsFrameKind::DrivePermission;
    can::BmsTxState permission_tx{can::BmsFrameKind::DrivePermission};
    const auto power=[&](std::uint32_t seq,std::uint64_t source,std::uint64_t end) {
        clock.now=source;
        for(auto* m:{&out.power_request,&out.drive_permission}) {
            m->epoch=3;m->sequence=seq;m->causal_sequence=seq;m->source_time_ns=source;
            m->local_state=can::ActuatorLocalState::Normal;m->origin=can::ActuatorOrigin::NormalPath;
        }
        out.power_request.content=can::BmsPowerRequest{can::BmsPowerAction::Enable,end,source};
        out.drive_permission.content=can::BmsDriveGrant{can::BmsDrivePermission::AllowNormal,seq,source,source,end};
        out.power_parent=out.permission_parent=can::BmsParentContext{3,seq,source,end};
        ASSERT_TRUE(host.deliver_power(out));
        const auto work=rear->work.pop();ASSERT_TRUE(work);ack(*rear,*work,true,2);host.service();
    };
    power(0,base+376584608,base+406403175);
    const auto grant=can::encode_bms_frame(out.drive_permission,permission_tx);ASSERT_TRUE(grant);
    ASSERT_TRUE(rear->feedback.push(*grant));host.service();
    clock.now=base+385817995;
    can::DriveTxState drive_tx{can::DriveFrameKind::Actual};
    can::DriveMessage actual;
    actual.kind=can::DriveFrameKind::Actual;actual.epoch=3;actual.source_time_ns=clock.now;
    actual.local_state=can::ActuatorLocalState::Normal;actual.origin=can::ActuatorOrigin::NormalPath;
    actual.torque_nm=0;actual.wheel_speed=can::DriveWheelSpeed{1,base+383341743};
    const auto wheel=can::encode_drive_frame(actual,drive_tx);ASSERT_TRUE(wheel);
    ASSERT_TRUE(rear->feedback.push(*wheel));host.service();
    host.next_controller_release(base+389010058);
    ASSERT_TRUE(host.current_permission());ASSERT_TRUE(host.remote_inputs_ready(due,clock.now));
    EXPECT_TRUE(host.allocation_ready(out,slot,due)); // non-Active behavior
    host.active_physical_intervals(true);
    EXPECT_FALSE(host.allocation_ready(out,slot,due));
    EXPECT_EQ(host.completed_batches(),1U);
    EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
    power(1,base+386404674,base+426579968);
    clock.now=base+392800894;
    ASSERT_TRUE(host.authorize_vehicle({3,28,clock.now,base+432489545}));
    host.next_controller_release(base+399010058);
    EXPECT_FALSE(host.allocation_ready(out,slot,due));
    const auto replacement=can::encode_bms_frame(out.drive_permission,permission_tx);ASSERT_TRUE(replacement);
    ASSERT_TRUE(rear->feedback.push(*replacement));host.service();
    ASSERT_TRUE(host.current_permission()); ASSERT_EQ(host.current_permission()->message.sequence,1U);
    ASSERT_TRUE(host.remote_inputs_ready(due,clock.now));
    EXPECT_TRUE(host.allocation_ready(out,slot,due));
    EXPECT_FALSE(host.allocation_ready(out,slot+10*kMs));
    EXPECT_EQ(host.command_source_ns(),batch.steering.source_time_ns);
    EXPECT_FALSE(host.transport_fault());
}
TEST_F(AsyncOwnerTest, HostWheelRenewalWaitKeepsTheSettledCommandAndItsOriginalExpiry) {
    central::AsyncCoordinatorPort host{clock,gate,*front,*rear,central::CommandRenewal::Host10ms};
    ASSERT_TRUE(host.enable_wheel_renewal_wait());
    ASSERT_TRUE(host.initialize({3,kStart}));gate.release(3);
    EXPECT_FALSE(host.enable_wheel_renewal_wait());
    clock.now=kStart+18*kMs;
    central::AllocatedCommands commands;
    commands.parent={3,0,clock.now,kStart+60*kMs};
    commands.expires_at_ns=kStart+30*kMs+1;
    ASSERT_TRUE(host.deliver_commands(commands));
    const auto f=front->work.pop();ASSERT_TRUE(f);
    ack(*front,*f,true,2);host.service();
    const auto r=rear->work.pop();ASSERT_TRUE(r);
    ack(*rear,*r,true,1);host.service();
    ASSERT_TRUE(host.commands_settled());

    clock.now=kStart+20*kMs;
    central::VehicleManagementOutput out;
    out.power_request.kind=can::BmsFrameKind::PowerRequest;
    out.drive_permission.kind=can::BmsFrameKind::DrivePermission;
    for(auto* m:{&out.power_request,&out.drive_permission}) {
        m->epoch=3;m->source_time_ns=clock.now;
        m->local_state=can::ActuatorLocalState::Normal;m->origin=can::ActuatorOrigin::NormalPath;
    }
    out.power_request.content=can::BmsPowerRequest{can::BmsPowerAction::Enable,kStart+60*kMs,clock.now};
    out.drive_permission.content=can::BmsDriveGrant{can::BmsDrivePermission::AllowNormal,0,clock.now,clock.now,kStart+60*kMs};
    out.power_parent=out.permission_parent=can::BmsParentContext{3,0,clock.now,kStart+60*kMs};
    ASSERT_TRUE(host.deliver_power(out));
    const auto power=rear->work.pop();ASSERT_TRUE(power);
    ack(*rear,*power,true,2);
    can::BmsTxState permission_tx{can::BmsFrameKind::DrivePermission};
    const auto grant=can::encode_bms_frame(out.drive_permission,permission_tx);ASSERT_TRUE(grant);
    ASSERT_TRUE(rear->feedback.push(*grant));
    can::DriveTxState drive_tx{can::DriveFrameKind::Actual};
    can::DriveMessage actual;
    actual.kind=can::DriveFrameKind::Actual;actual.epoch=3;actual.source_time_ns=clock.now;
    actual.local_state=can::ActuatorLocalState::Normal;actual.origin=can::ActuatorOrigin::NormalPath;
    actual.torque_nm=0;actual.wheel_speed=can::DriveWheelSpeed{1,kStart};
    const auto old=can::encode_drive_frame(actual,drive_tx);ASSERT_TRUE(old);
    ASSERT_TRUE(rear->feedback.push(*old));host.service();
    const auto release=clock.now;
    EXPECT_FALSE(host.allocation_ready(out,release));
    EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
    clock.now=commands.expires_at_ns-2*kMs-1;
    EXPECT_FALSE(host.allocation_ready(out,release));
    ++clock.now;
    EXPECT_TRUE(host.allocation_ready(out,release));
    EXPECT_TRUE(gate.allows(3));

    // Make the wait observable again with a second settled batch, keeping
    // the same received grant. A fresh measurement ends it before the cutoff.
    commands.expires_at_ns+=8*kMs;
    ASSERT_TRUE(host.deliver_commands(commands));
    const auto front_renewal=front->work.pop();ASSERT_TRUE(front_renewal);
    ack(*front,*front_renewal,true,2);host.service();
    const auto rear_renewal=rear->work.pop();ASSERT_TRUE(rear_renewal);
    ack(*rear,*rear_renewal,true,1);host.service();
    EXPECT_FALSE(host.allocation_ready(out,release));
    actual.sequence=1;actual.source_time_ns=clock.now;actual.wheel_speed->source_time_ns=kStart+12*kMs;
    const auto fresh=can::encode_drive_frame(actual,drive_tx);ASSERT_TRUE(fresh);
    ASSERT_TRUE(rear->feedback.push(*fresh));host.service();
    EXPECT_TRUE(host.allocation_ready(out,release));
    EXPECT_EQ(host.feedback().rear.drive_actual->wheel_speed->source_time_ns,kStart+12*kMs);
    EXPECT_EQ(host.completed_batches(),2U);
}
TEST_F(AsyncOwnerTest, RecordedInsufficientGrantCannotCoverNextTwentyMillisecondRelease) {
    constexpr std::uint64_t release=532747851408166,source=532747855410737,expiry=532747871338563;
    EXPECT_EQ(release+20*kMs-expiry,69603U);
    clock.now=source;initialize();
    struct Trace final:transport::TransportTrace {
        std::vector<transport::TransportTraceRow> rows;
        void record(transport::TransportTraceRow row) noexcept override {rows.push_back(row);}
    } trace;
    trace.rows.reserve(32);port.transport_trace(&trace);
    central::VehicleManagementOutput out;
    for(auto* m:{&out.power_request,&out.drive_permission}) {
        m->epoch=3;m->source_time_ns=source;m->local_state=can::ActuatorLocalState::Normal;m->origin=can::ActuatorOrigin::NormalPath;
    }
    out.power_request.kind=can::BmsFrameKind::PowerRequest;out.drive_permission.kind=can::BmsFrameKind::DrivePermission;
    out.power_request.content=can::BmsPowerRequest{can::BmsPowerAction::Enable,source+50*kMs,source};
    out.drive_permission.content=can::BmsDriveGrant{can::BmsDrivePermission::AllowNormal,0,source,source,expiry};
    out.power_parent=out.permission_parent=can::BmsParentContext{3,0,source,source+60*kMs};
    ASSERT_TRUE(port.deliver_power(out));const auto r=rear->work.pop();ASSERT_TRUE(r);
    can::BmsTxState tx{can::BmsFrameKind::DrivePermission};const auto frame=can::encode_bms_frame(out.drive_permission,tx);ASSERT_TRUE(frame);
    clock.now=532747855631899;ack(*rear,*r,true,2);ASSERT_TRUE(rear->feedback.push(*frame));port.service();
    ASSERT_TRUE(port.current_permission());EXPECT_TRUE(port.commands_settled());
    EXPECT_FALSE(port.allocation_ready(out,release));
    ASSERT_FALSE(trace.rows.empty());const auto& decision=trace.rows.back();
    EXPECT_STREQ(decision.stage,"allocation-readiness");EXPECT_EQ(decision.outcome,3);
    EXPECT_EQ(decision.token,0U);EXPECT_EQ(decision.operation,-1); // Not a transaction identity.
    EXPECT_EQ(decision.sent_ns,release);EXPECT_EQ(decision.original_source_ns,source);
    EXPECT_EQ(decision.inner_deadline_ns,expiry);
    clock.now=532747859008926;EXPECT_FALSE(port.allocation_ready(out,release));
    EXPECT_TRUE(gate.allows(3)); // This port does not fabricate a Leaf completion or expiry extension.
    EXPECT_FALSE(front->work.pop());EXPECT_FALSE(rear->work.pop());
}
TEST_F(AsyncOwnerTest, BrokenMailboxCannotBeRepairedByEpochAndProtectionBypassesIt) {
    initialize(); const transport::ZoneRequest value{};
    for(std::size_t i=0;i<transport::kBudget;++i) ASSERT_TRUE(front->work.push(value));
    EXPECT_FALSE(front->work.push(value)); port.service(); EXPECT_FALSE(gate.allows(3)); EXPECT_TRUE(front->protection.pending(3));
    clock.now+=kMs; EXPECT_FALSE(port.initialize({4,clock.now}));
}
TEST_F(AsyncOwnerTest, ClockRollbackClosesBothZonesWithoutNormalRetry) {
    initialize(); --clock.now; port.service(); EXPECT_TRUE(port.transport_fault()); EXPECT_FALSE(gate.allows(3)); EXPECT_TRUE(rear->protection.pending(3));
}
TEST(AsyncZoneOwner, PartialLeafArmMustProtectBothLeavesThroughIndependentSignals) {
    Clock clock; transport::RunGate gate; auto central=std::make_unique<transport::ZoneLink>();
    auto leaves=std::make_unique<std::array<transport::LeafLink,transport::kLeaves>>();
    std::array<transport::LeafLink*,transport::kLeaves> ptrs{}; for(std::size_t i=0;i<ptrs.size();++i) ptrs[i]=&(*leaves)[i];
    zone::AsyncZoneOwner zone{zone::ZoneScope::Front,clock,gate,*central,ptrs}; ASSERT_TRUE(zone.initialize(3,kStart)); gate.release(3);
    ASSERT_TRUE(central->work.push({3,1,kStart,kStart+20*kMs,transport::Arm{}})); zone.service();
    const auto steer=(*leaves)[0].work.pop(),brake=(*leaves)[1].work.pop(); ASSERT_TRUE(steer); ASSERT_TRUE(brake);
    ASSERT_TRUE((*leaves)[0].reports.push(transport::LeafResult{3,1,kStart,transport::LeafOperation::Arm,true}));
    ASSERT_TRUE((*leaves)[1].reports.push(transport::LeafResult{3,1,kStart,transport::LeafOperation::Arm,false})); zone.service();
    EXPECT_TRUE(zone.faulted()); EXPECT_FALSE(gate.allows(3));
    EXPECT_TRUE((*leaves)[0].protection.pending(3)); EXPECT_TRUE((*leaves)[1].protection.pending(3));
    const auto result=central->results.pop(); ASSERT_TRUE(result); EXPECT_FALSE(result->accepted); EXPECT_FALSE(zone.protected_selected());
    (*leaves)[0].protection.selected.store(3); (*leaves)[1].protection.selected.store(3); zone.service(); EXPECT_TRUE(central->protection.acknowledged(3));
}
TEST(AsyncZoneOwner, ExpiredQueueEntryIsRejectedWithoutRestampingOrLeafDispatch) {
    Clock clock; transport::RunGate gate; auto central=std::make_unique<transport::ZoneLink>();
    auto leaves=std::make_unique<std::array<transport::LeafLink,transport::kLeaves>>();
    std::array<transport::LeafLink*,transport::kLeaves> ptrs{}; for(std::size_t i=0;i<ptrs.size();++i) ptrs[i]=&(*leaves)[i];
    zone::AsyncZoneOwner zone{zone::ZoneScope::Front,clock,gate,*central,ptrs}; ASSERT_TRUE(zone.initialize(3,kStart)); gate.release(3);
    const transport::ZoneRequest original{3,9,kStart,kStart+20*kMs,transport::Arm{}}; ASSERT_TRUE(central->work.push(original));
    clock.now=original.deadline_ns; zone.service(); const auto result=central->results.pop(); ASSERT_TRUE(result);
    EXPECT_FALSE(result->accepted); EXPECT_EQ(result->token,original.token); EXPECT_FALSE((*leaves)[0].work.pop()); EXPECT_FALSE((*leaves)[1].work.pop());
    EXPECT_TRUE(zone.faulted()); EXPECT_TRUE((*leaves)[0].protection.pending(3));
}
}  // namespace
