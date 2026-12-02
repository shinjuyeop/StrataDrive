#pragma once

#include "classical_trace.hpp"
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
#include "learned_trace.hpp"
#endif

namespace stratadrive::m7_functional {

class PlanningTrace {
public:
    void write(std::ostream& out,const Report& r,bool metric_enabled) {
    if(metric_enabled) {
        out<<",\"classical_control\":["<<r.classical_control_sequence<<','
            <<r.classical_control_expiry<<','<<unsigned(r.classical_protection)<<']';
        if(r.classical && r.classical->release_ns>last_classical_audit_) {
            last_classical_audit_=r.classical->release_ns;
            out<<",\"classical\":";classical_trace(out,*r.classical);
        }
    }
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
    if(r.supervisor) {
        const auto& s=*r.supervisor;
        out<<",\"plan_supervisor\":{\"release_ns\":"<<s.release_ns<<",\"decision_ns\":"<<s.decision_ns
            <<",\"authority\":"<<unsigned(s.authority)<<",\"reason\":"<<unsigned(s.reason)
            <<",\"recovery\":"<<s.recovery<<",\"injected\":"<<unsigned(s.injected)
            <<",\"live_reason\":"<<unsigned(s.live_reason)<<",\"clear_m\":"<<s.clear_m
            <<",\"obstacle_gap_m\":"<<s.obstacle_gap_m<<",\"stop_distance_m\":"<<s.stop_distance_m<<'}';
    }
    if(r.plan_request) {
        const auto& p=*r.plan_request;
        out<<",\"plan_request\":{\"plan_sequence\":"<<p.plan_sequence<<",\"release_ns\":"<<p.plan_release_ns
            <<",\"plan_expiry_ns\":"<<p.plan_expiry_ns<<",\"scene_source_ns\":"<<p.scene_source_ns
            <<",\"pose_source_ns\":"<<p.pose_source_ns<<",\"force_source_ns\":"<<p.force_source_ns
            <<",\"request_ns\":"<<p.request_ns<<",\"request_expiry_ns\":"<<p.request_expiry_ns
            <<",\"model_revision\":"<<p.model_revision<<",\"request_sequence\":"<<p.request_sequence
            <<",\"kind\":"<<unsigned(p.kind)<<",\"stop\":"<<p.stop
            <<",\"target_mps\":"<<p.target_mps<<",\"goal\":["<<p.goal_x<<','<<p.goal_y<<"]}";
    }
    if(r.learned && r.learned->sequence>last_learned_audit_) {
        last_learned_audit_=r.learned->sequence;
        out<<",\"learned_shadow\":";learned_trace(out,*r.learned);
    }
    if(r.discarded_learned && r.discarded_learned->sequence>last_discarded_learned_) {
        const auto& item=*r.discarded_learned;
        last_discarded_learned_=item.sequence;
        out<<",\"learned_discarded_completion\":{\"sequence\":"<<item.sequence
            <<",\"wall_ns\":"<<item.wall_ns<<",\"enqueue_to_finish_ns\":"<<item.enqueue_to_finish_ns
            <<",\"inference_status\":"<<unsigned(item.inference_status)<<'}';
    }
#endif
    }

private:
    Time last_classical_audit_=0;
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
    Time last_learned_audit_=0,last_discarded_learned_=0;
#endif
};

} // namespace stratadrive::m7_functional
