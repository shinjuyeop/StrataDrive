#include "classical_planner.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <utility>

namespace stratadrive::central {
namespace {
constexpr double kStep=.1,kNormalDeceleration=1.,kNormalReserve=1.,kReaction=.25;
constexpr double kCurveAcceleration=.75,kForwardAcceleration=.65;

double wrap(double yaw) noexcept {return std::atan2(std::sin(yaw),std::cos(yaw));}
MetricPoint rotate(double x,double y,double yaw) noexcept {
    return {std::cos(yaw)*x-std::sin(yaw)*y,std::sin(yaw)*x+std::cos(yaw)*y};
}
double seconds(std::uint64_t ns) noexcept {return static_cast<double>(ns)*1e-9;}
bool finite_pose(const LocalizationSnapshot& pose) noexcept {
    return std::all_of(pose.state.begin(),pose.state.end(),[](double x){return std::isfinite(x);}) &&
        std::isfinite(pose.covariance[1][1]) && pose.covariance[1][1]>=0 &&
        std::isfinite(pose.covariance[2][2]) && pose.covariance[2][2]>=0 &&
        std::isfinite(pose.covariance[0][0]) && pose.covariance[0][0]>=0;
}
}
bool same_stamp(const LocalizationStamp& a,const LocalizationStamp& b) noexcept {
    return a.epoch==b.epoch && a.clock==b.clock && a.frame==b.frame && a.source_ns==b.source_ns;
}
bool same_pair(const MetricPairIdentity& a,const MetricPairIdentity& b) noexcept {
    return a.episode==b.episode && a.ego==b.ego && a.rgb_sensor==b.rgb_sensor && a.depth_sensor==b.depth_sensor;
}
PlanningRoute::PlanningRoute(std::vector<RoutePoint> points,PlannerRouteConfig config):
    points_(std::move(points)),config_(config) {
    const PurePursuit verified(points_,config_.wheelbase_m);
    if(!(config_.speed_cap_mps>0 && config_.speed_cap_mps<=config_.target_limit_mps() &&
        (!config_.m14_fixture() || (config_.speed_cap_mps==config_.target_limit_mps() &&
         config_.closed_fixture_near_field && config_.mass_kg==1696)) && config_.mass_kg>=500 &&
        config_.front_m>0 && config_.rear_m>0 && config_.half_width_m>0 && config_.revision))
        throw std::invalid_argument("planner route configuration");
    if(config_.straight20() || config_.extended40()) {
        // The host additionally verifies the frozen S01 file and its map hash.
        // Check every half-metre station again after transport to the native fixture.
        const bool extended=config_.revision==PlannerRouteConfig::kStraight40Revision;
        const std::size_t segments=extended?920:720;
        if(points_.size()!=(config_.bend40()?911:segments+1))throw std::invalid_argument("S01 station count");
        for(std::size_t i=0;i<=segments;++i) {
            const double t=static_cast<double>(i)/segments;
            const double x=extended?133.5158233642578+459.99998474121094*t:178.5158233642578+359.99998474121094*t;
            const double y=extended?-251.5711669921875-.15692138671875*t:-251.58651733398438-.122802734375*t;
            if(!(std::hypot(points_[i].x_m-x,points_[i].y_m-y)<=.001))
                throw std::invalid_argument("S01 station mismatch");
        }
    }
    if(config_.flat60()) {
        if(points_.size()!=2001)throw std::invalid_argument("flat road station count");
        for(std::size_t i=0;i<points_.size();++i)
            if(!(std::hypot(points_[i].x_m-(25.+i*.5),points_[i].y_m+1.8)<=.001))
                throw std::invalid_argument("flat road station mismatch");
    }
    // S02 file identity is verified on the host. Bound native geometry
    // independently after transport, including every change of direction.
    if(config_.curve_fixture() && points_.size()!=561)
        throw std::invalid_argument("S02 station count");
    arc_.push_back(0);
    for(std::size_t i=1;i<points_.size();++i) {
        const auto dx=points_[i].x_m-points_[i-1].x_m,dy=points_[i].y_m-points_[i-1].y_m;
        monotone_x_=monotone_x_ && dx>=0;
        arc_.push_back(arc_.back()+std::hypot(dx,dy));
        heading_.push_back(std::atan2(dy,dx));
        if(config_.bend40() && i>720) {
            const double ds=arc_[i]-arc_[i-1];
            const double turn=wrap(heading_.back()-heading_[i-2]);
            // Road 71 uses the reference-line station, measured on
            // an outer lane. The centreline arc there is longer.
            if(!(ds>.49 && ds<.58) || (i<842 && std::abs(turn)>.0001) ||
               (i>=842 && !(turn>.001 && turn<=.011*ds)))
                throw std::invalid_argument("S01 bend geometry");
        }
        if(config_.curve_fixture()) {
            const double spacing=arc_.back()-arc_[i-1];
            if(!(spacing>.48 && spacing<.53) ||
               (i>1 && std::abs(wrap(heading_.back()-heading_[i-2]))>.006*spacing))
                throw std::invalid_argument("S02 spacing or bend");
        }
    }
}
// Work backwards from the turn using an ordinary approach deceleration.
// Limit lateral acceleration and the lateral sweep of a two-second plan.
// The gate still checks the actual footprint and straight stopping path.
double PlanningRoute::approach_speed(double progress,double ceiling) const noexcept {
    constexpr double decel=.60, settle=14., horizon=2., registration=.30;
    const double nose=config_.front_m+kNormalReserve;
    const double lateral=1.65-config_.half_width_m-registration;
    const double lookahead=settle+ceiling*ceiling/(2*decel);
    const auto first=std::lower_bound(arc_.begin()+1,arc_.end(),progress-1.);
    for(auto i=static_cast<std::size_t>(first-arc_.begin());i<heading_.size() && arc_[i]<progress+lookahead;++i) {
        const double curvature=std::abs(wrap(heading_[i]-heading_[i-1]))/(.5*(arc_[i+1]-arc_[i-1]));
        if(curvature<1e-8)continue;
        // k*(d*d/2+nose*d) bounds centre displacement plus front rotation.
        const double length=std::sqrt(nose*nose+2*std::max(0.,lateral)/curvature)-nose;
        const double limit=std::min(length/horizon,std::sqrt(kCurveAcceleration/curvature));
        const double remaining=std::max(0.,arc_[i]-progress-settle);
        ceiling=std::min(ceiling,std::sqrt(limit*limit+2*decel*remaining));
    }
    return ceiling;
}
TrajectoryPoint PlanningRoute::point(const LocalizationSnapshot& pose,double progress,double advance) const noexcept {
    if(advance<=0)return {};
    const double distance=std::clamp(progress+advance,0.,arc_.back());
    const auto i=static_cast<std::size_t>(std::lower_bound(arc_.begin()+1,arc_.end(),distance)-arc_.begin()-1);
    const double a=(distance-arc_[i])/(arc_[i+1]-arc_[i]);
    const auto p=rotate(points_[i].x_m+a*(points_[i+1].x_m-points_[i].x_m)-pose.state[0],
        points_[i].y_m+a*(points_[i+1].y_m-points_[i].y_m)-pose.state[1],-pose.state[2]);
    const auto start=static_cast<std::size_t>(std::lower_bound(arc_.begin()+1,arc_.end(),progress)-arc_.begin()-1);
    const double offset=wrap(heading_[start]-pose.state[2]);
    const auto origin=rotate(points_[start].x_m+(progress-arc_[start])*std::cos(heading_[start])-pose.state[0],
        points_[start].y_m+(progress-arc_[start])*std::sin(heading_[start])-pose.state[1],-pose.state[2]);
    // Blend the lateral error and heading over the next 4m so the initial pose
    // is the measured anchor and the first 100ms cannot jump onto the centerline.
    const double t=std::min(1.,advance/4), blend=std::pow(1-t,2)*(1+2*t);
    const double tangent=advance*std::pow(1-t,2)*std::sin(offset);
    return {p.x-origin.x*blend,p.y-origin.y*blend-tangent,
        wrap(heading_[i]-pose.state[2]-offset*blend),0};
}
PlanningRoute::Projection PlanningRoute::project(const LocalizationSnapshot& pose) const noexcept {
    Projection result{0,0,0,1.e9,0};
    std::size_t first=0,end=heading_.size();
    const double x=pose.state[0],y=pose.state[1];
    if(monotone_x_ && std::abs(x)<=1.e6 && std::abs(y)<=1.e6) {
        // Any route vertex bounds the distance to the nearest segment.
        // The L1 distance is a conservative radius. Keep segments touching
        // either edge, in the original order, including repeated x values.
        const auto lower=[&](double value) {
            return std::lower_bound(points_.begin(),points_.end(),value,
                [](const RoutePoint& p,double pos){return p.x_m<pos;});
        };
        const auto& vertex=*std::min(lower(x),points_.end()-1);
        // One micrometre covers roundoff at the validated 1e6 m bound.
        const double radius=std::abs(vertex.x_m-x)+std::abs(vertex.y_m-y)+1.e-6;
        const auto left=lower(x-radius);
        const auto right=std::upper_bound(left,points_.end(),x+radius,
            [](double pos,const RoutePoint& p){return pos<p.x_m;});
        if(left!=points_.begin())first=static_cast<std::size_t>(left-points_.begin()-1);
        end=std::min(end,static_cast<std::size_t>(right-points_.begin()));
    }
    for(std::size_t i=first;i<end;++i) {
        const auto along=rotate(pose.state[0]-points_[i].x_m,pose.state[1]-points_[i].y_m,-heading_[i]);
        const double distance=std::clamp(along.x,0.,arc_[i+1]-arc_[i]);
        const double error=std::hypot(along.x-distance,along.y);
        if(error<result.distance_m)result={arc_[i]+distance,along.y,wrap(pose.state[2]-heading_[i]),error,i};
    }
    return result;
}
std::optional<TrajectoryPoint> PlanningRoute::lookahead(const LocalizationSnapshot& pose,double progress,double advance) const noexcept {
    const double distance=progress+advance;
    if(distance>arc_.back() || distance<0)return std::nullopt;
    const auto i=static_cast<std::size_t>(std::lower_bound(arc_.begin()+1,arc_.end(),distance)-arc_.begin()-1);
    const double a=(distance-arc_[i])/(arc_[i+1]-arc_[i]);
    const auto p=rotate(points_[i].x_m+a*(points_[i+1].x_m-points_[i].x_m)-pose.state[0],
        points_[i].y_m+a*(points_[i+1].y_m-points_[i].y_m)-pose.state[1],-pose.state[2]);
    return TrajectoryPoint{p.x,p.y,wrap(heading_[i]-pose.state[2]),0};
}
bool PlanningRoute::footprint_supported(const PlanningInput& in,const TrajectoryPoint& p,double clearance) const noexcept {
    const auto& c=in.scene.corridor;
    const auto& capture=in.capture_pose.state;
    const auto& pose=in.pose.state;
    const auto center=rotate(pose[0]-capture[0],pose[1]-capture[1],-capture[2]);
    const auto q=rotate(p.x_m,p.y_m,pose[2]-capture[2]);
    const double yaw=pose[2]+p.yaw_rad-capture[2];
    // Relative motion across a 200ms scene is correlated with capture pose.
    // Keep a fixed lateral registration budget and the covariance contribution
    // proportional to the baseline between the two poses.
    const double buffer=.035+std::hypot(q.x+center.x,q.y+center.y)*
        std::sqrt(std::max(0.,in.pose.covariance[2][2]));
    for(double x:{-config_.rear_m,config_.front_m+clearance}) {
        for(double y:{-config_.half_width_m-buffer,config_.half_width_m+buffer}) {
            const auto corner=rotate(x,y,yaw);
            const double u=center.x+q.x+corner.x,v=center.y+q.y+corner.y;
            if(std::abs(v)>c.half_width_m || u>c.clear_to_m+1e-6 ||
               (u<c.near_blind_m && !config_.closed_fixture_near_field))
                return false;
        }
    }
    return true;
}
PlanningLimits PlanningRoute::limits(const PlanningInput& in,const MetricWorldModel& world) const noexcept {
    PlanningLimits result;
    const auto& pose=in.pose;
    const auto& scene=in.scene;
    const auto& force=in.force;
    if(!pose.valid_at(in.now_ns) || !finite_pose(pose) || !finite_pose(in.capture_pose) ||
       pose.state[3]<-.2 || pose.state[3]>config_.pose_limit_mps() ||
       !in.capture_pose.valid_at(scene.capture.source_ns))return result;
    if(!scene.pair.episode || !scene.pair.ego || !scene.pair.rgb_sensor || !scene.pair.depth_sensor ||
       scene.pair.rgb_sensor==scene.pair.depth_sensor || !scene.revision || !pose.stamp.epoch || !pose.stamp.clock ||
       pose.stamp.epoch!=scene.capture.epoch || pose.stamp.clock!=scene.capture.clock ||
       scene.capture.frame>pose.stamp.frame || !same_stamp(scene.capture,in.capture_pose.stamp)) {
        result.reason=PlanReason::Identity;return result;
    }
    if(scene.capture.source_ns>scene.admitted_ns || scene.admitted_ns>in.now_ns ||
       scene.expires_ns<=in.now_ns || scene.expires_ns-scene.capture.source_ns!=200000000) {
        result.reason=PlanReason::Deadline;return result;
    }
    if(force.epoch!=pose.stamp.epoch || !force.sequence || force.source_ns>in.now_ns ||
       force.expires_ns<=in.now_ns || force.road_load_min_n>force.road_load_max_n ||
       !std::isfinite(force.road_load_min_n) || !std::isfinite(force.road_load_max_n) ||
       force.propulsion_n<0 || force.braking_n<=0 ||
       !std::isfinite(force.propulsion_n) || !std::isfinite(force.braking_n)) {
        result.reason=PlanReason::Force;return result;
    }
    result.acceleration_mps2=std::clamp((.9*force.propulsion_n-force.road_load_max_n)/config_.mass_kg,0.,kForwardAcceleration);
    // The extended fixture commands 2 m/s² at NormalStop. Count only
    // 1.5 m/s² in the plan, below the independent protection stop measured
    // in this dry lane. Do not start a mission without the full force.
    const auto service=(.9*force.braking_n+force.road_load_min_n)/config_.mass_kg;
    if(config_.long_corridor() && service<2.) {result.reason=PlanReason::Force;return result;}
    const auto braking_limit=config_.long_corridor()?1.5:kNormalDeceleration;
    result.deceleration_mps2=std::clamp(service,0.,braking_limit);
    if(!std::isfinite(result.acceleration_mps2) || !std::isfinite(result.deceleration_mps2) ||
       result.deceleration_mps2<.2) {result.reason=PlanReason::Force;return result;}
    const auto& corridor=scene.corridor;
    if((config_.m14_fixture() && (corridor.half_width_m!=(config_.long_corridor()?1.65:1.45) ||
         corridor.total_ground_cells!=(config_.long_corridor()?(config_.sight_m()-2)*9:23U*7))) ||
       (config_.long_corridor() && (scene.revision!=1 || corridor.near_blind_m!=4.9886322021484375 ||
         corridor.far_limit_m!=corridor.near_blind_m+(config_.sight_m()-2) || corridor.supported_ground_cells<6)) ||
       scene.status==MetricStatus::Unavailable || scene.count>scene.tracks.size() ||
       corridor.status==CorridorStatus::Invalid || !std::isfinite(corridor.clear_to_m) ||
       !std::isfinite(corridor.far_limit_m) || !std::isfinite(corridor.half_width_m) ||
       !std::isfinite(corridor.near_blind_m) || !corridor.total_ground_cells ||
       corridor.supported_ground_cells>corridor.total_ground_cells ||
       !(corridor.clear_to_m>=corridor.near_blind_m && corridor.clear_to_m<=corridor.far_limit_m &&
         corridor.half_width_m>=config_.half_width_m)) {
        result.reason=PlanReason::Coverage;return result;
    }

    const auto projection=project(pose);
    const auto segment=projection.segment;
    result.progress_m=projection.progress_m;
    if(projection.distance_m>.6 || std::abs(projection.heading_error_rad)>.15) {
        result.reason=PlanReason::Route;return result;
    }
    result.speed_cap_mps=config_.speed_cap_mps;
    // Retain headroom below the wheel-input ceiling during the ramp to cruise.
    if(config_.long_corridor())result.speed_cap_mps-=.10;
    for(std::size_t i=segment;i+1<heading_.size() && arc_[i]<result.progress_m+8;++i) {
        const double curvature=std::abs(wrap(heading_[i+1]-heading_[i]))/(.5*(arc_[i+2]-arc_[i]));
        if(curvature>0)result.speed_cap_mps=std::min(result.speed_cap_mps,std::sqrt(kCurveAcceleration/curvature));
    }
    if(config_.bend40())result.speed_cap_mps=approach_speed(result.progress_m,result.speed_cap_mps);
    const auto direction=wrap(heading_[segment]-pose.state[2]);
    const auto offset=rotate(pose.state[0]-in.capture_pose.state[0],pose.state[1]-in.capture_pose.state[1],
        -in.capture_pose.state[2]);
    result.clear_m=std::min({corridor.clear_to_m-offset.x-config_.front_m,
        arc_.back()-result.progress_m,double(config_.sight_m())});
    result.obstacle_gap_m=result.clear_m;
    const double v=std::max(0.,pose.state[3]);
    // Reserve the full scene lifetime during offline 60 km/h screening.
    const auto age=config_.flat60()?.20:seconds(in.now_ns-scene.capture.source_ns);
    result.stop_distance_m=v*(kReaction+age)+
        v*v/(2*result.deceleration_mps2);
    double closing_bound=0;
    bool fixed_target=false;
    if((config_.straight20() || config_.extended40()) && !scene.count && corridor.status==CorridorStatus::UnassociatedObject) {
        // The straight camera can see beyond the last supported ground
        // cell on a bend. Never count those cells as drivable. For a
        // separate, unclassified return beyond that frontier, allow for
        // approach at 8 m/s for the whole reaction and stopping time.
        const auto obstacle=corridor.first_obstacle_m;
        if(!config_.bend40() || scene.status!=MetricStatus::Incomplete ||
           scene.reason!=MetricReason::UnassociatedObstacle || !obstacle ||
           !(*obstacle>corridor.clear_to_m && *obstacle<corridor.far_limit_m)) {
            result.reason=PlanReason::Coverage;return result;
        }
        const auto horizon=.20+kReaction+v/result.deceleration_mps2;
        const auto stationary_margin=*obstacle-offset.x-config_.front_m-8.*horizon;
        const auto required=kNormalReserve+v*(.20+kReaction)+v*v/(2*result.deceleration_mps2);
        // A one-second cruise preview is optional. Even at the curve cap,
        // allow a full second of travel followed by a complete stop. A
        // separate surface beyond the ground may close throughout both.
        const auto cap=std::max(v,result.speed_cap_mps);
        const auto travel=1.+.20+kReaction;
        const auto budget=kNormalReserve+cap*travel+cap*cap/(2*result.deceleration_mps2);
        const auto closing=8.*(travel+cap/result.deceleration_mps2);
        result.bend_cruise_clear=result.clear_m>=budget &&
            *obstacle-offset.x-config_.front_m>=budget+closing;
        result.clear_m=std::min(result.clear_m,stationary_margin);
        if(!(result.clear_m>=required)) {
            result.reason=PlanReason::Clearance;return result;
        }
    }
    for(std::size_t i=0;i<scene.count;++i) {
        const auto& track=scene.tracks[i];
        if(track.reason==TrackReason::DuplicateCarLoss) {
            const auto& car=scene.tracks[0];
            if(config_.revision!=PlannerRouteConfig::kStraight40Revision ||
               i!=1 || scene.count!=2 || scene.status!=MetricStatus::Observed ||
               corridor.status!=CorridorStatus::DetectedObject || !corridor.first_obstacle_m ||
               *corridor.first_obstacle_m!=corridor.clear_to_m ||
               !result.obstacle || car.class_id!=2 || car.status!=TrackStatus::PositionOnly ||
               car.frame!=scene.capture.frame || car.source_ns!=scene.capture.source_ns ||
               car.observations!=2 || car.track_id==track.track_id ||
               track.status!=TrackStatus::Unavailable || track.class_id!=2 || track.observations<4 ||
               track.frame>=scene.capture.frame || track.source_ns>=scene.capture.source_ns ||
               scene.capture.source_ns-track.source_ns>150000000 || track.expires_ns<=in.now_ns ||
               track.expires_ns-track.source_ns!=200000000 || track.unknown_speed_bound_mps!=8. ||
               !(std::hypot(track.velocity_world_mps.x,track.velocity_world_mps.y)<.40)) {
                result.reason=PlanReason::Coverage;return result;
            }
            // Keep both bounds. Charge the full possible approach during
            // braking against the near edge of the current depth cell.
            const auto old=rotate(track.surface_world_m.x-pose.state[0],
                track.surface_world_m.y-pose.state[1],-heading_[segment]);
            const double last=old.x-config_.front_m-.30-2*std::hypot(track.sigma_position_m.x,
                track.sigma_position_m.y)-8.*(.20+kReaction);
            const double horizon=seconds(in.now_ns-scene.capture.source_ns)+kReaction+v/result.deceleration_mps2;
            const double observed=result.clear_m-.30-8.*horizon;
            if(!std::isfinite(last) || !std::isfinite(observed)) {
                result.reason=PlanReason::Coverage;return result;
            }
            result.clear_m=std::min(last,observed);
            continue;
        }
        if(track.reason==TrackReason::DepthOutsideCorridor) {
            if(config_.extended40() && track.status==TrackStatus::Unavailable &&
               (track.class_id==2 || track.class_id==7) && track.frame<scene.capture.frame &&
               track.source_ns<scene.capture.source_ns && scene.capture.source_ns-track.source_ns<=150000000 &&
               in.now_ns<track.expires_ns && track.unknown_speed_bound_mps==8. &&
               (corridor.status==CorridorStatus::ClearObserved || corridor.status==CorridorStatus::DetectedObject))
                continue;
            result.reason=PlanReason::Coverage;return result;
        }
        // On the long straight keep both fresh measurements in the gap
        // calculation. Only a redundant, now missing label can be discounted.
        const bool duplicate_loss=config_.extended40() && !config_.bend40() && track.status==TrackStatus::Unavailable &&
            track.observations>0 && track.frame<scene.capture.frame && track.source_ns<scene.capture.source_ns &&
            scene.capture.source_ns-track.source_ns<=150000000 && in.now_ns<track.expires_ns;
        if((config_.straight20() || duplicate_loss) && track.reason==TrackReason::CoincidentVehicleLabel &&
           track.class_id==7 && corridor.status==CorridorStatus::DetectedObject) {
            const auto end=scene.tracks.begin()+static_cast<std::ptrdiff_t>(scene.count);
            if(std::any_of(scene.tracks.begin(),end,[&](const MetricTrack& car) {
                return car.class_id==2 && car.status==TrackStatus::PositionVelocity && car.observations>=4 &&
                    (!duplicate_loss || (car.velocity_world_mps.x>=-.40 && car.velocity_world_mps.x<=8. &&
                      std::abs(car.velocity_world_mps.y)*.15<=.15 &&
                      (track.observations<3 || std::hypot(car.velocity_world_mps.x-track.velocity_world_mps.x,
                           car.velocity_world_mps.y-track.velocity_world_mps.y)*.15<=.15))) &&
                    car.frame==scene.capture.frame && world.relative(scene,car,pose,in.now_ns,true).has_value();
            })) {
                if(duplicate_loss && track.observations>=3) {
                    // Keep the last measured truck surface as a separate
                    // hard limit. Never extrapolate the lost label forward.
                    const auto p=rotate(track.surface_world_m.x-pose.state[0],
                        track.surface_world_m.y-pose.state[1],-heading_[segment]);
                    const auto uncertainty=2*std::hypot(track.sigma_position_m.x,track.sigma_position_m.y);
                    const auto bound=p.x-config_.front_m-.30-uncertainty-8.*(.20+kReaction);
                    if(track.unknown_speed_bound_mps!=8. || track.expires_ns-track.source_ns!=200000000 ||
                       !std::isfinite(bound) || bound<result.stop_distance_m+kNormalReserve) {
                        result.reason=PlanReason::Clearance;return result;
                    }
                    result.clear_m=std::min(result.clear_m,bound);
                }
                continue;
            }
        }
        if(config_.straight20() && scene.count==1 && track.reason==TrackReason::DepthConfirmedLoss &&
           track.status==TrackStatus::Unavailable && track.class_id==2 && track.observations>=4 &&
           track.source_ns<scene.capture.source_ns && in.now_ns<track.expires_ns &&
           track.unknown_speed_bound_mps==8. && corridor.status==CorridorStatus::UnassociatedObject &&
           corridor.first_obstacle_m && *corridor.first_obstacle_m==corridor.clear_to_m) {
            // No velocity credit. Charge possible closing during both
            // depth age and reaction against the current cell's near edge.
            closing_bound=track.unknown_speed_bound_mps;
            result.obstacle_gap_m=result.clear_m-.30-closing_bound*seconds(in.now_ns-scene.capture.source_ns);
            continue;
        }
        const auto relative=world.relative(scene,track,pose,in.now_ns,true);
        if(!relative) {
            const bool divider=track.reason==TrackReason::ContinuousSideDivider;
            const bool side=track.reason==TrackReason::ContinuousSideSurface || divider;
            const bool stale=track.reason==TrackReason::Lost || track.reason==TrackReason::DepthConfirmedLoss || side ||
                track.reason==TrackReason::CoincidentVehicleLabel ||
                (track.status!=TrackStatus::Unavailable && in.now_ns>=track.expires_ns);
            bool could_block=false;
            if(stale && track.observations>0 && track.source_ns<=in.now_ns) {
                // A lost box fully contained by a current depth-backed box on the
                // same surface belongs to that occlusion. Retain the fresh obstacle
                // and its depth frontier instead of counting both image tracks.
                const auto same_surface=[&](const MetricTrack& current) {
                    const auto& a=track.image_box;
                    const auto& b=current.image_box;
                    return current.track_id!=track.track_id && current.frame==scene.capture.frame &&
                        current.status!=TrackStatus::Unavailable &&
                        a.x1>=b.x1 && a.y1>=b.y1 && a.x2<=b.x2 && a.y2<=b.y2 &&
                        std::hypot(track.surface_world_m.x-current.surface_world_m.x,
                                   track.surface_world_m.y-current.surface_world_m.y)<=.45;
                };
                // Image containment alone cannot override independent motion fits.
                const bool independent=config_.extended40() && !config_.bend40() &&
                    track.observations>=3 && (track.class_id==2 || track.class_id==7);
                if(!independent && config_.closed_fixture_near_field && corridor.status==CorridorStatus::DetectedObject &&
                   std::any_of(scene.tracks.begin(),scene.tracks.begin()+static_cast<std::ptrdiff_t>(scene.count),same_surface))
                    continue;
                const auto p=rotate(track.surface_world_m.x-pose.state[0],track.surface_world_m.y-pose.state[1],
                    -heading_[segment]);
                // Only the isolated long straight excludes lateral ingress.
                // A measured side vehicle must stay outside even on the full
                // source lifetime plus reaction. The current corridor must
                // still cover braking. Do not grant forward velocity credit.
                if(config_.extended40() && track.reason==TrackReason::Lost &&
                   track.status==TrackStatus::Unavailable && track.frame<scene.capture.frame &&
                   track.source_ns<scene.capture.source_ns && in.now_ns<track.expires_ns &&
                   track.expires_ns-track.source_ns==200000000 &&
                   (track.class_id==2 || track.class_id==7) && track.unknown_speed_bound_mps==8. &&
                   track.half_width_m==(track.class_id==2?1.2:1.4) &&
                   std::isfinite(track.sigma_position_m.y) && track.sigma_position_m.y>=0 &&
                   corridor.clear_to_m>=config_.front_m+offset.x+result.stop_distance_m+kNormalReserve &&
                   (corridor.status==CorridorStatus::ClearObserved || corridor.status==CorridorStatus::DetectedObject)) {
                    const auto allowance=track.unknown_speed_bound_mps*(.20+kReaction);
                    const auto lateral=p.y+projection.cross_m;
                    const auto outer=corridor.half_width_m+track.half_width_m+2*track.sigma_position_m.y+allowance;
                    if(std::isfinite(lateral) &&
                       ((lateral>outer && track.image_box.x2<1280) || (lateral< -outer && track.image_box.x1>1280)))
                        continue;
                }
                const double motion=track.unknown_speed_bound_mps*
                    (seconds(in.now_ns-track.source_ns)+kReaction+v/result.deceleration_mps2);
                const auto ahead=point(pose,result.progress_m,std::max(0.,p.x));
                // A repeated depth strip is evidence for a roadside surface,
                // never a renewed car track. Outside this low-speed fixture
                // or near the path, keep the full lost-object envelope.
                if(side && config_.closed_fixture_near_field && config_.speed_cap_mps<=.5 && v<=.6 &&
                   scene.revision==camera_contract(MetricCameraProfile::Nano960Shadow).revision &&
                   scene.status==MetricStatus::Observed && scene.count==1 &&
                   corridor.status==CorridorStatus::ClearObserved && !corridor.first_obstacle_m &&
                   track.status==TrackStatus::Unavailable && track.class_id==2 &&
                   track.observations==(divider?2U:1U) &&
                   track.frame<scene.capture.frame && track.source_ns<scene.capture.source_ns &&
                   scene.capture.source_ns-track.source_ns<=150000000 &&
                   scene.capture.source_ns<track.expires_ns &&
                   std::abs(p.y-ahead.y_m)>corridor.half_width_m+track.half_width_m+2*track.sigma_position_m.y)
                    continue;
                could_block=p.x+track.half_length_m+motion>=-config_.rear_m &&
                    p.x-motion-2*track.sigma_position_m.x<=config_.front_m+result.stop_distance_m+kNormalReserve &&
                    std::abs(p.y-ahead.y_m)<=config_.half_width_m+track.half_width_m+2*track.sigma_position_m.y+motion;
            } else if(stale || track.reason==TrackReason::DepthUnsupported ||
                      track.reason==TrackReason::GeometryDiscontinuity) {
                // Without range, use the image bearing around the corridor axis.
                could_block=overlaps_corridor_bearing(track.image_box,scene.revision);
            }
            if(could_block) {result.reason=PlanReason::Coverage;return result;}
            continue;
        }
        const std::array geometry{relative->surface_ego_m.x,relative->surface_ego_m.y,
            relative->sigma_position_m.x,relative->sigma_position_m.y,track.sigma_velocity_mps.x,
            track.half_length_m,track.half_width_m,track.unknown_speed_bound_mps};
        if(!std::all_of(geometry.begin(),geometry.end(),[](double v){return std::isfinite(v);}) ||
           std::any_of(geometry.begin()+2,geometry.end(),[](double v){return v<0;})) {
            result.reason=PlanReason::Coverage;return result;
        }
        const auto p=rotate(relative->surface_ego_m.x,relative->surface_ego_m.y,-direction);
        const bool measured_velocity=relative->velocity_relative_mps.has_value();
        const double age=seconds(in.now_ns-relative->source_ns);
        const double unmeasured=measured_velocity?0:track.unknown_speed_bound_mps*age;
        const double sigma=2*relative->sigma_position_m.x+unmeasured;
        const auto route_ahead=point(pose,result.progress_m,std::max(0.,p.x));
        if(p.x+track.half_length_m+sigma<0 || p.x>corridor.far_limit_m ||
           std::abs(p.y-route_ahead.y_m)>config_.half_width_m+track.half_width_m+
                2*relative->sigma_position_m.y+unmeasured)continue;
        // World Model's longitudinal coordinate is the near visible surface,
        // not a centroid. A residual reserve covers surface-to-bumper offset.
        const double gap=p.x-config_.front_m-sigma-(track.class_id==0?.15:.30);
        if(result.obstacle && gap>=result.obstacle_gap_m)continue;
        result.obstacle=true;result.obstacle_gap_m=gap;result.uncertainty_m=sigma;
        const double raw_speed=measured_velocity?
            rotate(track.velocity_world_mps.x,track.velocity_world_mps.y,-heading_[segment]).x:0;
        result.lead_speed_mps=std::max(0.,raw_speed);
        result.moving_lead=track.class_id!=0 && measured_velocity && track.observations>=4 && raw_speed>=.40;
        fixed_target=track.class_id==0 || (measured_velocity && raw_speed<.40 && track.observations>=4);
        closing_bound=measured_velocity?std::max(0.,2*track.sigma_velocity_mps.x-raw_speed):
            track.unknown_speed_bound_mps;
    }
    if(corridor.first_obstacle_m &&
       (!result.obstacle || corridor.status==CorridorStatus::UnassociatedObject)) {
        result.obstacle_gap_m=std::min(result.obstacle_gap_m,result.clear_m);
        result.obstacle=true;
        result.lead_speed_mps=0;
        result.moving_lead=false;
        fixed_target=false;
    }
    const double gap=std::min(result.clear_m,result.obstacle_gap_m-closing_bound*kReaction);
    if(gap<kNormalReserve+result.stop_distance_m || !footprint_supported(in,{},0)) {
        result.reason=gap<kNormalReserve+result.stop_distance_m?PlanReason::Clearance:PlanReason::Coverage;
        return result;
    }
    // On the 40 km/h straight a decelerating lead can exhaust the
    // remaining margin before its velocity estimate settles. Reserve
    // another observation lifetime and brake reaction for the handoff.
    // Do not credit any forward travel of the obstacle.
    const auto braking_margin=gap-kNormalReserve-result.stop_distance_m;
    const bool handoff_due=config_.extended40() && !config_.bend40() &&
        braking_margin<=v*(.20+kReaction);
    result.stop=result.obstacle && v>.15 &&
        ((fixed_target && braking_margin<=v+.72) || handoff_due);
    if(result.stop && result.deceleration_mps2<braking_limit-1e-6) {
        result.reason=PlanReason::Force;return result;
    }
    result.reason=PlanReason::None;
    return result;
}
std::optional<PlanCandidate> ClassicalPlanner::plan(const PlanningInput& in,const MetricWorldModel& world,
        std::uint64_t sequence,PlanningLimits& limits) const noexcept {
    limits=route_.limits(in,world);
    if(limits.reason!=PlanReason::None || !sequence)return std::nullopt;
    PlanCandidate out;
    out.sequence=sequence;out.release_ns=in.now_ns;
    out.expires_ns=std::min(in.now_ns+kPlanLifetimeNs,in.scene.expires_ns);
    out.anchor=in.pose.stamp;out.anchor_state=in.pose.state;out.capture=in.scene.capture;
    out.pair=in.scene.pair;out.route_revision=route_.config().revision;out.calibration_revision=in.scene.revision;
    out.force_sequence=in.force.sequence;out.force_source_ns=in.force.source_ns;
    out.normal_stop=limits.stop;
    const double gap=std::min(limits.clear_m,limits.obstacle_gap_m);
    const double plain_budget=std::max(0.,gap-kNormalReserve-.03);
    const double v=std::clamp(in.pose.state[3],0.,route_.config().target_limit_mps());
    double desired=limits.speed_cap_mps;
    if(limits.obstacle) {
        // At 20 km/h the stopping envelope exceeds the old one-second gap.
        // Pace a confirmed moving lead using only its observed speed and the
        // uncertainty-reduced surface gap. Never extend the observed frontier.
        const bool following=route_.config().straight20() && limits.moving_lead;
        const double correction=following?
            .20*(limits.obstacle_gap_m-(kNormalReserve+3.6*limits.lead_speed_mps)):
            .65*(limits.obstacle_gap_m-kNormalReserve-v-.30);
        desired=std::clamp(limits.lead_speed_mps+correction,0.,limits.speed_cap_mps);
        if(route_.config().straight20() && in.scene.corridor.status==CorridorStatus::UnassociatedObject)
            desired=0;
    }
    out.risk=std::clamp((kNormalReserve+limits.stop_distance_m)/gap,0.,1.);
    // Spatial braking pass. The headway policy sets a separate pace target
    // for moving leads. Stationary or occlusion clearance never extrapolates.
    constexpr double cell=.25;
    std::array<double,481> ceiling{};
    const std::size_t last=route_.config().sight_m()*4;
    for(std::size_t i=last;i>0;--i) {
        const double x=(i-1)*cell;
        const double next=std::min(limits.speed_cap_mps,std::sqrt(ceiling[i]*ceiling[i]+
            2*limits.deceleration_mps2*cell));
        ceiling[i-1]=x<plain_budget?std::min(next,std::sqrt(2*limits.deceleration_mps2*(plain_budget-x))):0;
    }
    double advance=0,speed=v;
    out.trajectory[0].v_mps=speed;
    for(std::size_t i=1;i<out.trajectory.size();++i) {
        const auto bin=std::min(last,static_cast<std::size_t>(std::ceil(advance/cell)));
        // Bound the speed at the *end* of this integration step using the
        // distance already spent in it. A ceiling queried only at the start
        // of the step can overrun the last observed cell during following.
        const double half_step=limits.deceleration_mps2*kStep*.5;
        const double remaining=std::max(0.,plain_budget-advance);
        const double discriminant=half_step*half_step+2*limits.deceleration_mps2*remaining-2*half_step*speed;
        const double step_ceiling=std::max(0.,std::sqrt(std::max(0.,discriminant))-half_step);
        const double setpoint=out.normal_stop?0:std::min({desired,ceiling[bin],step_ceiling});
        const auto next=std::clamp(setpoint,std::max(0.,speed-limits.deceleration_mps2*kStep),
            std::min(route_.config().target_limit_mps(),speed+limits.acceleration_mps2*kStep));
        advance+=.5*(speed+next)*kStep;
        out.trajectory[i]=route_.point(in.pose,limits.progress_m,advance);
        out.trajectory[i].v_mps=next;speed=next;
    }
    out.target_speed_mps=out.trajectory[2].v_mps;
    return out;
}
} // namespace stratadrive::central
