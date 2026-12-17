#include "remote_leaf_endpoint.hpp"
#include "m4_owner_network.hpp"
#include <gtest/gtest.h>

namespace {
using namespace stratadrive;
constexpr std::uint64_t kMs=1000000,kClock=99;
struct RemoteLeafTest : ::testing::Test {
    simulation::m4_detail::Clock clock{false};transport::RunGate gate;transport::LeafLink link;
    // Step only the leaf's clock at a service boundary, without wall-clock sleeps.
    struct LeafClock : transport::Clock {
        explicit LeafClock(simulation::m4_detail::Clock& source):source(source) {}
        simulation::m4_detail::Clock& source;
        unsigned advance_on_read=0;
        std::uint64_t now_ns() noexcept override {
            if(advance_on_read && --advance_on_read==0) ++source.logical;
            return source.now_ns();
        }
    } leaf_clock{clock};
    std::array<runtime::LatestSnapshot<simulation::OwnerSensors>,session::kRoleCount> sensors;
    std::array<runtime::LatestSnapshot<simulation::OwnerActuation>,transport::kLeaves> outputs;
    simulation::BmsGateChannel bms;std::vector<simulation::M4Event> events;transport::Protection observer;
    simulation::m4_detail::PhysicalOwner physical{clock,gate,sensors,outputs,clock.now_ns(),events,observer,42};
    simulation::AsyncLeafOwner actor{transport::Leaf::Steering,leaf_clock,gate,link,sensors[2],outputs[0],bms};
    simulation::RemoteLeafEndpoint endpoint{session::Role::Steering,actor,gate,link,{kClock,kClock,0,0,true}};
    session::Plan plan{};std::uint32_t sequence{0};can::SteeringTxState tx{can::SteeringFrameKind::Command};
    void SetUp() override { physical.step();clock.logical+=kMs;physical.step(); }
    std::optional<remote::OwnerMessage> send(remote::OwnerPayload payload,session::Role from=session::Role::CentralIngress) {
        const remote::OwnerMessage m{from,session::Role::Steering,kClock,std::move(payload)};
        const auto packet=remote::encode_owner_message(m);if(!packet) {ADD_FAILURE()<<"wire encode";return {};}
        const auto decoded=remote::decode_owner_message(packet->bytes.data(),packet->size);
        if(!decoded) {ADD_FAILURE()<<"wire decode";return {};}
        return endpoint.receive(*decoded);
    }
    void step(bool renew=false) {clock.logical+=kMs;physical.step();if(renew && clock.logical% (10*kMs)==0) credit();endpoint.poll();while(endpoint.take_report()){} }
    void ready(std::uint32_t epoch=42) {
        sequence=0;plan={epoch,clock.logical,clock.logical+2000*kMs,clock.logical+20*kMs,clock.logical+40*kMs};
        auto proposal=plan;proposal.enable_ns=proposal.commit_deadline_ns=0;
        auto ack=send(session::Control{session::Role::Steering,session::Phase::Prepare,proposal,clock.logical});ASSERT_TRUE(ack);ASSERT_TRUE(std::get<session::Ack>(ack->payload).accepted);
        EXPECT_FALSE(send(session::Control{session::Role::Steering,session::Phase::Initialize,plan,clock.logical}));
        while(clock.logical<plan.enable_ns) {clock.logical+=kMs;physical.step();const auto response=endpoint.poll();if(response) { EXPECT_TRUE(std::get<session::Ack>(response->payload).accepted); }}
        ack=send(session::Control{session::Role::Steering,session::Phase::Release,plan,clock.logical});ASSERT_TRUE(ack);ASSERT_TRUE(std::get<session::Ack>(ack->payload).accepted);
    }
    void credit() {send(remote::RunLease{plan,sequence++,clock.logical,clock.logical+60*kMs});}
    transport::LeafRequest request(transport::LeafOperation op) {
        transport::LeafRequest r;r.epoch=plan.epoch;r.token=123;r.sent_ns=clock.logical;r.deadline_ns=clock.logical+20*kMs;r.operation=op;return r;
    }
    void arm() {
        credit();for(unsigned i=0;i<10;++i) step(true);
        EXPECT_FALSE(send(request(transport::LeafOperation::Arm),session::Role::FrontZone));endpoint.poll();
        bool found=false;while(const auto report=endpoint.take_report()) {
            const auto& body=std::get<transport::LeafReport>(report->payload);if(const auto* r=std::get_if<transport::LeafResult>(&body)) {found=true;EXPECT_TRUE(r->accepted);}
        }EXPECT_TRUE(found);
    }
    transport::LeafRequest command(std::uint32_t seq=0) {
        auto r=request(transport::LeafOperation::Frame);central::VehicleRequest root{plan.epoch,seq,clock.logical,clock.logical+60*kMs,.2,.02,0,false};
        r.command=central::CommandContext{root,clock.logical,clock.logical+30*kMs};
        can::SteeringMessage m;m.kind=can::SteeringFrameKind::Command;m.epoch=plan.epoch;m.sequence=seq;m.source_time_ns=clock.logical;
        m.local_state=can::ActuatorLocalState::Normal;m.origin=can::ActuatorOrigin::NormalPath;m.angle_rad=.054;
        const auto frame=can::encode_steering_frame(m,tx);EXPECT_TRUE(frame);if(frame)r.frame=*frame;return r;
    }
    void reach_last_authorized_tick() {
        ready();arm();
        auto r=command();
        r.command->expires_at_ns=clock.logical+20*kMs+1;
        ASSERT_FALSE(send(r,session::Role::FrontZone));endpoint.poll();
        ASSERT_EQ(actor.received_commands(),1U);
        for(unsigned i=0;i<19;++i) step(true);
        clock.logical+=kMs;physical.step();
        ASSERT_TRUE(gate.allows(plan.epoch));ASSERT_FALSE(actor.faulted());
        ASSERT_TRUE(actor.command_success_observation());
    }
    void expect_expired_during_service(unsigned clock_read) {
        ASSERT_NO_FATAL_FAILURE(reach_last_authorized_tick());
        const auto previous=actor.command_success_observation()->observed_ns;
        const auto expiry=clock.logical+1;
        leaf_clock.advance_on_read=clock_read;
        actor.service();
        EXPECT_EQ(clock.logical,expiry);
        EXPECT_TRUE(actor.faulted());EXPECT_FALSE(gate.allows(plan.epoch));
        const auto out=outputs[0].read();ASSERT_TRUE(out && out->steering);
        EXPECT_EQ(out->steering->mode,steering::ActuationMode::Hold);
        EXPECT_EQ(actor.command_success_observation()->observed_ns,previous);
        ASSERT_TRUE(actor.expiry_observation());
        EXPECT_EQ(actor.expiry_observation()->observed_ns,expiry);
        EXPECT_EQ(link.protection.selected.load(),plan.epoch);
    }
};
TEST_F(RemoteLeafTest, OneNanosecondBeforeExpiryStillAllowsNormalOutput) {
    ASSERT_NO_FATAL_FAILURE(reach_last_authorized_tick());actor.service();
    const auto out=outputs[0].read();ASSERT_TRUE(out && out->steering);
    EXPECT_EQ(out->steering->mode,steering::ActuationMode::Target);
    EXPECT_EQ(actor.command_success_observation()->observed_ns,clock.logical);
    EXPECT_FALSE(actor.expiry_observation());
}
TEST_F(RemoteLeafTest, ExpiryBetweenIngressAndControlProtectsInSameService) {
    expect_expired_during_service(2);
}
TEST_F(RemoteLeafTest, ExpiryAtControlCompletionCannotPublishNormalOutput) {
    expect_expired_during_service(3);
}
TEST_F(RemoteLeafTest, ReplacementAtExpiryCannotHideThePreviousAuthorityGap) {
    ASSERT_NO_FATAL_FAILURE(reach_last_authorized_tick());
    ASSERT_TRUE(link.work.push(command(1)));
    leaf_clock.advance_on_read=3; // ingress and dequeue are timely, frame acceptance is not
    actor.service();
    EXPECT_TRUE(actor.faulted());EXPECT_FALSE(gate.allows(plan.epoch));
    EXPECT_EQ(actor.received_commands(),1U);
    ASSERT_TRUE(actor.expiry_observation());
    EXPECT_EQ(actor.expiry_observation()->accepted.command->parent.sequence,0U);
}
TEST_F(RemoteLeafTest, LocalReleaseAndUnarmedCreditCannotApplyACommand) {
    ready();EXPECT_FALSE(endpoint.diagnostic_evidence().accepted);EXPECT_FALSE(endpoint.allowed());auto r=command();auto rejected=send(r,session::Role::FrontZone);ASSERT_TRUE(rejected);
    EXPECT_FALSE(std::get<transport::LeafResult>(std::get<transport::LeafReport>(rejected->payload)).accepted);
    credit();ASSERT_TRUE(endpoint.diagnostic_evidence().accepted);EXPECT_EQ(endpoint.diagnostic_evidence().clock.source_domain,kClock);
    EXPECT_EQ(endpoint.diagnostic_evidence().accepted->plan.epoch,plan.epoch);
    EXPECT_TRUE(endpoint.allowed());EXPECT_FALSE(send(r,session::Role::FrontZone));endpoint.poll();EXPECT_EQ(actor.received_commands(),0U);
    const auto out=outputs[0].read();if(out && out->steering) { EXPECT_EQ(out->steering->mode,steering::ActuationMode::Hold); }
}
TEST_F(RemoteLeafTest, ArmedOriginalFrameProducesOriginalActualAndCompositeExpiryProtects) {
    ready();arm();const auto r=command();EXPECT_FALSE(send(r,session::Role::FrontZone));endpoint.poll();EXPECT_EQ(actor.received_commands(),1U);
    for(unsigned i=0;i<10;++i) step(true);
    clock.logical+=kMs;physical.step();endpoint.poll();bool actual=false;
    // Advance to the next control publication and verify receiver sees raw
    // source metadata from the actuator, not an adapter-generated echo.
    for(unsigned i=0;i<10;++i) {
        clock.logical+=kMs;physical.step();endpoint.poll();
        while(const auto m=endpoint.take_report()) {const auto& report=std::get<transport::LeafReport>(m->payload);
            if(const auto* f=std::get_if<transport::Feedback>(&report)) if(const auto* raw=std::get_if<can::SteeringFrame>(f)) {
                const auto p=remote::encode_owner_message(*m);ASSERT_TRUE(p);const auto decoded=remote::decode_owner_message(p->bytes.data(),p->size);ASSERT_TRUE(decoded);
                const auto& kept=std::get<can::SteeringFrame>(std::get<transport::Feedback>(std::get<transport::LeafReport>(decoded->payload)));
                EXPECT_EQ(raw->payload,kept.payload);const auto sample=can::decode_steering_frame(kept);ASSERT_TRUE(sample);
                EXPECT_EQ(sample->epoch,42U);EXPECT_EQ(sample->source_time_ns,clock.logical);ASSERT_TRUE(sample->angle_rad);EXPECT_NEAR(*sample->angle_rad,.1,.02);actual=true;
            }
        }
    }
    EXPECT_TRUE(actual);
    // Command and global credit expire independently; no Central atomic bypass.
    while(endpoint.lease_fault()==remote::RunLeaseFault::None) step();
    EXPECT_TRUE(actor.faulted());EXPECT_FALSE(endpoint.allowed());credit();EXPECT_FALSE(endpoint.allowed());
    EXPECT_TRUE(link.protection.acknowledged(42));
}
TEST_F(RemoteLeafTest, CreditSourceAgeAloneProtectsAnUnarmedLiveActor) {
    ready();credit();const auto source=clock.logical;
    while(clock.logical<source+30*kMs) step();
    EXPECT_TRUE(endpoint.allowed());EXPECT_FALSE(actor.faulted());step();
    EXPECT_EQ(endpoint.lease_fault(),remote::RunLeaseFault::Expired);EXPECT_TRUE(actor.faulted());EXPECT_FALSE(endpoint.allowed());
    ASSERT_TRUE(endpoint.diagnostic_evidence().accepted);EXPECT_EQ(endpoint.diagnostic_evidence().accepted->source_time_ns,source);
    credit();EXPECT_EQ(endpoint.lease_fault(),remote::RunLeaseFault::Expired);EXPECT_FALSE(endpoint.allowed());
}
TEST_F(RemoteLeafTest, ExplicitProtectionAckIsLeafSelectionAndPreviousEpochCannotProtectNewSession) {
    ready();arm();const auto before=sensors[2].read();ASSERT_TRUE(before);const auto angle=before->angle;ASSERT_TRUE(angle);
    const remote::ProtectionRequest p{42,987,clock.logical,clock.logical+20*kMs};auto ack=send(p);ASSERT_TRUE(ack);
    EXPECT_TRUE(std::get<remote::ProtectionAck>(ack->payload).selected);EXPECT_EQ(ack->from,session::Role::Steering);EXPECT_TRUE(actor.faulted());
    const auto selected=std::get<remote::ProtectionAck>(ack->payload).selected_ns;step();ack=send(p);ASSERT_TRUE(ack);EXPECT_EQ(std::get<remote::ProtectionAck>(ack->payload).selected_ns,selected);
    for(unsigned i=0;i<10;++i) { step(); }
    ready(43);EXPECT_FALSE(endpoint.diagnostic_evidence().accepted);credit();EXPECT_TRUE(endpoint.allowed());EXPECT_FALSE(send(p));EXPECT_TRUE(endpoint.allowed());
    const auto after=sensors[2].read();ASSERT_TRUE(after);ASSERT_TRUE(after->angle);EXPECT_EQ(after->angle->model_epoch,angle->model_epoch);EXPECT_NEAR(after->angle->angle_rad,angle->angle_rad,1e-12);
    auto old=request(transport::LeafOperation::Arm);old.epoch=42;auto rejected=send(old,session::Role::FrontZone);ASSERT_TRUE(rejected);
    EXPECT_FALSE(std::get<transport::LeafResult>(std::get<transport::LeafReport>(rejected->payload)).accepted);EXPECT_TRUE(endpoint.allowed());
}
TEST_F(RemoteLeafTest, ExpiredStopLeaseCannotBeRestampedByTransport) {
    ready();arm();send(command(),session::Role::FrontZone);endpoint.poll();for(unsigned i=0;i<10;++i)step(true);
    auto stop=request(transport::LeafOperation::Stop);stop.lease=ActuatorStopLease{42,0,clock.logical,clock.logical+20*kMs};
    send(stop,session::Role::FrontZone);endpoint.poll();bool selected=false;while(const auto m=endpoint.take_report())if(const auto* r=std::get_if<transport::LeafResult>(&std::get<transport::LeafReport>(m->payload)))selected=r->accepted;
    EXPECT_TRUE(selected);for(unsigned i=0;i<25;++i)step(true);EXPECT_TRUE(actor.faulted());EXPECT_FALSE(endpoint.allowed());
}
TEST_F(RemoteLeafTest, NormalFifoOverflowLatchesSessionAndNewEpochCannotRepairFailedLink) {
    ready();credit();const auto r=request(transport::LeafOperation::Arm);
    for(std::size_t i=0;i<transport::kBudget+1;++i)send(r,session::Role::FrontZone);
    EXPECT_TRUE(link.failed());EXPECT_TRUE(actor.faulted());EXPECT_FALSE(endpoint.allowed());
    auto proposal=plan;proposal.epoch=43;proposal.requested_ns=clock.logical;proposal.enable_ns=proposal.commit_deadline_ns=0;
    auto ack=send(session::Control{session::Role::Steering,session::Phase::Prepare,proposal,clock.logical});ASSERT_TRUE(ack);EXPECT_FALSE(std::get<session::Ack>(ack->payload).accepted);
}
TEST_F(RemoteLeafTest, PreparedRejoinCannotReapplyOldCreditProtectionAcrossEnable) {
    ready();credit();const remote::RunLease old{plan,sequence++,clock.logical,clock.logical+60*kMs};
    endpoint.continuity_lost();ASSERT_TRUE(actor.faulted());
    plan={43,clock.logical,clock.logical+2000*kMs,clock.logical+20*kMs,clock.logical+40*kMs};
    auto proposal=plan;proposal.enable_ns=proposal.commit_deadline_ns=0;
    const auto prepared=send(session::Control{session::Role::Steering,session::Phase::Prepare,proposal,clock.logical});
    ASSERT_TRUE(prepared);ASSERT_TRUE(std::get<session::Ack>(prepared->payload).accepted);
    ASSERT_FALSE(send(session::Control{session::Role::Steering,session::Phase::Initialize,plan,clock.logical}));
    // Actual independent plant remains active; the old actor is already safely
    // quiescent. A stale credit callback/service occurs10us after agreed enable.
    while(clock.logical<plan.enable_ns){clock.logical+=kMs;physical.step();}
    clock.logical+=10000;physical.step();EXPECT_FALSE(send(old));EXPECT_FALSE(endpoint.allowed());
    const auto initialized=endpoint.poll();ASSERT_TRUE(initialized);
    EXPECT_TRUE(std::get<session::Ack>(initialized->payload).accepted);
    EXPECT_EQ(std::get<session::Ack>(initialized->payload).plan.enable_ns,plan.enable_ns);
    EXPECT_EQ(std::get<session::Ack>(initialized->payload).plan.commit_deadline_ns,plan.commit_deadline_ns);
    EXPECT_FALSE(endpoint.allowed()); // INIT, old credit and probes cannot grant Run
    const auto released=send(session::Control{session::Role::Steering,session::Phase::Release,plan,clock.logical});
    ASSERT_TRUE(released);EXPECT_TRUE(std::get<session::Ack>(released->payload).accepted);
    sequence=0;credit();EXPECT_TRUE(endpoint.allowed());
    // Real Abort is not the old-credit replay case: it must still select and
    // publish protection while a subsequent proposal is quiescent.
    proposal={44,clock.logical,clock.logical+2000*kMs,0,0};
    const auto next=send(session::Control{session::Role::Steering,session::Phase::Prepare,proposal,clock.logical});
    ASSERT_TRUE(next);ASSERT_TRUE(std::get<session::Ack>(next->payload).accepted);
    clock.logical+=kMs;physical.step();
    EXPECT_FALSE(send(session::Control{session::Role::Steering,session::Phase::Abort,proposal,clock.logical}));
    const auto out=outputs[0].read();ASSERT_TRUE(out);EXPECT_EQ(out->source_ns,clock.logical);
    EXPECT_FALSE(endpoint.allowed());EXPECT_TRUE(actor.faulted());
}
// Keep the existing negative-response compatibility, but never reclassify its session.
struct RemoteOldRequestTest : RemoteLeafTest, ::testing::WithParamInterface<transport::LeafOperation> {};
TEST_P(RemoteOldRequestTest, RejoinedLeafReplyCannotPoisonCurrentZonePendingArm) {
    ready();arm();send(remote::ProtectionRequest{42,9,clock.logical,clock.logical+20*kMs});
    for(unsigned i=0;i<10;++i)step();
    ready(43);credit();
    transport::RunGate zone_gate; transport::ZoneLink central;
    std::array<transport::LeafLink,transport::kLeaves> leaves;
    std::array<transport::LeafLink*,transport::kLeaves> ptrs{};
    for(std::size_t i=0;i<ptrs.size();++i)ptrs[i]=&leaves[i];
    zone::AsyncZoneOwner zone{zone::ZoneScope::Front,clock,zone_gate,central,ptrs};
    ASSERT_TRUE(zone.initialize(43,clock.logical));zone_gate.release(43);
    ASSERT_TRUE(central.work.push({43,123,clock.logical,clock.logical+20*kMs,transport::Arm{}}));zone.service();
    const auto steer=leaves[0].work.pop(),brake=leaves[1].work.pop();ASSERT_TRUE(steer);ASSERT_TRUE(brake);
    const auto history=zone.input_history();const auto commands=actor.received_commands();
    auto old=request(GetParam());old.epoch=42;
    auto response=send(old,session::Role::FrontZone);ASSERT_TRUE(response);
    const auto rejected=std::get<transport::LeafReport>(response->payload);
    const auto result=std::get<transport::LeafResult>(rejected);
    EXPECT_EQ(result.epoch,42U);EXPECT_EQ(result.token,old.token);EXPECT_EQ(result.operation,old.operation);EXPECT_FALSE(result.accepted);
    for(unsigned i=0;i<2;++i) { // delayed/duplicated negative reply must not consume the pending arm
        ASSERT_TRUE(leaves[0].reports.push(rejected));zone.service();
        EXPECT_FALSE(zone.faulted());EXPECT_TRUE(zone_gate.allows(43));EXPECT_FALSE(central.results.pop());
    }
    EXPECT_TRUE(endpoint.allowed());EXPECT_FALSE(actor.faulted());EXPECT_EQ(actor.received_commands(),commands);
    const auto after=zone.input_history();for(std::size_t i=0;i<history.size();++i) {
        EXPECT_EQ(history[i].epoch,after[i].epoch);EXPECT_EQ(history[i].source_ns,after[i].source_ns);EXPECT_EQ(history[i].received_ns,after[i].received_ns);
    }
    ASSERT_TRUE(leaves[0].reports.push(transport::LeafResult{43,123,clock.logical,transport::LeafOperation::Arm,true}));
    ASSERT_TRUE(leaves[1].reports.push(transport::LeafResult{43,123,clock.logical,transport::LeafOperation::Arm,true}));zone.service();
    const auto armed=central.results.pop();ASSERT_TRUE(armed);EXPECT_TRUE(armed->accepted);EXPECT_TRUE(zone_gate.allows(43));
    // A genuine current-session negative Frame still selects protection.
    ASSERT_TRUE(leaves[0].reports.push(transport::LeafResult{43,124,clock.logical,transport::LeafOperation::Frame,false}));zone.service();
    EXPECT_TRUE(zone.faulted());EXPECT_FALSE(zone_gate.allows(43));
}
INSTANTIATE_TEST_SUITE_P(FrameArmStop,RemoteOldRequestTest,::testing::Values(
    transport::LeafOperation::Frame,transport::LeafOperation::Arm,transport::LeafOperation::Stop));
TEST_F(RemoteLeafTest, ProtectionInterleavedNonMonotonicTokensKeepFirstSelection) {
    ready();credit();const remote::ProtectionRequest a{42,90,clock.logical,clock.logical+20*kMs};
    const auto first=send(a);ASSERT_TRUE(first);const auto selected=std::get<remote::ProtectionAck>(first->payload).selected_ns;
    ++clock.logical;const remote::ProtectionRequest b{42,7,clock.logical,clock.logical+19*kMs};ASSERT_TRUE(send(b));
    ++clock.logical;const auto replay=send(a);ASSERT_TRUE(replay);const auto ack=std::get<remote::ProtectionAck>(replay->payload);
    EXPECT_EQ(ack.selected_ns,selected);EXPECT_EQ(ack.request.source_time_ns,a.source_time_ns);EXPECT_EQ(ack.request.deadline_ns,a.deadline_ns);
}
TEST_F(RemoteLeafTest, ProtectionTokenMutationIsRejectedEvenAfterAnotherRequest) {
    ready();credit();const remote::ProtectionRequest a{42,90,clock.logical,clock.logical+20*kMs};ASSERT_TRUE(send(a));
    ++clock.logical;ASSERT_TRUE(send(remote::ProtectionRequest{42,7,clock.logical,clock.logical+19*kMs}));
    auto forged=a;++forged.source_time_ns;EXPECT_FALSE(send(forged));forged=a;--forged.deadline_ns;EXPECT_FALSE(send(forged));
    const auto replay=send(a);ASSERT_TRUE(replay);EXPECT_EQ(std::get<remote::ProtectionAck>(replay->payload).selected_ns,a.source_time_ns);
}
TEST_F(RemoteLeafTest, ProtectionIssuerIdentityHasSeparateImmutableRecords) {
    ready();credit();const remote::ProtectionRequest a{42,90,clock.logical,clock.logical+20*kMs};const auto central=send(a);ASSERT_TRUE(central);
    ++clock.logical;auto z=a;z.source_time_ns=clock.logical;const auto zone=send(z,session::Role::FrontZone);ASSERT_TRUE(zone);
    ++clock.logical;ASSERT_TRUE(send(remote::ProtectionRequest{42,7,clock.logical,clock.logical+19*kMs}));
    const auto again_c=send(a),again_z=send(z,session::Role::FrontZone);ASSERT_TRUE(again_c);ASSERT_TRUE(again_z);
    EXPECT_EQ(std::get<remote::ProtectionAck>(again_c->payload).selected_ns,std::get<remote::ProtectionAck>(central->payload).selected_ns);
    EXPECT_EQ(std::get<remote::ProtectionAck>(again_z->payload).selected_ns,std::get<remote::ProtectionAck>(zone->payload).selected_ns);
    const remote::OwnerMessage wrong{session::Role::RearZone,session::Role::Steering,kClock,a};
    EXPECT_FALSE(remote::encode_owner_message(wrong));EXPECT_FALSE(endpoint.receive(wrong));
}
TEST_F(RemoteLeafTest, ExpiredProtectionCannotRenewAndNewEpochClearsIdentityRecords) {
    ready();credit();const remote::ProtectionRequest a{42,90,clock.logical,clock.logical+20*kMs};ASSERT_TRUE(send(a));
    while(clock.logical<a.deadline_ns) { step(); }
    EXPECT_FALSE(send(a));
    auto forged=a;forged.source_time_ns=clock.logical;forged.deadline_ns=clock.logical+20*kMs;EXPECT_FALSE(send(forged));
    ready(43);credit();EXPECT_FALSE(send(a));forged.epoch=43;forged.source_time_ns=clock.logical;forged.deadline_ns=clock.logical+20*kMs;
    const auto ack=send(forged);ASSERT_TRUE(ack);EXPECT_EQ(std::get<remote::ProtectionAck>(ack->payload).selected_ns,clock.logical);
}
TEST_F(RemoteLeafTest, FullProtectionCacheNeverEvictsLiveOrExpiredTokenIdentity) {
    ready();credit();const remote::ProtectionRequest first{42,900,clock.logical,clock.logical+20*kMs};ASSERT_TRUE(send(first));
    for(std::size_t i=1;i<transport::kBudget;++i) {++clock.logical;ASSERT_TRUE(send(remote::ProtectionRequest{42,900-i,clock.logical,first.deadline_ns}));}
    ++clock.logical;EXPECT_FALSE(send(remote::ProtectionRequest{42,500,clock.logical,first.deadline_ns}));
    const auto replay=send(first);ASSERT_TRUE(replay);EXPECT_EQ(std::get<remote::ProtectionAck>(replay->payload).selected_ns,first.source_time_ns);
    // Capacity is per issuer. No token ordering is assumed and no ACK is fabricated on saturation.
    ASSERT_TRUE(send(remote::ProtectionRequest{42,500,clock.logical,first.deadline_ns},session::Role::FrontZone));
    while(clock.logical<first.deadline_ns)step();
    auto forged=first;forged.source_time_ns=clock.logical;forged.deadline_ns=clock.logical+20*kMs;EXPECT_FALSE(send(forged));
    EXPECT_FALSE(send(remote::ProtectionRequest{42,501,clock.logical,clock.logical+20*kMs}));EXPECT_TRUE(actor.faulted());
}
} // namespace
