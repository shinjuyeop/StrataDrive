#pragma once

#include "functional_rig.hpp"
#include <ostream>

namespace stratadrive::m7_functional {

inline void classical_candidate_trace(std::ostream& out,const ClassicalAudit& audit) {
    const auto vector=[&](const auto& values) {
        out<<'[';
        bool comma=false;
        for(const auto value:values){if(comma)out<<',';comma=true;out<<value;}
        out<<']';
    };
    out<<",\"candidate\":";
    if(audit.candidate) {
        const auto& p=*audit.candidate;
        out<<"{\"sequence\":"<<p.sequence<<",\"expiry_ns\":"<<p.expires_ns<<",\"route_revision\":"<<p.route_revision
           <<",\"feature_revision\":"<<p.feature_revision<<",\"target_mps\":"<<p.target_speed_mps
           <<",\"risk\":"<<p.risk<<",\"normal_stop\":"<<p.normal_stop<<",\"trajectory\":[";
        bool comma=false;
        for(const auto& t:p.trajectory) {
            if(comma)out<<',';
            comma=true;
            vector(std::array<double,4>{t.x_m,t.y_m,t.yaw_rad,t.v_mps});
        }
        out<<"]}";
    } else out<<"null";
}

inline void classical_trace(std::ostream& out,const ClassicalAudit& audit) {
    const auto vector=[&](const auto& values) {
        out<<'[';
        bool comma=false;
        for(const auto value:values){if(comma)out<<',';comma=true;out<<value;}
        out<<']';
    };
    const auto stamp=[&](const auto& s) {
        out<<'['<<s.epoch<<','<<s.clock<<','<<s.frame<<','<<s.source_ns<<']';
    };
    const auto pose=[&](const auto& p) {
        if(!p){out<<"null";return;}
        out<<"{\"stamp\":";stamp(p->stamp);
        out<<",\"status\":"<<unsigned(p->status)<<",\"reason\":"<<unsigned(p->reason)
           <<",\"sources\":["<<p->imu_ns<<','<<p->gnss_ns<<','<<p->wheel_ns<<"],\"state\":";
        vector(p->state);
        out<<",\"yaw_rate\":"<<p->yaw_rate_rad_s<<",\"covariance\":[";
        for(std::size_t i=0;i<p->covariance.size();++i){if(i)out<<',';vector(p->covariance[i]);}
        out<<"]}";
    };
    const auto& limits=audit.limits;
    out<<"{\"release_ns\":"<<audit.release_ns<<",\"reason\":"<<unsigned(audit.reason)
       <<",\"limits\":["<<limits.progress_m<<','<<limits.speed_cap_mps<<','<<limits.acceleration_mps2
       <<','<<limits.deceleration_mps2<<','<<limits.clear_m<<','<<limits.obstacle_gap_m
       <<','<<limits.uncertainty_m<<','<<limits.stop_distance_m<<','<<limits.lead_speed_mps
       <<','<<limits.obstacle<<','<<limits.stop<<"],\"pose\":";
    pose(audit.pose);out<<",\"capture_pose\":";pose(audit.capture_pose);
    out<<",\"force\":";
    if(audit.force) {
        const auto& f=*audit.force;
        out<<'['<<f.epoch<<','<<f.sequence<<','<<f.source_ns<<','<<f.expires_ns<<','<<f.propulsion_n
           <<','<<f.braking_n<<','<<f.road_load_min_n<<','<<f.road_load_max_n<<','<<unsigned(f.profile)<<']';
    } else out<<"null";
    out<<",\"scene\":";
    if(audit.scene) {
        const auto& s=*audit.scene;
        const auto& c=s.corridor;
        out<<"{\"stamp\":";stamp(s.capture);
        out<<",\"pair\":["<<s.pair.episode<<','<<s.pair.ego<<','<<s.pair.rgb_sensor<<','<<s.pair.depth_sensor
           <<"],\"times\":["<<s.admitted_ns<<','<<s.expires_ns<<','<<s.rgb_received_wall_ns<<','<<s.depth_received_wall_ns
           <<"],\"revision\":"<<s.revision<<",\"status\":"<<unsigned(s.status)<<",\"reason\":"<<unsigned(s.reason)
           <<",\"corridor\":["<<unsigned(c.status)<<','<<c.near_blind_m<<','<<c.clear_to_m<<','<<c.far_limit_m
           <<','<<c.half_width_m<<','<<c.supported_ground_cells<<','<<c.total_ground_cells<<',';
        if(c.first_obstacle_m)out<<*c.first_obstacle_m;else out<<"null";
        out<<"],\"tracks\":[";
        for(std::size_t i=0;i<s.count;++i) {
            if(i)out<<',';
            const auto& t=s.tracks[i];
            const auto& r=audit.relative[i];
            out<<"{\"identity\":["<<t.track_id<<','<<t.frame<<','<<t.source_ns<<','<<t.expires_ns
               <<"],\"status\":"<<unsigned(t.status)<<",\"reason\":"<<unsigned(t.reason)<<",\"class\":"<<t.class_id
               <<",\"counts\":"<<t.observations<<",\"confidence\":"<<t.confidence<<",\"box\":["
               <<t.image_box.x1<<','<<t.image_box.y1<<','<<t.image_box.x2<<','<<t.image_box.y2<<"],\"geometry\":["
               <<t.surface_world_m.x<<','<<t.surface_world_m.y<<','<<t.velocity_world_mps.x<<','<<t.velocity_world_mps.y
               <<','<<t.sigma_position_m.x<<','<<t.sigma_position_m.y<<','<<t.sigma_velocity_mps.x<<','<<t.sigma_velocity_mps.y
               <<','<<t.half_length_m<<','<<t.half_width_m<<','<<t.unknown_speed_bound_mps<<"],\"relative\":";
            if(r) {
                out<<'['<<r->surface_ego_m.x<<','<<r->surface_ego_m.y<<','<<r->sigma_position_m.x<<','
                   <<r->sigma_position_m.y<<','<<r->predicted<<',';
                if(r->velocity_relative_mps)out<<r->velocity_relative_mps->x<<','<<r->velocity_relative_mps->y;
                else out<<"null,null";
                out<<']';
            } else out<<"null";
            out<<'}';
        }
        out<<"]}";
    } else out<<"null";
    classical_candidate_trace(out,audit);
    out<<'}';
}
} // namespace stratadrive::m7_functional
