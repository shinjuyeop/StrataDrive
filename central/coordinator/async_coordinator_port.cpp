#include "async_coordinator_port.hpp"

#include <algorithm>
#include <limits>

namespace stratadrive::central {
namespace {
const can::BmsPhysicalRanges kRanges{{0,1000},{-3000,3000},{-50,150},100000};
}
AsyncCoordinatorPort::AsyncCoordinatorPort(transport::Clock& clock,transport::RunGate& gate,transport::ZoneLink& front,transport::ZoneLink& rear,CommandRenewal renewal)
    :renewal_(renewal),clock_(clock),gate_(gate),links_{&front,&rear},status_({can::BmsFrameKind::PowerStatus,kRanges}),
    limits_({can::BmsFrameKind::PowerLimits,kRanges}),permission_({can::BmsFrameKind::DrivePermission,kRanges}) {}
bool AsyncCoordinatorPort::remote_inputs_ready(std::uint64_t due,std::uint64_t now) {
    if(!remote_wheel_headroom_)return true;
    const auto drive=drive_.current_sample(now);
    const auto permission=current_permission();
    if(!drive || !drive->wheel_speed || !permission || permission->message.source_time_ns<due ||
       !can::bms_permission_allows_normal(*permission))return false;
    // Leave time for Zone/CAN delivery, the actuator body, receiver return
    // and the complete upcoming 10 ms physical interval.
    const auto t=drive->wheel_speed->source_time_ns;
    // Anchor the first real 50 Hz controller release to an acquisition from
    // its due slot. Following releases stay on the original 20 ms grid.
    return align_wheel_ ? controller_start_ready(due,now,t,permission->message.source_time_ns)
                        : t<=now && now-t<=10000000;
}
bool AsyncCoordinatorPort::enable_wheel_renewal_wait() noexcept {
    if(session_.epoch || renewal_!=CommandRenewal::Host10ms)return false;
    wait_for_wheel_renewal_=true;
    return true;
}
bool AsyncCoordinatorPort::initialize(CoordinatorSession s) {
    const auto now=now_ns();
    if(s.epoch==0 || s.epoch<=session_.epoch || now<s.enable_ns || s.enable_ns<observed_ || links_[0]->failed() || links_[1]->failed()) return false;
    if(!steering_.start_session(s.epoch,s.enable_ns) || !brake_.start_session(s.epoch,s.enable_ns) || !drive_.start_session(s.epoch,s.enable_ns) ||
        !status_.start_session(s.epoch,s.enable_ns) || !limits_.start_session(s.epoch,s.enable_ns) || !permission_.start_session(s.epoch,s.enable_ns) ||
        !front_.start_session(s.epoch,s.enable_ns) || !rear_.start_session(s.epoch,s.enable_ns)) return false;
    session_=s; observed_=now; failed_=false; fault_=AsyncTransportFault::None; fault_observation_.reset(); failed_operation_=-1; pending_={}; issued_={}; issued_next_=0; commands_.reset();
    deferred_vehicle_count_=0;
    vehicle_sequence_.reset();
    active_intervals_=false;
    applied_source_ns_=0;
    command_sequence_=0;
    armed_={}; stopped_={}; arm_sent_=false; stop_.reset(); command_source_ns_=0; vehicle_expiry_ns_=0; next_controller_release_=0; command_root_sequence_=0; traced_release_=command_expiry_ns_=0; traced_permission_=0; traced_readiness_=-1; return true;
}
bool AsyncCoordinatorPort::session_ready(CoordinatorSession s) noexcept {
    return !failed_ && s.epoch!=0 && s.epoch==session_.epoch && s.enable_ns==session_.enable_ns && !gate_.allows(s.epoch) &&
        !links_[0]->failed() && !links_[1]->failed();
}
void AsyncCoordinatorPort::fail(AsyncTransportFault fault,const Pending* pending) {
    if(!failed_) {
        fault_=fault;
        TransportFaultObservation o{fault,session_,now_ns()};
        if(pending){const auto& r=pending->request;o.operation=static_cast<int>(transport::operation(r.work));o.token=r.token;o.sent_ns=r.sent_ns;o.deadline_ns=r.deadline_ns;o.stop_handoff=transport::operation(r.work)==transport::Operation::Stop;}
        fault_observation_=o;
    }
    failed_=true; gate_.close(); protect();
}
bool AsyncCoordinatorPort::protect() noexcept {
    if(session_.epoch==0) return false;
    gate_.close();
    for(auto* link:links_) link->protection.request(session_.epoch);
    return links_[0]->protection.acknowledged(session_.epoch) && links_[1]->protection.acknowledged(session_.epoch);
}
bool AsyncCoordinatorPort::post(std::size_t zone,const transport::ZoneWork& work,std::uint64_t expiry,std::optional<std::uint64_t> original_sent) noexcept {
    const auto now=now_ns();
    if(failed_ || !gate_.allows(session_.epoch) || expiry<=now || next_token_==std::numeric_limits<std::uint64_t>::max()) {
        if(trace_) {
            const transport::ZoneRequest attempted{session_.epoch,next_token_,now,expiry,work};
            const int reason=(failed_?1:0) | (!gate_.allows(session_.epoch)?2:0) | (expiry<=now?4:0) | (next_token_==std::numeric_limits<std::uint64_t>::max()?8:0);
            transport::trace(trace_,"central-post-rejected",now_ns(),zone,attempted,reason);
        }
        return false;
    }
    const auto deadline=now+std::min(transport::kResultBudgetNs,expiry-now);
    auto slot=std::find_if(pending_.begin(),pending_.end(),[](const auto& p) { return !p; });
    if(slot==pending_.end()) {
        if(trace_)transport::trace(trace_,"central-post-full",now_ns(),zone,transport::ZoneRequest{session_.epoch,next_token_,now,deadline,work},-1);
        fail(); return false;
    }
    transport::ZoneRequest request{session_.epoch,next_token_++,original_sent.value_or(now),deadline,work};
    *slot=Pending{request,zone};
    const bool queued=links_[zone]->work.push(request);
    if(trace_) transport::trace(trace_,"central-enqueued",now_ns(),zone,request,queued?1:-1);
    if(!queued) { fail(AsyncTransportFault::Send,&**slot); return false; }
    return true;
}
bool AsyncCoordinatorPort::authorize_lifecycle(const LifecycleRequest& root) noexcept { return post(1,root,root.identity.expires_at_ns); }
bool AsyncCoordinatorPort::authorize_vehicle(const VehicleRequest& root) noexcept {
    // Front success precedes the Rear command. A new root must not overtake
    // that command and revoke its parent at Rear while the batch is in flight.
    if(commands_ || deferred_vehicle_count_) {
        const auto now=now_ns();
        if(failed_ || !gate_.allows(session_.epoch) || root.epoch!=session_.epoch || root.expires_at_ns<=now)return false;
        if(deferred_vehicle_count_==deferred_vehicles_.size()){fail();return false;}
        const auto deadline=now+std::min(transport::kResultBudgetNs,root.expires_at_ns-now);
        deferred_vehicles_[deferred_vehicle_count_++]={root,now,deadline};
        vehicle_sequence_=root.sequence;
        vehicle_expiry_ns_=root.expires_at_ns;
        if(trace_)transport::trace(trace_,"vehicle-authorization-deferred",now,7,
            transport::ZoneRequest{session_.epoch,0,now,deadline,root});
        return true;
    }
    if(!post(0,root,root.expires_at_ns) || !post(1,root,root.expires_at_ns))return false;
    vehicle_sequence_=root.sequence;
    vehicle_expiry_ns_=root.expires_at_ns;
    return true;
}
OperationStatus AsyncCoordinatorPort::arm_status(std::uint32_t epoch) noexcept {
    if(epoch!=session_.epoch || failed_ || !gate_.allows(epoch)) return OperationStatus::Rejected;
    if(!arm_sent_) {
        arm_sent_=true;
        const auto now=now_ns();
        if(now>std::numeric_limits<std::uint64_t>::max()-transport::kResultBudgetNs ||
            !post(0,transport::Arm{},now+transport::kResultBudgetNs) || !post(1,transport::Arm{},now+transport::kResultBudgetNs)) return OperationStatus::Rejected;
    }
    return armed_[0] && armed_[1]?OperationStatus::Accepted:OperationStatus::Pending;
}
void AsyncCoordinatorPort::observe_permission(const PermissionSupport& support,const can::BmsMessage& message) noexcept {
    const auto* grant=std::get_if<can::BmsDriveGrant>(&message.content);
    if(!trace_ || !grant || grant->permission!=can::BmsDrivePermission::AllowNormal) return;
    transport::TransportTraceRow row;row.stage="permission-limit";row.time_ns=now_ns();row.epoch=message.epoch;
    row.peer=message.sequence;row.operation=-1;row.original_source_ns=support.source_ns;
    row.inner_deadline_ns=support.expiry_ns;row.payload_source_ns=message.source_time_ns;
    row.outcome=static_cast<int>(support.limit);trace_->record(row);
}
bool AsyncCoordinatorPort::deliver_power(const VehicleManagementOutput& out) noexcept {
    const auto* request=std::get_if<can::BmsPowerRequest>(&out.power_request.content);
    const auto* grant=std::get_if<can::BmsDriveGrant>(&out.drive_permission.content);
    if(!request || !grant || out.power_request.epoch!=session_.epoch || out.drive_permission.epoch!=session_.epoch) return false;
    if(trace_) {
        transport::TransportTraceRow row;row.stage="permission-issued";row.time_ns=now_ns();
        row.epoch=out.drive_permission.epoch;row.peer=out.drive_permission.sequence;row.operation=-1;
        row.original_source_ns=out.drive_permission.source_time_ns;row.inner_deadline_ns=grant->expires_at_ns;
        row.payload_source_ns=grant->input_time_ns;row.result_source_ns=grant->power_status_source_time_ns;
        row.deadline_ns=command_expiry_ns_;trace_->record(row);
    }
    if(!post(1,out,std::min(request->expires_at_ns,grant->expires_at_ns))) return false;
    issued_[issued_next_]=IssuedPermission{out.drive_permission,out.permission_parent}; issued_next_=(issued_next_+1)%issued_.size();
    return true;
}
bool AsyncCoordinatorPort::deliver_commands(const AllocatedCommands& commands) noexcept {
    if(!commands_settled() || commands.parent.epoch!=session_.epoch) {
        if(trace_) {
            const transport::ZoneRequest attempted{session_.epoch,0,now_ns(),commands.expires_at_ns,ScopedCommands{front_commands(commands)}};
            if(trace_) transport::trace(trace_,"command-submit-rejected",now_ns(),0,attempted,commands_?1:2);
            for(const auto& p:pending_)if(p && transport::operation(p->request.work)==transport::Operation::Commands)
                if(trace_) transport::trace(trace_,"command-still-pending",now_ns(),p->zone,p->request);
        }
        return false;
    }
    if(active_intervals_ && (commands.steering.sequence!=commands.brake.sequence ||
       commands.steering.sequence!=commands.drive.sequence)) return false;
    commands_=commands;
    if(!post(0,ScopedCommands{front_commands(commands)},commands.expires_at_ns)) { commands_.reset(); return false; }
    command_expiry_ns_=commands.expires_at_ns; command_source_ns_=commands.steering.source_time_ns; command_root_sequence_=commands.parent.sequence;
    command_sequence_=commands.steering.sequence;
    applied_source_ns_=0;
    return true;
}
bool AsyncCoordinatorPort::allocation_ready(const VehicleManagementOutput& out,std::uint64_t release) noexcept {
    return allocation_ready(out,release,release);
}
bool AsyncCoordinatorPort::allocation_ready(const VehicleManagementOutput& out,std::uint64_t release,std::uint64_t due_release) noexcept {
    // Keep the existing transaction trace and do not poll permission while a
    // batch is still in flight. These rows retain the real request token.
    if(!commands_settled()) {
        if(trace_) for(const auto& p:pending_) if(p && transport::operation(p->request.work)==transport::Operation::Commands)
            transport::trace(trace_,"allocation-deferred",now_ns(),p->zone,p->request);
        return false;
    }
    const auto* grant=std::get_if<can::BmsDriveGrant>(&out.drive_permission.content);
    const auto received=current_permission();
    // A grant must be new since the waiting job became due, and cover the
    // current slot plus the unchanged support budget. Crossing a nominal slot
    // while receiving a new grant does not itself invalidate that authority.
    // Codes: 0 ready,1 batch pending,2 source outside due..now/invalid releases,
    // 3 short/expired support,4 no usable matching RX,5 waiting for wheel renewal.
    const auto now=now_ns();
    const bool normal=grant && grant->permission==can::BmsDrivePermission::AllowNormal;
    int reason=!normal?0:
        (due_release>release || out.drive_permission.source_time_ns<due_release || out.drive_permission.source_time_ns>now)?2:
        (grant->expires_at_ns<=now || grant->expires_at_ns<=release || grant->expires_at_ns-release<=permission_support(renewal_))?3:
        (!received || !can::bms_permission_allows_normal(*received) || received->message.epoch!=out.drive_permission.epoch ||
         received->message.sequence!=out.drive_permission.sequence ||
         received->message.source_time_ns!=out.drive_permission.source_time_ns)?4:0;
    // Reason 8 leaves the current job pending. The coordinator continues
    // polling request and feedback loss, including on the expiry boundary.
    if(reason==0 && normal && active_intervals_ && next_controller_release_ &&
       await_active_replacement(now,command_expiry_ns_,vehicle_expiry_ns_))reason=8;
    // Only an already settled, identical root can give up this repeat.
    // Recheck the actual received grant and wheel on every subsequent poll.
    if(reason==0 && normal && active_intervals_ && remote_wheel_headroom_ && !stop_ &&
       vehicle_sequence_==command_root_sequence_) {
        if(reserve_active_allocation(now,release,next_controller_release_,command_source_ns_,
                                     command_expiry_ns_,vehicle_expiry_ns_))reason=9;
        else if(defer_active_repeat(now,release,next_controller_release_,command_source_ns_,
                                    command_expiry_ns_,vehicle_expiry_ns_))reason=10;
    }
    // Wait for a fresher wheel while the current command still covers the
    // dispatch window. A new request can extend an older root even on the
    // same wheel. The allocator derives its expiry from all original inputs.
    if(reason==0 && normal && remote_wheel_headroom_ &&
       (!command_expiry_ns_ || (command_expiry_ns_>now && command_expiry_ns_-now>5000000))) {
        if (!align_wheel_) {
            if (!remote_inputs_ready(due_release,now)) reason=5;
        } else {
            const auto drive = drive_.current_sample(now);
            const auto wheel = drive && drive->wheel_speed ? drive->wheel_speed->source_time_ns : 0;
            const bool recent = wheel && wheel <= now && now-wheel <= allocation_period(renewal_);
            if (!command_expiry_ns_) {
                if (!recent || wheel < due_release) reason=5;
                else if (!controller_start_ready(due_release, now, wheel, received->message.source_time_ns)) reason=7;
            } else if (!recent && !(next_controller_release_ &&
                        wheel_covers_allocation(wheel, feedback::FeedbackTiming{}.actual_source_age_ns+1,
                            release, now, command_expiry_ns_, grant->expires_at_ns, vehicle_expiry_ns_))) {
                reason=5;
            }
        }
    }
    // Keep a due allocator pending when the scheduled controller is about to
    // replace its root. Never extend the command already held by the Zones.
    if(reason==0 && normal && remote_wheel_headroom_ && next_controller_release_ &&
       (next_controller_release_<=now || next_controller_release_-now<=(align_wheel_ ? host_controller_phase_ns : 2000000)) &&
       command_expiry_ns_>std::max(now,next_controller_release_) &&
       command_expiry_ns_-std::max(now,next_controller_release_)>5000000)reason=6;
    constexpr std::uint64_t dispatch_reserve_ns=2000000;
    constexpr auto wheel_lifetime=feedback::FeedbackTiming{}.actual_source_age_ns+1;
    if(reason==0 && normal && wait_for_wheel_renewal_ && command_expiry_ns_>now &&
       command_expiry_ns_-now>dispatch_reserve_ns && command_expiry_ns_>=wheel_lifetime) {
        // The previous batch settled. Avoid consuming a due slot on a wheel
        // sample that cannot extend its authority. The next service rechecks
        // the original grant and observations. No deadline or output is renewed
        // while waiting, and the transport keeps its dispatch reserve.
        const auto actual=drive_.current_sample(now);
        if(actual && actual->wheel_speed &&
           actual->wheel_speed->source_time_ns<=command_expiry_ns_-wheel_lifetime)reason=5;
    }
    if(trace_ && (release!=traced_release_ || reason!=traced_readiness_ || out.drive_permission.sequence!=traced_permission_)) {
        transport::TransportTraceRow row;
        // Record the instant used by the predicate. A second clock read
        // can cross the Controller boundary even when the check did not.
        row.stage="allocation-readiness";row.time_ns=now;row.epoch=out.drive_permission.epoch;
        row.peer=out.drive_permission.sequence;row.operation=-1;row.sent_ns=release;row.result_source_ns=due_release;
        row.original_source_ns=out.drive_permission.source_time_ns;
        row.inner_deadline_ns=grant?grant->expires_at_ns:0;
        row.payload_source_ns=command_source_ns_;row.deadline_ns=command_expiry_ns_;row.outcome=reason;
        trace_->record(row);
        if(remote_wheel_headroom_) {
            const auto& accepted=drive_.last_accepted();
            row.stage="allocation-wheel";
            row.original_source_ns=accepted && accepted->message.wheel_speed ? accepted->message.wheel_speed->source_time_ns : 0;
            row.token=accepted ? accepted->received_time_ns : 0;
            row.inner_deadline_ns=next_controller_release_;
            row.payload_source_ns=vehicle_expiry_ns_;
            trace_->record(row);
        }
        traced_release_=release;traced_readiness_=reason;traced_permission_=out.drive_permission.sequence;
    }
    return reason==0;
}
OperationStatus AsyncCoordinatorPort::stop_status(const NormalStopPlan& plan) noexcept {
    if(failed_ || !gate_.allows(session_.epoch)) return OperationStatus::Rejected;
    // Once the first StopLease has been sent, its results and renewals have
    // their own deadlines. Never require a driving receipt from a stopped Leaf.
    if(active_intervals_ && !stop_) {
        const auto now=now_ns();
        if(now>=plan.lease.expires_at_ns || now>=command_expiry_ns_) return OperationStatus::Rejected;
        if(!commands_settled() || !command_source_ns_ || applied_source_ns_!=command_source_ns_)
            return OperationStatus::Pending;
    }
    if(!stop_ || !same_stop_lease(*stop_,plan.lease)) {
        if(stop_ && (!stopped_[0] || !stopped_[1])) return OperationStatus::Rejected;
        stop_=plan.lease; stopped_={};
        if(!post(0,plan,plan.lease.expires_at_ns) || !post(1,plan,plan.lease.expires_at_ns)) return OperationStatus::Rejected;
    }
    return stopped_[0] && stopped_[1]?OperationStatus::Accepted:OperationStatus::Pending;
}
void AsyncCoordinatorPort::result(std::size_t zone,const transport::TxResult& r) {
    auto slot=std::find_if(pending_.begin(),pending_.end(),[&](const auto& p) { return p && p->request.epoch==r.epoch && p->request.token==r.token; });
    if(slot==pending_.end()) return; // duplicate/old result cannot complete a new operation
    const auto p=**slot; const auto now=now_ns();
    if(trace_) transport::trace(trace_,"central-result-received",now,zone,p.request,r.accepted?1:-1,r.source_ns);
    if(zone!=p.zone || r.operation!=transport::operation(p.request.work) || r.source_ns<p.request.sent_ns || r.source_ns>now || now>=p.request.deadline_ns || !r.accepted) {
        if(!failed_) failed_operation_=static_cast<int>(r.operation);
        if(trace_) transport::trace(trace_,"central-result-rejected",now_ns(),zone,p.request,-1,r.source_ns);
        fail(now>=p.request.deadline_ns?AsyncTransportFault::ResultLate:!r.accepted?AsyncTransportFault::ResultRejected:AsyncTransportFault::ResultMismatch,&p); return;
    }
    if(trace_) transport::trace(trace_,"central-result-accepted",now_ns(),zone,p.request,1,r.source_ns);
    slot->reset();
    if(r.operation==transport::Operation::Arm) armed_[zone]=true;
    if(r.operation==transport::Operation::Stop) stopped_[zone]=true;
    if(r.operation==transport::Operation::Power && (r.frames<2 || r.frames>3)) { fail(AsyncTransportFault::FrameCount,&p); return; }
    if(r.operation==transport::Operation::Commands) {
        if(!commands_ || r.frames!=(zone==0?2U:1U)) { fail(AsyncTransportFault::FrameCount,&p); return; }
        if(zone==0) {
            if(!post(1,ScopedCommands{rear_commands(*commands_)},commands_->expires_at_ns)) fail();
        } else { commands_.reset(); ++completed_batches_; }
    }
}
std::optional<can::BmsCurrentSample> AsyncCoordinatorPort::current_permission() noexcept { return permission_.current_sample(now_ns()); }
std::optional<can::BmsParentContext> AsyncCoordinatorPort::received_permission_parent() noexcept {
    const auto sample=current_permission(); if(!sample) return std::nullopt;
    for(const auto& e:issued_) if(e && e->message.epoch==sample->message.epoch && e->message.sequence==sample->message.sequence &&
        e->message.source_time_ns==sample->message.source_time_ns) return e->parent;
    return std::nullopt;
}
void AsyncCoordinatorPort::receive(std::size_t zone,const transport::Feedback& f) {
    const auto now=now_ns();
    if(const auto* s=std::get_if<can::SteeringFrame>(&f)) { if(zone==0) steering_.receive(*s,now); }
    else if(const auto* b=std::get_if<can::BrakeFrame>(&f)) { if(zone==0) brake_.receive(*b,now); }
    else if(const auto* d=std::get_if<can::DriveFrame>(&f)) { if(zone==1) drive_.receive(*d,now); }
    else if(const auto* h=std::get_if<zone::ZoneHealthSnapshot>(&f)) {
        if(zone==0) front_.receive(*h,now); else rear_.receive(*h,now);
    } else if(const auto* b=std::get_if<can::BmsFrame>(&f); b && zone==1) {
        const auto m=can::decode_bms_frame(*b); if(!m) return;
        if(m->kind==can::BmsFrameKind::PowerStatus) {
            const auto received=status_.receive(*b,now);
            if(trace_ && received.decision==can::ActuatorReceiveDecision::Accepted) {
                const auto& power=std::get<can::BmsPowerStatus>(m->content);
                transport::TransportTraceRow row;
                row.stage="power-status-received";row.time_ns=now;row.epoch=m->epoch;row.peer=m->sequence;
                row.original_source_ns=m->source_time_ns;row.payload_source_ns=power.accepted_request_source_time_ns;
                row.result_source_ns=power.input_time_ns;row.token=m->causal_sequence;row.outcome=1;
                trace_->record(row);
            }
        }
        if(m->kind==can::BmsFrameKind::PowerLimits) limits_.receive(*b,now);
        if(m->kind==can::BmsFrameKind::DrivePermission) {
            const can::BmsParentContext* parent=nullptr;
            for(const auto& e:issued_) if(e && e->message.epoch==m->epoch && e->message.sequence==m->sequence &&
                e->message.source_time_ns==m->source_time_ns && e->parent) { parent=&*e->parent; break; }
            permission_.receive(*b,now,parent);
        }
    }
}
void AsyncCoordinatorPort::service() {
    const auto now=now_ns(); if(now<observed_) { fail(AsyncTransportFault::Clock); return; } observed_=now;
    for(std::size_t z=0;z<links_.size();++z) {
        if(links_[z]->failed()) fail(AsyncTransportFault::Continuity);
        for(std::size_t i=0;i<transport::kBudget;++i) { const auto r=links_[z]->results.pop(); if(!r) break; result(z,*r); }
        for(std::size_t i=0;i<transport::kBudget;++i) { const auto f=links_[z]->feedback.pop(); if(!f) break; receive(z,*f); }
    }
    for(const auto& p:pending_) if(p && now_ns()>=p->request.deadline_ns) { if(!failed_) failed_operation_=static_cast<int>(transport::operation(p->request.work)); if(trace_ && !failed_) transport::trace(trace_,"central-result-timeout",now_ns(),p->zone,p->request,-1); fail(AsyncTransportFault::ResultTimeout,&*p); }
    // The original queue-entry time/result budget survives staging. Tokens are
    // assigned only at actual enqueue, preserving each peer's monotonic order.
    for(std::size_t i=0;i<deferred_vehicle_count_;++i) {
        const auto& root=deferred_vehicles_[i];
        if(now_ns()>=root.deadline_ns && !failed_) {
            if(trace_)transport::trace(trace_,"vehicle-authorization-expired",now_ns(),7,
                transport::ZoneRequest{session_.epoch,0,root.sent_ns,root.deadline_ns,root.root},-1);
            fail();
        }
    }
    if(!failed_ && !commands_) {
        for(std::size_t i=0;i<deferred_vehicle_count_;++i) {
            const auto& root=deferred_vehicles_[i];
            if(!post(0,root.root,root.deadline_ns,root.sent_ns) || !post(1,root.root,root.deadline_ns,root.sent_ns)){fail();break;}
        }
        if(!failed_)deferred_vehicle_count_=0;
    }
}
NormalDriveReadinessInputs AsyncCoordinatorPort::feedback() {
    // Consume this owner's bounded ingress before capturing VM/allocation
    // inputs. Servicing only in healthy() inside tick() leaves the already
    // copied snapshot one iteration behind, potentially a whole VM period.
    service();
    const auto now=now_ns(); NormalDriveReadinessInputs in; in.epoch=session_.epoch; in.session_enable_ns=session_.enable_ns;
    in.front={front_.current_sample(now),steering_.current_sample(now),brake_.current_sample(now)};
    in.rear={rear_.current_sample(now),drive_.current_sample(now),status_.current_sample(now),limits_.current_sample(now)};
    return in;
}
bool AsyncCoordinatorPort::healthy(std::uint32_t epoch) noexcept {
    service(); return epoch==session_.epoch && !failed_ && gate_.allows(epoch);
}
}  // namespace stratadrive::central
