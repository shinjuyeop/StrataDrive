#include "plan_supervisor.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

namespace stratadrive::central {

bool PlanSupervisor::admit(std::uint64_t release,std::uint64_t now,
        std::optional<ValidatedPlan> classical,std::optional<ValidatedPlan> learned) noexcept {
    if(authority_==PlanAuthority::Protection)return false;
    // If a proposed observation failed feature validation, the same slot
    // must still be admitted as a real Classical fallback.
    const bool retry=release==last_check_ && last_check_!=release_ && !learned;
    const auto interval=retry?period_:(release>last_check_?release-last_check_:0);
    const bool release_order=minimum_interval_ns_?interval>=minimum_interval_ns_:
        interval && interval%period_==0 && (allow_release_gaps_ || interval==period_);
    const auto age=now>=release?now-release:kPlanSlotNs+1;
    const bool live=minimum_interval_ns_ || period_==kInterleavedPeriodNs;
    if(!release || (live?age>kPlanSlotNs:age!=kPlanSlotNs) ||
       (release_ && !release_order)) {
        protect(PlanReason::Deadline);return false;
    }
    const auto on_time=[&](const auto& plan,PlannerKind kind) {
        return plan && plan->candidate().kind==kind && plan->candidate().release_ns==release &&
            plan->candidate().expires_ns>now && plan->candidate().expires_ns-now>=kPlanSlotNs;
    };
    // Recovery still spans 100 ms and includes three successful checks
    // of the selected history. A missing phase or fallback restarts it.
    if(release_ && interval!=period_)consecutive_=0;
    previous_classical_.reset();
    if(period_==kInterleavedPeriodNs && authority_==PlanAuthority::Classical &&
       last_check_==release_ && interval==period_)
        previous_classical_=std::move(classical_);
    last_check_=release_=release;
    monitored_pose_={};
    classical_=on_time(classical,PlannerKind::Classical)?std::move(classical):std::nullopt;
    learned_=on_time(learned,PlannerKind::Learned)?std::move(learned):std::nullopt;
    consecutive_=learned_?std::min(consecutive_+1,recovery_slots_):0;
    return true;
}

// A history sample can omit inference only while a real Controller request
// and an independently checked plan both have handover margin.
// This advances the observation grid only. No new admission or lease.
bool PlanSupervisor::monitor(std::uint64_t release,const PlanningInput& in,
        const MetricWorldModel& world,std::uint64_t last_offer_expiry,
        std::uint64_t sequence,std::uint64_t model,std::uint64_t request_expiry,bool repeated_sample,
        std::uint64_t dispatched_classical) noexcept {
    if(period_!=kInterleavedPeriodNs || !sequence || release<=last_check_ || release-last_check_!=period_ ||
       in.now_ns<release || in.now_ns-release>kPlanSlotNs)return false;
    // During recovery a duplicate is only a missing observation.
    const bool recovering=authority_==PlanAuthority::Classical;
    if(recovering) {
        if(!repeated_sample || model || !consecutive_ || !classical_ || last_check_!=release_)return false;
    } else if(authority_!=PlanAuthority::Learned || !model || !learned_)return false;
    const auto& plan=recovering?*classical_:*learned_;
    const auto& p=plan.candidate();
    if(recovering && (!same_stamp(in.pose.stamp,p.anchor) ||
                      in.pose.state!=p.anchor_state || request_expiry>p.expires_ns))return false;
    if(recovering && sequence!=p.sequence) {
        // The Controller can have consumed the preceding plan just before
        // dispatch. Verify both original plans. Neither acquires a new lease.
        if(!previous_classical_ || dispatched_classical!=p.sequence)return false;
        const auto& old=previous_classical_->candidate();
        if(old.sequence!=sequence || p.sequence!=sequence+1 || old.model_revision || old.normal_stop ||
           old.release_ns+period_!=p.release_ns || old.expires_ns!=p.expires_ns ||
           !same_stamp(old.capture,p.capture) || old.target_speed_mps!=p.target_speed_mps ||
           p.target_speed_mps<=0 || old.anchor.frame>=p.anchor.frame ||
           old.anchor.source_ns>=p.anchor.source_ns || old.force_source_ns>p.force_source_ns ||
           previous_classical_->limits().deceleration_mps2!=plan.limits().deceleration_mps2 ||
           check(*previous_classical_,in,world)!=PlanReason::None ||
           !previous_classical_->has_pursuit_goal(in.pose))return false;
    }
    const auto until=std::min(request_expiry,p.expires_ns);
    if(sequence>p.sequence || model!=p.model_revision || p.expires_ns!=last_offer_expiry ||
       p.normal_stop || !same_stamp(p.capture,in.scene.capture) ||
       until<=in.now_ns || until-in.now_ns<=2*kPlanSlotNs)return false;
    // If the next refresh sees the same pose, it will need three slots
    // of reserve. Do not count on a future Controller request arriving.
    // Use this fresh input for normal admission while it is still available.
    if(!recovering && !repeated_sample && release-release_==2*kPlanSlotNs &&
       p.expires_ns<in.scene.expires_ns && until-in.now_ns<=4*kPlanSlotNs)return false;
    // A duplicate cannot produce the scheduled refresh. Only the first
    // refresh slot may stay empty, with the exact plan already in use and
    // a full extra slot beyond the usual two-slot handover reserve.
    if(release-release_>=3*kPlanSlotNs && p.expires_ns<in.scene.expires_ns) {
        if(!repeated_sample || release-release_!=3*kPlanSlotNs || sequence!=p.sequence ||
           !same_stamp(in.pose.stamp,monitored_pose_) || until-in.now_ns<=3*kPlanSlotNs)return false;
    }
    if(check(plan,in,world)!=PlanReason::None || !plan.has_pursuit_goal(in.pose))return false;
    if(recovering)consecutive_=0;
    last_check_=release;
    monitored_pose_=repeated_sample?LocalizationStamp{}:in.pose.stamp;
    return true;
}

PlanReason PlanSupervisor::check(const ValidatedPlan& plan,const PlanningInput& in,
        const MetricWorldModel& world) const noexcept {
    const auto& candidate=plan.candidate();
    if(!plan.usable(in.now_ns,in.pose,in.force))return PlanReason::Deadline;
    if(!same_pair(candidate.pair,in.scene.pair) || candidate.capture.clock!=in.scene.capture.clock ||
       candidate.capture.epoch!=in.scene.capture.epoch || candidate.calibration_revision!=in.scene.revision ||
       in.scene.capture.frame<candidate.capture.frame || in.scene.capture.source_ns<candidate.capture.source_ns ||
       ((in.scene.capture.frame==candidate.capture.frame)!=(in.scene.capture.source_ns==candidate.capture.source_ns)))
        return PlanReason::Identity;
    const auto live=route_.limits(in,world);
    if(live.reason!=PlanReason::None)return live.reason;
    // A newer scene can require a stop before the cruise plan expires.
    // Apply the stop constraint from PlanGate again at selection and allocation.
    if(live.stop && !candidate.normal_stop)return PlanReason::Shape;
    const double travelled=std::max(0.,live.progress_m-plan.limits().progress_m);
    // Full trajectory clearance belongs to the original admission. A live
    // command covers at most 30ms and is rechecked at the allocation slot.
    // The separate stopping envelope still uses the latest observed corridor.
    const double duration=std::min<std::uint64_t>(30000000,candidate.expires_ns-in.now_ns)*1e-9;
    const double motion=std::max(0.,in.pose.state[3])*duration+
        .5*live.acceleration_mps2*duration*duration;
    if(motion+1>std::min(live.clear_m,live.obstacle_gap_m)+1e-6)return PlanReason::Clearance;
    const auto& anchor=candidate.anchor_state;
    const double angle=anchor[2]-in.pose.state[2];
    const double c=std::cos(angle),s=std::sin(angle);
    const double hc=std::cos(in.pose.state[2]),hs=std::sin(in.pose.state[2]);
    const double dx=anchor[0]-in.pose.state[0],dy=anchor[1]-in.pose.state[1];
    double advance=0;
    TrajectoryPoint endpoint=candidate.trajectory.back();
    for(std::size_t i=1;i<candidate.trajectory.size();++i) {
        const auto& previous=candidate.trajectory[i-1];
        const auto& point=candidate.trajectory[i];
        const double segment=.05*(previous.v_mps+point.v_mps);
        if(advance+segment>=travelled+motion && segment>0) {
            const double portion=std::clamp((travelled+motion-advance)/segment,0.,1.);
            endpoint={previous.x_m+portion*(point.x_m-previous.x_m),
                previous.y_m+portion*(point.y_m-previous.y_m),
                previous.yaw_rad+portion*(point.yaw_rad-previous.yaw_rad),point.v_mps};
            break;
        }
        advance+=segment;
    }
    const TrajectoryPoint local{hc*dx+hs*dy+c*endpoint.x_m-s*endpoint.y_m,
        -hs*dx+hc*dy+s*endpoint.x_m+c*endpoint.y_m,angle+endpoint.yaw_rad,endpoint.v_mps};
    if(!route_.footprint_supported(in,local,1))return PlanReason::Coverage;
    if(!route_.footprint_supported(in,route_.point(in.pose,live.progress_m,live.stop_distance_m),1))
        return PlanReason::Coverage;
    if(candidate.normal_stop && !route_.footprint_supported(in,{live.stop_distance_m,0,0,0},1))
        return PlanReason::Coverage;
    return PlanReason::None;
}

const ValidatedPlan* PlanSupervisor::select(const PlanningInput& in,const MetricWorldModel& world) noexcept {
    if(authority_==PlanAuthority::Protection)return nullptr;
    // Test the current steering target before issuing another controller request.
    // The coverage proof for an already issued allocation is checked separately.
    const auto selectable=[&](const std::optional<ValidatedPlan>& p) {
        if(!p)return PlanReason::Input;
        const auto reason=check(*p,in,world);
        return reason==PlanReason::None && !p->has_pursuit_goal(in.pose)?PlanReason::Route:reason;
    };
    const auto learned_reason=selectable(learned_);
    if(learned_reason!=PlanReason::None)consecutive_=0;
    if(consecutive_>=recovery_slots_ && learned_reason==PlanReason::None) {
        authority_=PlanAuthority::Learned;reason_=PlanReason::None;return &*learned_;
    }
    const auto classical_reason=selectable(classical_);
    if(classical_reason==PlanReason::None) {
        authority_=PlanAuthority::Classical;reason_=learned_reason;return &*classical_;
    }
    protect(classical_reason);
    return nullptr;
}

void PlanSupervisor::protect(PlanReason reason) noexcept {
    if(authority_==PlanAuthority::Protection)return;
    authority_=PlanAuthority::Protection;
    reason_=reason;
    consecutive_=0;
    classical_.reset();learned_.reset();previous_classical_.reset();
}

} // namespace stratadrive::central
