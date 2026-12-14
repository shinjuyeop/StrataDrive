#pragma once

#include "learned_planner.hpp"
#include "plan_supervisor.hpp"
#include <ostream>

namespace stratadrive::m7_functional {
inline void learned_trace(std::ostream& out,const central::LearnedAudit& a,
        const central::PlanSupervisor* replay_supervisor=nullptr,bool include_row=true) {
    const auto array=[&](const auto& values) {
        out<<'[';
        bool comma=false;
        for(const auto value:values){if(comma)out<<',';comma=true;out<<value;}
        out<<']';
    };
    out<<"{\"sequence\":"<<a.sequence<<",\"release_ns\":"<<a.release_ns
       <<",\"scheduled_ns\":"<<a.scheduled_ns<<",\"admission_ns\":"<<a.admission_ns
       <<",\"expires_ns\":"<<a.expires_ns<<",\"wall_ns\":"<<a.wall_ns
       <<",\"status\":"<<unsigned(a.status)<<",\"gate_reason\":"<<unsigned(a.gate_reason);
    if(a.following_wall_ns)out<<",\"following_wall_ns\":"<<*a.following_wall_ns;
    if(replay_supervisor)
        out<<",\"replay_selection\":["<<unsigned(replay_supervisor->authority())<<','
           <<unsigned(replay_supervisor->reason())<<','<<replay_supervisor->recovery_count()<<']';
    if(a.row && include_row) {
        const auto& row=*a.row;
        out<<",\"row\":{\"ego\":";array(row.ego);
        out<<",\"route\":";array(row.route);
        out<<",\"objects\":";array(row.objects);
        out<<",\"history_mask\":"<<row.history_mask<<",\"route_mask\":";array(row.route_mask);
        out<<",\"object_mask\":";array(row.object_mask);
        out<<",\"velocity_mask\":";array(row.velocity_mask);out<<'}';
    }
    if(a.raw) {out<<",\"raw\":";array(a.raw->values);}
    if(a.candidate) {
        const auto& p=*a.candidate;
        out<<",\"model_revision\":"<<p.model_revision<<",\"normal_stop\":"<<p.normal_stop
           <<",\"scene_source_ns\":"<<p.capture.source_ns<<",\"capture_frame\":"<<p.capture.frame
           <<",\"pose_source_ns\":"<<p.anchor.source_ns<<",\"force_source_ns\":"<<p.force_source_ns;
        if(a.retained_velocity)out<<",\"retained_velocity\":"<<*a.retained_velocity;
        if(a.following) {
            const auto& f=*a.following;
            out<<",\"following\":{\"pace_mps\":"<<f.pace_mps<<",\"stopping_limit_mps\":"<<f.stopping_limit_mps
               <<",\"neutral\":";
            array(std::array{f.neutral_v1_mps,f.neutral_v2_mps,f.neutral_goal_x_m,f.neutral_goal_y_m});
            out<<'}';
        }
        if(a.following || (a.retained_velocity && *a.retained_velocity<1)) {
            out<<",\"adjusted\":[";
            bool comma=false;
            for(const auto& point:p.trajectory) {
                if(comma)out<<',';
                comma=true;
                array(std::array{point.x_m,point.y_m,point.yaw_rad,point.v_mps});
            }
            out<<']';
        }
    }
    out<<'}';
}
} // namespace stratadrive::m7_functional
