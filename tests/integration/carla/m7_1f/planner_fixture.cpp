#include "planner_fixture.hpp"

#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
namespace stratadrive::m7_functional {

void ClassicalExecution::record_request(Time now,Time expiry,std::uint32_t sequence,bool stop) {
    const auto& p=plan->candidate();
    const auto goal=plan->goal_world();
    request=PlanRequestAudit{p.sequence,p.release_ns,p.expires_ns,p.capture.source_ns,
        p.anchor.source_ns,p.force_source_ns,now,expiry,p.model_revision,sequence,p.kind,stop,
        stop?0:plan->speed_at(now),goal.x_m,goal.y_m};
}
central::PlanReason ClassicalExecution::step_supervised(Time now,bool controller_due,bool allocating,bool stopping,
        const std::optional<central::LocalizationSnapshot>& localization,
        const std::optional<central::AvailableForce>& force_snapshot) {
    auto& path=*this;
    auto& authority=*supervisor;
    const auto* scene=path.current?&path.current->scene:nullptr;
    const auto* capture=path.current && path.current->pose?&*path.current->pose:nullptr;
    const auto* current=localization?&*localization:nullptr;
    const bool admitting=path.pending_release && now>=path.pending_release+central::kPlanSlotNs;
    const bool planning=now>=path.next_release;
    const auto* force=force_snapshot?&*force_snapshot:nullptr;
    const auto input=scene && capture && current && force?
        std::optional{central::PlanningInput{now,*current,*scene,*capture,*force}}:std::nullopt;
    const auto record=[&] {
        const auto live=authority.authority()==central::PlanAuthority::Protection && input?
            path.route.limits(*input,path.world):central::PlanningLimits{};
        path.selection=SupervisorAudit{authority.admitted_release(),now,authority.authority(),
            authority.reason(),authority.recovery_count(),path.admitted_fault,live.reason,
            live.clear_m,live.obstacle_gap_m,live.stop_distance_m};
    };
    if(planning) {
        path.next_release+=central::kPlannerPeriodNs;
        path.pending_release=now;
        ++path.sequence;
        const bool injecting=path.sequence>=40 && path.sequence<43 &&
            (path.sequence>40?path.injected!=PlannerFault::None:authority.authority()==central::PlanAuthority::Learned);
        path.injected=injecting?path.fault:PlannerFault::None;
        const bool invalid=path.injected==PlannerFault::Invalid;
        const auto test_fault=path.injected==PlannerFault::None?central::LearnedTestFault::None:
            invalid?central::LearnedTestFault::Invalid:central::LearnedTestFault::Timeout;
        path.learned->release(now,current,scene,capture,force,path.current_imu?&*path.current_imu:nullptr,test_fault);
        auto audit=std::make_shared<ClassicalAudit>();
        audit->release_ns=now;audit->pose=localization;audit->force=force_snapshot;
        if(scene)audit->scene=*scene;
        if(capture)audit->capture_pose=*capture;
        path.pending_classical.reset();
        if(input) {
            audit->candidate=path.planner.plan(*input,path.world,path.sequence,audit->limits);
            audit->reason=audit->limits.reason;
            if(audit->candidate)path.pending_classical=path.gate.evaluate(*audit->candidate,*input,path.world,audit->reason);
            for(std::size_t i=0;i<scene->count;++i)
                audit->relative[i]=path.world.relative(*scene,scene->tracks[i],*current,now,true);
        }
        path.audit=std::move(audit);
    }
    if(admitting) {
        const bool shared=path.injected==PlannerFault::SharedInput;
        path.learned->admit(now,shared?nullptr:current,scene,force);
        path.learned_audit=std::make_shared<const central::LearnedAudit>(*path.learned->audit());
        if(path.injected==PlannerFault::BothInvalid || shared)path.pending_classical.reset();
        authority.admit(path.pending_release,now,std::move(path.pending_classical),path.learned->approved());
        path.pending_release=0;
        path.admitted_fault=path.injected;
        if(shared || !input)authority.protect(central::PlanReason::Input);
        else if(const auto* plan=authority.select(*input,path.world);
                plan && (stopping || plan->candidate().normal_stop)) {
            path.plan=*plan;
            path.stop_admission_ns=now;
        }
        record();
        if(authority.authority()==central::PlanAuthority::Protection)return authority.reason();
    }
    if(controller_due && authority.admitted_release()) {
        if(!input)authority.protect(central::PlanReason::Input);
        const auto* plan=input?authority.select(*input,path.world):nullptr;
        record();
        if(!plan)return authority.reason();
        path.plan=*plan;
    } else if(allocating && path.plan) {
        const auto reason=input?authority.check(*path.plan,*input,path.world):central::PlanReason::Input;
        if(reason!=central::PlanReason::None) {
            authority.protect(reason);
            record();
            return reason;
        }
    }
    return central::PlanReason::None;
}

} // namespace stratadrive::m7_functional
#endif
