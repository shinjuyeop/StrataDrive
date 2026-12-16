#include "pure_pursuit.hpp"
#include "../coordinator/command_renewal.hpp"
#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

namespace stratadrive::central {
namespace {
constexpr double pi=3.14159265358979323846;
double wrap(double angle) {return std::atan2(std::sin(angle),std::cos(angle));}
}
PurePursuit::PurePursuit(std::vector<RoutePoint> route,double wheelbase,Profile profile)
    :route_(std::move(route)),wheelbase_(wheelbase),period_ns_(profile==Profile::CarlaWall100Hz ? 10000000 : 20000000),
     max_speed_mps_((profile==Profile::CarlaFlat60?60.:40.)/3.6),flat_stop_preview_(profile==Profile::CarlaFlat60) {
    if(route_.size()<2 || route_.size()>2001 || !std::isfinite(wheelbase) || wheelbase<1 || wheelbase>5)
        throw std::invalid_argument("route geometry");
    distance_.reserve(route_.size());distance_.push_back(0);
    for(std::size_t i=0;i<route_.size();++i) {
        const auto& p=route_[i];
        if(!std::isfinite(p.x_m) || !std::isfinite(p.y_m) || std::abs(p.x_m)>1e6 || std::abs(p.y_m)>1e6)
            throw std::invalid_argument("route coordinate");
        if(!i)continue;
        const auto& a=route_[i-1];const double d=std::hypot(p.x_m-a.x_m,p.y_m-a.y_m);
        if(d<.05 || d>5)throw std::invalid_argument("route spacing");
        distance_.push_back(distance_.back()+d);
    }
}
bool PurePursuit::start_session(std::uint32_t epoch,std::uint64_t enable) {
    if(epoch<=epoch_ || enable<enable_ || (last_ns_ && enable<*last_ns_))return false;
    epoch_=epoch;enable_=enable;last_ns_.reset();last_pose_.reset();progress_=angle_=0;fault_=false;return true;
}
bool PurePursuit::hold_release(std::uint64_t now) {
    if (period_ns_ != 10000000 || fault_ || !last_ns_ || now <= *last_ns_ || now-*last_ns_ != period_ns_)
        return false;
    last_ns_ = now;
    return true;
}
std::optional<PursuitOutput> PurePursuit::step(std::uint64_t now,const RoutePose& p,double speed,double max_lookahead,
        std::optional<RoutePoint> approved_goal,std::optional<std::uint64_t> observed_ns,bool active_plan_handoff) {
    const auto fail=[&]() -> std::optional<PursuitOutput> {fault_=true;return std::nullopt;};
    const auto observed=observed_ns.value_or(now);
    const bool same_pose=active_plan_handoff && last_pose_ && p.sequence==last_pose_->sequence &&
        p.source_ns==last_pose_->source_ns && p.x_m==last_pose_->x_m && p.y_m==last_pose_->y_m && p.yaw_rad==last_pose_->yaw_rad;
    if(fault_ || !epoch_ || p.epoch!=epoch_ || now<enable_ ||
       (observed_ns && (period_ns_!=10000000 || observed<now || observed-now>carla_late_input_wait_ns)) ||
       (last_ns_ && (now<*last_ns_ || now-*last_ns_!=period_ns_)) ||
       p.source_ns<enable_ || p.source_ns>observed || observed-p.source_ns>30000000 ||
       (last_pose_ && !same_pose && (p.sequence<=last_pose_->sequence || p.source_ns<=last_pose_->source_ns)) ||
       !std::isfinite(p.x_m) || !std::isfinite(p.y_m) || !std::isfinite(p.yaw_rad) || std::abs(p.yaw_rad)>pi ||
       !std::isfinite(speed) || speed<0 || speed>max_speed_mps_)return fail();
    double best=std::numeric_limits<double>::infinity(),s=0,cross=0,heading=0;
    for(std::size_t i=0;i+1<route_.size();++i) {
        if(distance_[i+1]<progress_-2 || distance_[i]>progress_+20)continue;
        const auto& a=route_[i];const auto& b=route_[i+1];
        const double dx=b.x_m-a.x_m,dy=b.y_m-a.y_m,len=distance_[i+1]-distance_[i];
        const double u=std::clamp(((p.x_m-a.x_m)*dx+(p.y_m-a.y_m)*dy)/(len*len),0.,1.);
        const double ex=p.x_m-a.x_m-u*dx,ey=p.y_m-a.y_m-u*dy,d=std::hypot(ex,ey);
        if(d<best) {best=d;s=distance_[i]+u*len;cross=(dx*ey-dy*ex)/len;heading=wrap(p.yaw_rad-std::atan2(dy,dx));}
    }
    if(!std::isfinite(best) || best>1.5 || std::abs(heading)>.5 || s<progress_-.5 ||
       (!last_pose_ && (s>2 || best>.3 || std::abs(heading)>3*pi/180)))return fail();
    if(!(max_lookahead>kMinimumGoalM))return fail();
    const double lookahead=std::min(max_lookahead,std::max(4.,1.2*speed)),goal=std::min(distance_.back(),s+lookahead);
    const auto it=std::lower_bound(distance_.begin()+1,distance_.end(),goal);
    const auto i=static_cast<std::size_t>(it-distance_.begin()-1);
    const auto& a=route_[i];const auto& b=route_[i+1];
    const double u=(goal-distance_[i])/(distance_[i+1]-distance_[i]);
    const auto selected_goal=approved_goal.value_or(RoutePoint{a.x_m+u*(b.x_m-a.x_m),a.y_m+u*(b.y_m-a.y_m)});
    const double dx=selected_goal.x_m-p.x_m,dy=selected_goal.y_m-p.y_m;
    if(!std::isfinite(dx) || !std::isfinite(dy))return fail();
    const double local_x=std::cos(p.yaw_rad)*dx+std::sin(p.yaw_rad)*dy;
    const double local_y=-std::sin(p.yaw_rad)*dx+std::cos(p.yaw_rad)*dy;
    if(local_x<=kMinimumGoalM || dx*dx+dy*dy<kMinimumGoalM*kMinimumGoalM)return fail();
    const double wanted=std::atan(wheelbase_*2*local_y/(dx*dx+dy*dy));
    double limit=.3;
    if(flat_stop_preview_) {
        // A local fault holds the physical angle. On the isolated straight,
        // reserve 0.10 m of the 0.30 m budget for entry pose and dynamics.
        // The displacement from the tangent is at most |curvature| * d^2 / 2.
        constexpr double reaction_s=.25,deceleration_mps2=1.5,turn_budget_m=.20;
        const double d=reaction_s*speed+speed*speed/(2*deceleration_mps2);
        limit=std::min(limit,std::atan2(2*wheelbase_*turn_budget_m,d*d));
    }
    const double bounded=std::clamp(wanted,-limit,limit);
    const double max_step=static_cast<double>(period_ns_)*1e-9; // 1 rad/s
    const double selected=std::clamp(bounded,angle_-max_step,angle_+max_step);
    angle_=selected;progress_=std::max(progress_,s);last_pose_=p;last_ns_=now;
    return PursuitOutput{std::tan(selected)/wheelbase_,s,cross,heading,lookahead,p.source_ns,selected!=wanted};
}
} // namespace stratadrive::central
