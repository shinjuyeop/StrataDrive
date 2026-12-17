#include "async_leaf_owner.hpp"

#include "multirate_fixture.hpp"

namespace stratadrive::simulation {
SessionResetEvidence reset_evidence(const OwnerSensors& s) { return {s.drive.wheel_speed,s.torque,s.power}; }
AsyncLeafOwner::Actor AsyncLeafOwner::make_actor(transport::Leaf leaf,const LeafOwnerConfig& config) {
    if((config.drive_sensor_ingress!=DriveSensorIngress::ControlTick && config.drive_sensor_ingress!=DriveSensorIngress::BeforeIo) ||
       (leaf!=transport::Leaf::Drive && (config.drive_sensor_ingress!=DriveSensorIngress::ControlTick || config.hv_dependency_age_ns)) ||
       (config.read_drive_sensors && config.drive_sensor_ingress!=DriveSensorIngress::BeforeIo))
        throw std::invalid_argument("Drive-specific leaf configuration");
    switch(leaf) {
    case transport::Leaf::Steering: { auto c=vecu::SteeringActuatorConfig{-.5,.5,-.3,.3,.1,1,50000000}; c.period_ns=1000000; return Actor{std::in_place_type<vecu::SteeringActuator>,c}; }
    case transport::Leaf::Brake: { auto c=vecu::BrakeActuatorConfig{2000000,1500000,200000,5000000,10000000,1000000,50000000}; c.period_ns=1000000; return Actor{std::in_place_type<vecu::BrakeActuator>,c}; }
    case transport::Leaf::Drive: { auto c=vecu::DriveControllerConfig{}; c.period_ns=1000000; c.hv_dependency_age_ns=config.hv_dependency_age_ns; return Actor{std::in_place_type<vecu::DriveController>,c}; }
    case transport::Leaf::Bms: return Actor{std::in_place_type<vecu::BmsController>,multirate_fixture::bms_config()};
    case transport::Leaf::Power: { auto c=vecu::PowerControllerConfig{}; c.period_ns=1000000; return Actor{std::in_place_type<vecu::PowerController>,c}; }
    case transport::Leaf::Count: break;
    }
    throw std::invalid_argument("Leaf role");
}
AsyncLeafOwner::AsyncLeafOwner(transport::Leaf leaf,transport::Clock& clock,transport::RunGate& gate,transport::LeafLink& link,
    runtime::LatestSnapshot<OwnerSensors>& sensors,runtime::LatestSnapshot<OwnerActuation>& output,BmsGateChannel& bms_gate,LeafOwnerConfig config)
    :leaf_(leaf),clock_(clock),gate_(gate),link_(link),sensors_(sensors),output_(output),bms_gate_(bms_gate),config_(config),actor_(make_actor(leaf,config)) { input_events_.reserve(config.input_event_capacity); }
session::Preparation AsyncLeafOwner::prepare(const session::Plan& plan) noexcept {
    if(plan.epoch!=quiesced_) {
        quiesced_=plan.epoch; if(epoch_!=0) protect();
        for(std::size_t i=0;i<transport::kBudget;++i) if(!link_.work.pop()) break;
    }
    if(link_.failed()) return session::Preparation::Rejected;
    const auto sensors=sensors_.read();
    const bool ready=sensors && session_reset_safe(reset_evidence(*sensors),7,now_ns());
    if(ready) prepared_epoch_=plan.epoch;
    return ready?session::Preparation::Ready:session::Preparation::Pending;
}
bool AsyncLeafOwner::set_power_release_phase(std::uint64_t phase_ns) noexcept {
    if (leaf_!=transport::Leaf::Power || epoch_ || phase_ns>=10000000ULL) return false;
    power_release_phase_=phase_ns;
    return true;
}
bool AsyncLeafOwner::initialize(const session::Plan& plan) noexcept {
    const auto sensors=sensors_.read();
    if(!sensors || link_.failed() || !session_reset_safe(reset_evidence(*sensors),7,now_ns())) return false;
    const ActuatorSession mapping{plan.epoch,7,plan.enable_ns}; bool ok=false;
    switch(leaf_) {
    case transport::Leaf::Steering: ok=std::get<vecu::SteeringActuator>(actor_).start_session(mapping,ActuatorCommandStartup::NonDriving); break;
    case transport::Leaf::Brake: ok=std::get<vecu::BrakeActuator>(actor_).start_session(mapping,ActuatorCommandStartup::NonDriving); break;
    case transport::Leaf::Drive: ok=std::get<vecu::DriveController>(actor_).start_session(mapping,ActuatorCommandStartup::NonDriving); break;
    case transport::Leaf::Bms: ok=std::get<vecu::BmsController>(actor_).start_session(plan.epoch,7,plan.enable_ns); break;
    case transport::Leaf::Power: ok=std::get<vecu::PowerController>(actor_).start_session(plan.epoch,7,plan.enable_ns); break;
    case transport::Leaf::Count: break;
    }
    if(ok) {
        if(config_.power_rejoin_open_command && leaf_==transport::Leaf::Power && epoch_ && plan.epoch>epoch_) {
            // Qualified stationary/HV-off INIT above. Apply a new open/discharge
            // command so the physical power observation can cite this session.
            OwnerActuation safe;
            safe.epoch=plan.epoch;
            safe.source_ns=now_ns();
            safe.coils=power::CoilCommand{{false,false,false},true};
            output_.publish(safe);
        }
        startup_={};startup_.epoch=plan.epoch;startup_.enable_ns=plan.enable_ns;startup_.initialized_ns=now_ns();startup_dependencies_ready_=false;
        epoch_=plan.epoch; enable_=last_body_=plan.enable_ns; started_=false;
        serviced_command_source_=serviced_sensor_source_=serviced_wheel_source_=0;
        command_expiry_ns_=command_source_ns_=0; expiry_reported_=false; prepared_epoch_=0; traced_command_.reset();
        accepted_command_.reset(); expiry_observation_.reset(); command_success_.reset();
        protection_selected_.reset(); native_input_omitted_=false;
        next_body_=enable_+(leaf_==transport::Leaf::Bms?20000000ULL:10000000ULL);
        // The remote bridge slews its grid to the accepted application enable
        // plus 0.5 ms. Schedule Power at the midpoint before the next frame.
        if(leaf_==transport::Leaf::Power && config_.power_between_remote_releases)
            next_body_+=5500000;
        else if(power_release_phase_) {
            constexpr std::uint64_t period=10000000;
            next_body_+=(*power_release_phase_+period-next_body_%period)%period;
        }
        e2e::p05_protect_init(bms_tx_.protection); e2e::p05_protect_init(power_tx_.protection);
    }
    return ok;
}
bool AsyncLeafOwner::faulted() const {
    switch(leaf_) {
    case transport::Leaf::Steering: return std::get<vecu::SteeringActuator>(actor_).fault()!=vecu::SteeringFault::None;
    case transport::Leaf::Brake: return std::get<vecu::BrakeActuator>(actor_).fault()!=vecu::BrakeFault::None;
    case transport::Leaf::Drive: return std::get<vecu::DriveController>(actor_).decision().fault!=vecu::DriveGateFault::None;
    case transport::Leaf::Bms: return std::get<vecu::BmsController>(actor_).decision().fault!=vecu::BmsControlFault::None;
    case transport::Leaf::Power: return std::get<vecu::PowerController>(actor_).output().fault!=vecu::PowerControlFault::None;
    case transport::Leaf::Count: return true;
    }
    return true;
}
int AsyncLeafOwner::fault_code() const {
    switch(leaf_) {
    case transport::Leaf::Steering: return static_cast<int>(std::get<vecu::SteeringActuator>(actor_).fault());
    case transport::Leaf::Brake: return static_cast<int>(std::get<vecu::BrakeActuator>(actor_).fault());
    case transport::Leaf::Drive: return static_cast<int>(std::get<vecu::DriveController>(actor_).decision().fault);
    case transport::Leaf::Bms: return static_cast<int>(std::get<vecu::BmsController>(actor_).decision().fault);
    case transport::Leaf::Power: return static_cast<int>(std::get<vecu::PowerController>(actor_).output().fault);
    case transport::Leaf::Count: return -1;
    }
    return -1;
}
void AsyncLeafOwner::protect() noexcept {
    if(epoch_==0) return;
    gate_.close();
    const auto now=now_ns();
    switch(leaf_) {
    case transport::Leaf::Steering: std::get<vecu::SteeringActuator>(actor_).request_local_protection(now); break;
    case transport::Leaf::Brake: std::get<vecu::BrakeActuator>(actor_).request_local_protection(now); break;
    case transport::Leaf::Drive: std::get<vecu::DriveController>(actor_).request_local_protection(now); break;
    case transport::Leaf::Bms: {
        auto& actor=std::get<vecu::BmsController>(actor_); actor.request_local_protection(now);
        bms_gate_.publish(actor.power_gate()); break;
    }
    case transport::Leaf::Power: std::get<vecu::PowerController>(actor_).request_local_protection(now); break;
    case transport::Leaf::Count: break;
    }
    output(now);
    if(faulted()) {
        link_.protection.selected.store(epoch_,std::memory_order_release);
        if(!protection_selected_) protection_selected_=now;
    }
}
void AsyncLeafOwner::publish(const transport::Feedback& f) { if(!drop_actual && !link_.reports.push(transport::LeafReport{f})) protect(); }
bool AsyncLeafOwner::expire_command(std::uint64_t now) {
    if(!command_expiry_ns_ || now<command_expiry_ns_ || expiry_reported_) return false;
    expiry_reported_=true;
    if(!expiry_observation_ && accepted_command_) expiry_observation_=transport::LeafAuthorityObservation{
        leaf_,epoch_,enable_,now,*accepted_command_,!faulted() && !link_.failed() && !link_.protection.pending(epoch_)};
    if(input_events_.size()<input_events_.capacity()) input_events_.push_back({now,"command-expired",static_cast<std::size_t>(leaf_)+2,epoch_,command_source_ns_,command_expiry_ns_,command_expiry_ns_,0});
    protect();
    return true;
}
bool AsyncLeafOwner::receive(const transport::LeafRequest& r) {
    const auto now=now_ns();
    receive_begin_=now;
    // A replacement may reach the receiver after the previous authority ended.
    if(expire_command(now) || now>=r.deadline_ns) return false;
    if(r.command && (r.command->parent.epoch!=epoch_ || r.command->oldest_input_time_ns>now || now-r.command->oldest_input_time_ns>70000000 ||
        now>=r.command->expires_at_ns || r.deadline_ns>r.command->expires_at_ns || r.command->expires_at_ns>r.command->parent.expires_at_ns)) return false;
    if(leaf_==transport::Leaf::Steering) {
        const auto* f=std::get_if<can::SteeringFrame>(&r.frame); return r.command && f && std::get<vecu::SteeringActuator>(actor_).receive(*f,now).decision==can::ActuatorReceiveDecision::Accepted;
    }
    if(leaf_==transport::Leaf::Brake) {
        const auto* f=std::get_if<can::BrakeFrame>(&r.frame); return r.command && f && std::get<vecu::BrakeActuator>(actor_).receive(*f,now).decision==can::ActuatorReceiveDecision::Accepted;
    }
    const auto* b=std::get_if<can::BmsFrame>(&r.frame);
    if(leaf_==transport::Leaf::Power) return b && std::get<vecu::PowerController>(actor_).receive(*b,now,r.parent?&*r.parent:nullptr).decision==can::ActuatorReceiveDecision::Accepted;
    if(leaf_==transport::Leaf::Drive) {
        auto& drive=std::get<vecu::DriveController>(actor_);
        if(const auto* f=std::get_if<can::DriveFrame>(&r.frame)) return r.command && drive.receive_command(*f,now).decision==can::ActuatorReceiveDecision::Accepted;
        if(!b) return false;
        const auto m=can::decode_bms_frame(*b); if(!m) return false;
        return (m->kind==can::BmsFrameKind::DriveBatteryLimits?drive.receive_limits(*b,now):
            drive.receive_permission(*b,now,r.parent?&*r.parent:nullptr)).decision==can::ActuatorReceiveDecision::Accepted;
    }
    return false;
}
void AsyncLeafOwner::handle(const transport::LeafRequest& r) {
    if(trace_) transport::trace(trace_,"leaf-received",now_ns(),leaf_==transport::Leaf::Steering || leaf_==transport::Leaf::Brake?0:1,r);
    if(r.epoch!=epoch_) {
        if(input_events_.size()<input_events_.capacity()) input_events_.push_back({now_ns(),"old-epoch-rejected",static_cast<std::size_t>(leaf_)+2,r.epoch,r.sent_ns,r.deadline_ns,0,0});
        return;
    }
    const auto now=now_ns();
    bool ok=!expire_command(now) && gate_.allows(epoch_) && !faulted() && r.sent_ns<=now && now<r.deadline_ns;
    if(ok && r.operation==transport::LeafOperation::Frame) { ok=receive(r); if(ok && r.command) ++commands_; }
    if(ok && r.command) {
        command_expiry_ns_=r.command->expires_at_ns; command_source_ns_=fault_message(r).source; expiry_reported_=false;
        accepted_command_=r;
        if(trace_ && trace_outputs_) traced_command_=r;
    }
    if(r.operation==transport::LeafOperation::Frame && input_events_.size()<input_events_.capacity()) {
        const auto m=fault_message(r);
        // Accepted command authority outlives the bounded delivery envelope.
        // Keep this event correlated with command-expired; transport events
        // separately retain the original envelope deadline.
        input_events_.push_back({now_ns(),ok?"valid-input":"input-rejected",static_cast<std::size_t>(leaf_)+2,epoch_,m.source,r.command?r.command->expires_at_ns:m.deadline,ok?receive_begin_:now,r.command?1:0});
    }
    if(ok && r.operation==transport::LeafOperation::Arm) {
        ok=!reject_arm;
        if(ok) {
            if(leaf_==transport::Leaf::Steering) ok=std::get<vecu::SteeringActuator>(actor_).arm_normal_commands(now);
            else if(leaf_==transport::Leaf::Brake) ok=std::get<vecu::BrakeActuator>(actor_).arm_normal_commands(now);
            else if(leaf_==transport::Leaf::Drive) ok=std::get<vecu::DriveController>(actor_).arm_normal_commands(now);
            else ok=false;
        }
    }
    if(ok && r.operation==transport::LeafOperation::Stop) {
        ok=r.lease.has_value();
        if(ok && leaf_==transport::Leaf::Steering) ok=std::get<vecu::SteeringActuator>(actor_).select_normal_stop(*r.lease,now);
        else if(ok && leaf_==transport::Leaf::Brake) ok=std::get<vecu::BrakeActuator>(actor_).select_normal_stop(*r.lease,now);
        else if(ok && leaf_==transport::Leaf::Drive) ok=std::get<vecu::DriveController>(actor_).select_normal_stop(*r.lease,now);
        else ok=false;
        if(ok) { command_expiry_ns_=0; output(now); } // terminal lease now owns authority
    }
    const auto completed=now_ns();
    const bool queued=link_.reports.push(transport::LeafResult{epoch_,r.token,completed,r.operation,ok});
    if(trace_) transport::trace(trace_,"leaf-completed",completed,leaf_==transport::Leaf::Steering || leaf_==transport::Leaf::Brake?0:1,r,ok?1:-1);
    if(!queued) protect();
}
void AsyncLeafOwner::output(std::uint64_t now) {
    OwnerActuation out; out.epoch=epoch_; out.source_ns=now;
    if(leaf_==transport::Leaf::Steering) out.steering=std::get<vecu::SteeringActuator>(actor_).output();
    if(leaf_==transport::Leaf::Brake) out.brake=std::get<vecu::BrakeActuator>(actor_).output();
    if(leaf_==transport::Leaf::Drive) out.drive=std::get<vecu::DriveController>(actor_).output();
    if(leaf_==transport::Leaf::Power) out.coils=std::get<vecu::PowerController>(actor_).output().coils;
    output_.publish(out);
    // Controller output publication is distinct from ingress completion and the
    // later physical model step. Preserve the command identity in this trace.
    if(trace_ && traced_command_) {
        const auto published=now_ns();
        transport::trace(trace_,"leaf-output-published",published,
            leaf_==transport::Leaf::Steering || leaf_==transport::Leaf::Brake?0:1,*traced_command_,
            gate_.allows(epoch_) && !faulted() && command_expiry_ns_ && published<command_expiry_ns_?1:-1);
    }
}
void AsyncLeafOwner::record_native_input_loss(std::uint64_t now,std::uint64_t source,std::uint64_t dependency) {
    if(native_input_omitted_==omit_native_input) return;
    native_input_omitted_=omit_native_input;
    if(input_events_.size()<input_events_.capacity()) input_events_.push_back({now,omit_native_input?"native-input-unavailable":"native-input-restored",
        static_cast<std::size_t>(leaf_)+2,epoch_,source,0,dependency,leaf_==transport::Leaf::Bms?1:2});
}
void AsyncLeafOwner::runnable(const OwnerSensors& s,std::uint64_t now) {
    if(leaf_==transport::Leaf::Steering) {
        auto& actor=std::get<vecu::SteeringActuator>(actor_); if(actor.prepare(now)) { if(const auto f=actor.complete(s.angle,now)) publish(*f); }
    } else if(leaf_==transport::Leaf::Brake) {
        auto& actor=std::get<vecu::BrakeActuator>(actor_); if(actor.prepare(now)) { if(const auto f=actor.complete(s.pressure,now)) publish(*f); }
    } else if(leaf_==transport::Leaf::Drive) {
        auto& actor=std::get<vecu::DriveController>(actor_); actor.observe_local(s.drive,now);
        if(actor.prepare(now)) { if(const auto f=actor.complete(s.torque,now)) publish(*f); }
    } else if(leaf_==transport::Leaf::Bms) {
        auto& actor=std::get<vecu::BmsController>(actor_);
        auto input=s.battery;
        // A held pre-INIT cohort is not input for the new epoch. Keep all its
        // original identities/times in the observation; present it as unavailable
        // during InitialChecks instead of withholding the BMS runnable. Once
        // the startup dependency barrier is satisfied, ordinary validation owns
        // every stale/regressed/invalid input; this is not a recovery mechanism.
        if(!startup_dependencies_ready_ && input.batch.epoch==7 &&
           (input.batch.source_time_ns<enable_ || (input.electrical && input.electrical->input_time_ns<enable_)))input.available=false;
        record_native_input_loss(now,input.electrical?input.electrical->identity.source_time_ns:0,input.electrical?input.electrical->input_time_ns:0);
        if(omit_native_input) input.electrical.reset();
        if(native_bms_trip_mask && input.electrical && input.cell_voltage && input.cell_temperature)
            inject_bms_trips(input,native_bms_trip_mask);
        if(const auto m=actor.tick(input,now)) { if(const auto f=can::encode_bms_frame(*m,bms_tx_)) publish(*f); }
        bms_gate_.publish(actor.power_gate());
    } else if(leaf_==transport::Leaf::Power) {
        auto& actor=std::get<vecu::PowerController>(actor_); const auto gate=bms_gate_.read();
        auto input=s.power;
        record_native_input_loss(now,input?input->identity.source_time_ns:0,input?input->input_time_ns:0);
        if(omit_native_input && input) input->pack_current_a.reset();
        if(input) inject_power_sensor(*input,native_power_fault);
        if(input) inject_power_lifecycle(*input,native_power_lifecycle_fault);
        if(const auto m=actor.tick(input,gate?*gate:std::nullopt,now)) { if(const auto f=can::encode_bms_frame(*m,power_tx_)) publish(*f); }
    }
    const auto completed=now_ns(); const bool late=execution_deadline_ && completed>body_deadline_;
    if(execution_deadline_ && input_events_.size()<input_events_.capacity()) input_events_.push_back({completed,"control-completed",static_cast<std::size_t>(leaf_)+2,epoch_,body_release_,body_deadline_,now,late?1:0});
    if(expire_command(completed)) return;
    if(faulted() || late) protect(); else output(now); // no late normal actuation publication
    if(!faulted() && !late && gate_.allows(epoch_) && accepted_command_ && command_expiry_ns_>completed)
        command_success_=transport::LeafAuthorityObservation{leaf_,epoch_,enable_,now,*accepted_command_,false};
}
void AsyncLeafOwner::service() noexcept {
    try { service_impl(); } catch(...) { protect(); }
}
void AsyncLeafOwner::service_impl() {
    if(epoch_==0) return;
    // Ready ACK guarantees old work is quiescent. Keep the session observer
    // running, but never advance an old actor across the agreed INIT boundary.
    if(prepared_epoch_>epoch_) return;
    std::optional<OwnerSensors> s;
    const bool early=config_.drive_sensor_ingress==DriveSensorIngress::BeforeIo;
    if(early) {
        if(config_.read_drive_sensors)
            if(auto latest=config_.read_drive_sensors()) sensors_.publish(*latest);
        s=sensors_.read();
    }
    const auto ingress_now=now_ns();
    if(early && started_ && s)
        std::get<vecu::DriveController>(actor_).observe_local(s->drive,ingress_now,s->nx_validated_ns);
    expire_command(ingress_now);
    if(link_.failed() || link_.protection.pending(epoch_)) protect();
    for(std::size_t i=0;i<transport::kBudget;++i) { const auto r=link_.work.pop(); if(!r) break; handle(*r); }
    if(!early) s=sensors_.read();
    const auto now=now_ns();
    if(expire_command(now)) return;
    const bool motion=leaf_==transport::Leaf::Steering || leaf_==transport::Leaf::Brake || leaf_==transport::Leaf::Drive;
    auto period=leaf_==transport::Leaf::Bms?20000000ULL:10000000ULL;
    if(motion && config_.motion_release==MotionRelease::Wall5ms)period=5000000;
    if(motion && config_.motion_release==MotionRelease::Wall2ms)period=2000000;
    if(now<last_body_) { protect(); return; }
    if(now<enable_+period)return;
    if(now>=next_body_ && !startup_.first_due_ns) {
        startup_.first_due_ns=now;startup_.first_due_source_ns=s?s->source_ns:0;
        startup_.first_due_power_dependency_ns=s && s->power?s->power->input_time_ns:0;
        startup_.first_due_battery_dependency_ns=s && s->battery.electrical?s->battery.electrical->input_time_ns:0;
    }
    // Observe the original startup dependency barrier at every service call.
    // Its >30ms protection threshold stays unchanged, but waiting for data must
    // not suppress ECU execution/feedback and manufacture a control tick gap.
    if(!startup_dependencies_ready_) {
        const bool pending=!s || s->source_ns<enable_ || !s->power || s->power->input_time_ns<enable_ ||
            !s->battery.electrical || s->battery.electrical->input_time_ns<enable_;
        if(pending) {
            if(!startup_.first_wait_ns) {
                startup_.first_wait_ns=now;
                startup_.first_wait_mask=(!s || s->source_ns<enable_?1U:0U)|
                    (!s || !s->power || s->power->input_time_ns<enable_?2U:0U)|
                    (!s || !s->battery.electrical || s->battery.electrical->input_time_ns<enable_?4U:0U);
            }
            startup_.last_wait_ns=now;++startup_.wait_calls;
            if(now-enable_>30000000)protect();
        } else startup_dependencies_ready_=true;
    }
    // Service a newly accepted command on an actual subsequent sensor capture.
    // The ordinary absolute grid remains active during silence and protection.
    const bool event_mode = config_.service_new_motion_command && motion;
    const auto wheel_source = leaf_ == transport::Leaf::Drive && s && s->drive.wheel_speed
        ? s->drive.wheel_speed->identity.source_time_ns : 0;
    // Precharge still needs a current, genuinely acquired wheel Actual. Before
    // the first command the controller remains in its non-driving startup state.
    const bool current_command=command_source_ns_ && now<command_expiry_ns_;
    const bool command_changed=current_command && command_source_ns_!=serviced_command_source_;
    const bool wheel_changed=wheel_source>serviced_wheel_source_ && (!command_source_ns_ || current_command);
    const bool new_input=event_mode && started_ && (command_changed || wheel_changed) &&
        s && s->source_ns>=command_source_ns_ && s->source_ns>serviced_sensor_source_ &&
        gate_.allows(epoch_) && !faulted();
    if(now < next_body_ && !new_input)return;
    if(event_mode && started_ && now-last_body_ < 1000000)return;
    if(now >= next_body_) {
        next_body_+=((now-next_body_)/period+1)*period;
        body_release_=next_body_-period;
    } else {
        body_release_=now;
    }
    if(event_mode && s) {
        serviced_sensor_source_=s->source_ns;
        serviced_wheel_source_=wheel_source;
        if(s->source_ns>=command_source_ns_)serviced_command_source_=command_source_ns_;
    }
    started_=true; last_body_=now;
    body_deadline_=body_release_+(leaf_==transport::Leaf::Bms?8000000ULL:5000000ULL);
    if(execution_deadline_ && now>=body_deadline_) {
        if(input_events_.size()<input_events_.capacity()) input_events_.push_back({now,"control-late-start",static_cast<std::size_t>(leaf_)+2,epoch_,body_release_,body_deadline_,now,1});
        protect(); return;
    }
    const bool first=!startup_.first_body_ns;
    if(first) {
        startup_.first_body_ns=now;startup_.first_body_source_ns=s?s->source_ns:0;
        startup_.first_body_power_dependency_ns=s && s->power?s->power->input_time_ns:0;
        startup_.first_body_battery_dependency_ns=s && s->battery.electrical?s->battery.electrical->input_time_ns:0;
    }
    runnable(s.value_or(OwnerSensors{}),now);
    if(first)startup_.first_body_fault=fault_code();
}
}  // namespace stratadrive::simulation
