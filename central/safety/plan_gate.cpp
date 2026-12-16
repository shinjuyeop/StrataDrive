#include "plan_gate.hpp"

#include <algorithm>
#include <cmath>

namespace stratadrive::central {
namespace {
constexpr double dt=.1;
double magnitude(const TrajectoryPoint& p) noexcept {return std::hypot(p.x_m,p.y_m);}
double wrap(double a) noexcept {return std::atan2(std::sin(a),std::cos(a));}
}
std::optional<ValidatedPlan> PlanGate::evaluate(const PlanCandidate& p,const PlanningInput& in,
        const MetricWorldModel& world,PlanReason& reason) noexcept {
    reason=PlanReason::Identity;
    const auto interval=p.release_ns>last_release_?p.release_ns-last_release_:0;
    const bool release_order=minimum_interval_ns_?interval>=minimum_interval_ns_:
        interval && interval%kPlannerPeriodNs==0 && (allow_missing_ || interval==kPlannerPeriodNs);
    if(p.sequence<=last_sequence_ || (last_sequence_ && !release_order) ||
       (last_sequence_ && (p.anchor.frame<=last_frame_ || p.anchor.source_ns<=last_source_ ||
            p.anchor.epoch!=scene_.epoch || p.anchor.clock!=scene_.clock ||
            !same_pair(p.pair,pair_) || p.capture.epoch!=scene_.epoch || p.capture.clock!=scene_.clock ||
            p.capture.frame<scene_.frame || p.capture.source_ns<scene_.source_ns ||
            ((p.capture.frame==scene_.frame)!=(p.capture.source_ns==scene_.source_ns)))) ||
       !same_stamp(p.anchor,in.pose.stamp) || p.anchor_state!=in.pose.state ||
       !same_stamp(p.capture,in.scene.capture) || !same_pair(p.pair,in.scene.pair) ||
       (route_.config().m14_fixture() && p.kind!=PlannerKind::Classical) ||
       p.route_revision!=route_.config().revision || p.calibration_revision!=in.scene.revision ||
       p.feature_revision!=1 ||
       (p.kind==PlannerKind::Classical?p.model_revision!=0:p.kind!=PlannerKind::Learned || !p.model_revision) ||
       p.force_sequence!=in.force.sequence || p.force_source_ns!=in.force.source_ns)return std::nullopt;
    reason=PlanReason::Deadline;
    if(p.release_ns!=in.now_ns || p.expires_ns!=std::min(p.release_ns+kPlanLifetimeNs,in.scene.expires_ns) ||
       p.expires_ns<=in.now_ns || p.expires_ns-in.now_ns<kPlanSlotNs)return std::nullopt;
    const auto limits=route_.limits(in,world);
    reason=limits.reason;
    if(reason!=PlanReason::None)return std::nullopt;

    const auto first=p.trajectory.front();
    reason=PlanReason::Shape;
    const auto speed_limit=route_.config().target_limit_mps();
    if(!std::isfinite(p.target_speed_mps) || p.target_speed_mps<0 || p.target_speed_mps>speed_limit ||
       !std::isfinite(p.risk) || p.risk<0 || p.risk>1 ||
       std::abs(p.target_speed_mps-p.trajectory[2].v_mps)>.05 || p.normal_stop!=limits.stop ||
       magnitude(first)>1e-8 || std::abs(first.yaw_rad)>1e-8 ||
       std::abs(first.v_mps-std::clamp(in.pose.state[3],0.,speed_limit))>.05)return std::nullopt;
    double advance=0;
    for(std::size_t i=0;i<p.trajectory.size();++i) {
        const auto& point=p.trajectory[i];
        reason=PlanReason::Shape;
        if(!std::isfinite(point.x_m) || !std::isfinite(point.y_m) || !std::isfinite(point.yaw_rad) ||
           !std::isfinite(point.v_mps) || point.x_m<-.01 || std::abs(point.yaw_rad)>.5 ||
           point.v_mps<0 || point.v_mps>speed_limit || (i && point.v_mps>std::max(first.v_mps,limits.speed_cap_mps)+1e-6))
            return std::nullopt;
        if(i) {
            const auto& previous=p.trajectory[i-1];
            const double ds=.5*(previous.v_mps+point.v_mps)*dt;
            advance+=ds;
            const auto expected=route_.point(in.pose,limits.progress_m,advance);
            const auto dx=point.x_m-previous.x_m,dy=point.y_m-previous.y_m;
            const double heading=wrap(point.yaw_rad-previous.yaw_rad);
            const double acceleration=(point.v_mps-previous.v_mps)/dt;
            reason=PlanReason::Dynamics;
            if(point.x_m+1e-6<previous.x_m ||
               std::abs(acceleration-std::clamp(acceleration,-limits.deceleration_mps2,
                    limits.acceleration_mps2))>1e-6 ||
               std::abs(std::hypot(dx,dy)-ds)>.012 || std::hypot(point.x_m-expected.x_m,point.y_m-expected.y_m)>.085 ||
               std::abs(wrap(point.yaw_rad-expected.yaw_rad))>.05 ||
               std::abs(heading)>std::tan(.30)*ds/route_.config().wheelbase_m+.018)
                return std::nullopt;
        }
        reason=PlanReason::Clearance;
        if(advance+1>std::min(limits.clear_m,limits.obstacle_gap_m)+1e-6)return std::nullopt;
        reason=PlanReason::Coverage;
        if(!route_.footprint_supported(in,point,1))return std::nullopt;
    }
    const auto stop=route_.point(in.pose,limits.progress_m,limits.stop_distance_m);
    reason=PlanReason::Coverage;
    if(!route_.footprint_supported(in,stop,1))return std::nullopt;
    // A timed fixture stop can also start between two planning releases.
    if(p.normal_stop || route_.config().m14_fixture()) {
        // The existing straight NormalStop owns actuation. Verify its actual
        // swept direction independently of the candidate's path geometry.
        for(double fraction:{.25,.5,.75,1.}) {
            const auto distance=fraction*limits.stop_distance_m;
            const auto route_point=route_.point(in.pose,limits.progress_m,distance);
            if(std::abs(route_point.y_m)>.30 ||
               ((route_.config().curve_fixture() || route_.config().bend40()) && !route_.footprint_supported(in,route_point,1)) ||
               !route_.footprint_supported(in,{distance,0,0,0},1))return std::nullopt;
        }
    }
    last_sequence_=p.sequence;last_release_=p.release_ns;last_frame_=p.anchor.frame;
    last_source_=p.anchor.source_ns;scene_=p.capture;pair_=p.pair;
    reason=PlanReason::None;
    return ValidatedPlan{p,limits,route_.config()};
}
bool ValidatedPlan::usable(std::uint64_t now,const LocalizationSnapshot& pose,const AvailableForce& f) const noexcept {
    if(now<plan_.release_ns || now>=plan_.expires_ns || plan_.expires_ns-now<kPlanSlotNs ||
       !pose.valid_at(now) || pose.stamp.epoch!=plan_.anchor.epoch || pose.stamp.clock!=plan_.anchor.clock ||
       pose.stamp.frame<plan_.anchor.frame || pose.stamp.source_ns<plan_.anchor.source_ns ||
       f.epoch!=pose.stamp.epoch || f.source_ns>now || now>=f.expires_ns ||
       f.sequence<plan_.force_sequence || f.source_ns<plan_.force_source_ns ||
       !std::isfinite(f.propulsion_n) || !std::isfinite(f.braking_n) || !std::isfinite(f.road_load_min_n) ||
       (.9*f.braking_n+f.road_load_min_n)/mass_kg_+1e-6<limits_.deceleration_mps2)return false;
    const double age=double(now-plan_.release_ns)*1e-9;
    const double travel=std::hypot(pose.state[0]-plan_.anchor_state[0],pose.state[1]-plan_.anchor_state[1]);
    return pose.state[3]>=-.2 && pose.state[3]<=pose_limit_mps_ &&
        std::isfinite(travel) && travel<=pose_limit_mps_*age+.08 &&
        std::abs(wrap(pose.state[2]-plan_.anchor_state[2]))<=.06+.25*age;
}
double ValidatedPlan::speed_at(std::uint64_t now) const noexcept {
    if(now<plan_.release_ns || now>=plan_.expires_ns)return 0;
    const double offset=1+double(now-plan_.release_ns)/1e8;
    const auto i=static_cast<std::size_t>(offset);
    const double v=plan_.trajectory[i].v_mps+(offset-i)*
        (plan_.trajectory[i+1].v_mps-plan_.trajectory[i].v_mps);
    return std::min(v,plan_.target_speed_mps);
}
double ValidatedPlan::tracking_speed_at(std::uint64_t now,double requested_speed,
        const PlanningLimits& live) const noexcept {
    if(!std::isfinite(requested_speed) || requested_speed<0 || now<plan_.release_ns ||
       now>=plan_.expires_ns || plan_.normal_stop)return 0;
    const auto scheduled=std::min(requested_speed,speed_at(now));
    // The 0.2 s point limits the speed error to 0.30 m/s even when the
    // turn is approaching too fast. Use a half-second approved braking
    // preview, only to reduce a Classical request on this approach.
    if(plan_.route_revision==PlannerRouteConfig::kBend40Revision && plan_.kind==PlannerKind::Classical &&
       live.reason==PlanReason::None && !live.stop && limits_.speed_cap_mps<plan_.trajectory[0].v_mps) {
        constexpr std::size_t braking_knot=5;
        const auto& point=plan_.trajectory[braking_knot];
        if(magnitude(point)+1<=std::min(live.clear_m,live.obstacle_gap_m))
            return std::min(scheduled,point.v_mps);
    }
    if(plan_.kind!=PlannerKind::Classical || live.reason!=PlanReason::None || live.stop)return scheduled;
    if((limits_.obstacle || live.obstacle) &&
       !(plan_.route_revision==PlannerRouteConfig::kBend40Revision &&
         limits_.bend_cruise_clear && live.bend_cruise_clear))return scheduled;
    constexpr std::size_t cruise_knot=10; // one second of the already approved trajectory
    for(std::size_t i=1;i<=cruise_knot;++i)
        if(plan_.trajectory[i].v_mps<plan_.trajectory[i-1].v_mps)return scheduled;
    const auto& preview=plan_.trajectory[cruise_knot];
    if(magnitude(preview)+1>std::min(live.clear_m,live.obstacle_gap_m))return scheduled;
    return std::min({requested_speed,preview.v_mps,live.speed_cap_mps});
}
RoutePoint ValidatedPlan::goal_world() const noexcept {
    const auto& point=plan_.trajectory.back();
    const auto& p=plan_.anchor_state;
    const auto c=std::cos(p[2]),s=std::sin(p[2]);
    return {p[0]+c*point.x_m-s*point.y_m,p[1]+s*point.x_m+c*point.y_m};
}
bool ValidatedPlan::has_pursuit_goal(const LocalizationSnapshot& pose) const noexcept {
    if(plan_.normal_stop)return true;
    const auto goal=goal_world();
    const auto& p=pose.state;
    const double forward=std::cos(p[2])*(goal.x_m-p[0])+std::sin(p[2])*(goal.y_m-p[1]);
    return forward>PurePursuit::kMinimumGoalM && remaining_m(pose)>PurePursuit::kMinimumGoalM;
}
double ValidatedPlan::remaining_m(const LocalizationSnapshot& pose) const noexcept {
    const auto& final=plan_.trajectory.back();
    const auto travelled=std::hypot(pose.state[0]-plan_.anchor_state[0],pose.state[1]-plan_.anchor_state[1]);
    return std::max(0.,magnitude(final)-travelled);
}
} // namespace stratadrive::central
