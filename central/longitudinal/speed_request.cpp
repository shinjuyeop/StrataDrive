#include "speed_request.hpp"
#include "../coordinator/command_renewal.hpp"
#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace stratadrive::central {
SpeedRequest::SpeedRequest(double radius, bool antiwindup, SpeedPI::Profile profile)
    : wheel_radius_m_(radius), propulsion_antiwindup_(antiwindup), pi_(profile) {
    if(!std::isfinite(radius) || radius<=0 || radius>1) throw std::invalid_argument("wheel radius");
}
bool SpeedRequest::start_session(std::uint32_t epoch, std::uint64_t enable) noexcept {
    if (enable < enable_ns_ || (pi_.state().last_ns && enable < *pi_.state().last_ns) || !pi_.initialize(epoch)) return false;
    enable_ns_ = enable;
    sequence_ = 0;
    last_selection_ns_.reset();
    fault_ = SpeedRequestFault::None;
    observation_.reset();
    success_.reset();
    return true;
}
void SpeedRequest::fail(SpeedRequestFault fault,std::uint64_t now,const std::optional<can::DriveMessage>& input,SpeedPIReason reason) noexcept {
    if(!observation_) observation_=SpeedRequestFaultObservation{fault,reason,pi_.state().epoch,enable_ns_,now,input,pi_.state().sample};
    fault_=fault;
}
std::optional<VehicleRequest> SpeedRequest::step(std::uint64_t now, double target,
    const std::optional<can::DriveMessage>& current, bool permission,std::optional<PropulsionSelection> selection) noexcept {
    return step_sample(now, now, target, current, permission, selection);
}
std::optional<VehicleRequest> SpeedRequest::step_sample(std::uint64_t now, std::uint64_t observed, double target,
    const std::optional<can::DriveMessage>& current, bool permission,std::optional<PropulsionSelection> selection,
    bool propulsion_allowed,bool active_plan_handoff) noexcept {
    const auto fail = [this,observed,&current](SpeedRequestFault fault,SpeedPIReason reason=SpeedPIReason::Normal) -> std::optional<VehicleRequest> {
        this->fail(fault,observed,current,reason); return std::nullopt;
    };
    if (fault_ != SpeedRequestFault::None) return std::nullopt;
    if (!pi_.state().epoch || now < enable_ns_) return fail(SpeedRequestFault::Session);
    if (!permission) return fail(SpeedRequestFault::Permission);
    if (!current || current->kind != can::DriveFrameKind::Actual || current->epoch != pi_.state().epoch ||
        !current->wheel_speed || !std::isfinite(current->wheel_speed->value_rad_s) ||
        current->wheel_speed->value_rad_s < 0 || current->wheel_speed->value_rad_s > 100) return fail(SpeedRequestFault::Feedback);
    const auto source = current->wheel_speed->source_time_ns;
    if (source < enable_ns_ || source > observed || observed-source > kSourceAgeNs ||
        (pi_.state().sample && (source < pi_.state().sample->source_ns ||
         (!active_plan_handoff && source == pi_.state().sample->source_ns)))) return fail(SpeedRequestFault::Source);
    if (sequence_ > std::numeric_limits<std::uint32_t>::max()) return fail(SpeedRequestFault::Sequence);
    // Wheel acquisitions have no separate sequence on the wire. Use their
    // original timestamp as the cursor, NOT the renewed Actual envelope sequence.
    const SpeedSample sample{current->epoch, source, source, current->wheel_speed->value_rad_s*wheel_radius_m_};
    // First release has no previous allocation: conservatively freeze both
    // integration. Later feedback must refer to exactly the previous request.
    bool saturated=propulsion_antiwindup_;
    bool braking_saturated=propulsion_antiwindup_;
    if(propulsion_antiwindup_ && sequence_) {
        if(!selection || selection->epoch!=current->epoch || selection->request_sequence!=sequence_-1 ||
           selection->selection_ns<*pi_.state().last_ns || selection->selection_ns>=now ||
           now-selection->selection_ns>kSourceAgeNs ||
           (last_selection_ns_ && selection->selection_ns<=*last_selection_ns_) ||
           selection->requested_acceleration_mps2!=pi_.state().previous_mps2 ||
           !std::isfinite(selection->requested_propulsion_nm) || !std::isfinite(selection->selected_propulsion_nm) ||
           selection->requested_propulsion_nm<0 || selection->selected_propulsion_nm<0 ||
           selection->selected_propulsion_nm>selection->requested_propulsion_nm ||
           selection->limited!=(selection->requested_propulsion_nm>selection->selected_propulsion_nm) ||
           !std::isfinite(selection->requested_braking_nm) || !std::isfinite(selection->selected_braking_nm) ||
           selection->requested_braking_nm<0 || selection->selected_braking_nm<0 ||
           selection->selected_braking_nm>selection->requested_braking_nm ||
           (selection->requested_acceleration_mps2<0 && selection->requested_braking_nm==0) ||
           selection->braking_limited!=(selection->requested_braking_nm>selection->selected_braking_nm))
            return fail(SpeedRequestFault::PropulsionSelection);
        saturated=selection->limited;
        braking_saturated=selection->braking_limited;
    } else if(selection) return fail(SpeedRequestFault::PropulsionSelection);
    const auto out = pi_.step(now, target, sample, permission,saturated,braking_saturated,observed,propulsion_allowed);
    if (!out.valid) return fail(SpeedRequestFault::Controller,out.reason);
    if(selection)last_selection_ns_=selection->selection_ns;
    const auto expiry = source > std::numeric_limits<std::uint64_t>::max()-kSourceAgeNs-1 ?
        std::numeric_limits<std::uint64_t>::max() : source+kSourceAgeNs+1;
    // Conservatively root authority at the speed acquisition. Allocation and
    // Zone admission already carry this oldest dependency and bound all children.
    const VehicleRequest request{current->epoch, static_cast<std::uint32_t>(sequence_++), source, expiry,
        *out.acceleration_mps2, 0, 0, target == 0};
    success_=SpeedRequestSuccessObservation{current->epoch,enable_ns_,observed,*current,request};
    return request;
}
std::optional<DerivedVehicleRequest> SpeedRequest::step_derived(std::uint64_t now,double target,
    const std::optional<can::DriveMessage>& current,bool permission,std::optional<PropulsionSelection> selection,
    std::optional<std::uint64_t> observed_ns,bool propulsion_allowed,bool active_plan_handoff) noexcept {
    const auto previous_success=success_;
    const auto observed=observed_ns.value_or(now);
    if(observed_ns && (period_ns()!=10000000 || observed<now || observed-now>carla_late_input_wait_ns)) {
        fail(SpeedRequestFault::Source,observed,current);return std::nullopt;
    }
    auto request=step_sample(now,observed,target,current,permission,selection,propulsion_allowed,active_plan_handoff);
    if(!request)return std::nullopt;
    const auto source=request->source_time_ns;
    if(now>std::numeric_limits<std::uint64_t>::max()-kSourceAgeNs-1 ||
       source>std::numeric_limits<std::uint64_t>::max()-SpeedPI::kMaxAgeNs-1) {
        fail(SpeedRequestFault::Source,now,current);success_=previous_success;return std::nullopt;
    }
    // The 30ms current-feedback gate above remains independent of the model's
    // 60ms validity for a derived result. Both clocks survive allocation.
    const VehicleInputDependency input{source,source+SpeedPI::kMaxAgeNs+1};
    // Preserve the slot's deadline even when the actual input and issuance occur later.
    request->source_time_ns=source>now ? observed : now;
    request->expires_at_ns=std::min(now+kSourceAgeNs+1,input.expires_at_ns);
    success_->request=*request;
    return DerivedVehicleRequest{*request,input};
}
} // namespace stratadrive::central
