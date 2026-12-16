#pragma once
#include <cstdint>
#include <optional>
#include <limits>
#include <vector>

namespace stratadrive::central {
struct RoutePoint { double x_m,y_m; };
// Project x-forward/y-left world coordinates, rear axle center; original sensor time.
struct RoutePose {
    std::uint32_t epoch;
    std::uint64_t sequence,source_ns;
    double x_m,y_m,yaw_rad;
};
struct PursuitOutput {
    double curvature_inv_m,progress_m,cross_track_m,heading_error_rad,lookahead_m;
    std::uint64_t source_ns;
    bool limited;
};
class PurePursuit {
public:
    static constexpr double kMinimumGoalM = .10;
    enum class Profile { Reference, CarlaWall100Hz, CarlaFlat60 };
    explicit PurePursuit(std::vector<RoutePoint> route,double wheelbase_m,Profile profile=Profile::Reference);
    const std::optional<RoutePose>& last_pose() const { return last_pose_; }
    bool hold_release(std::uint64_t now);
    bool start_session(std::uint32_t epoch,std::uint64_t enable_ns);
    std::optional<PursuitOutput> step(std::uint64_t now_ns,const RoutePose& pose,double speed_mps,
        double max_lookahead_m=std::numeric_limits<double>::infinity(),
        std::optional<RoutePoint> approved_goal=std::nullopt,
        std::optional<std::uint64_t> observed_ns=std::nullopt,bool active_plan_handoff=false);
    bool faulted() const {return fault_;}
private:
    const std::vector<RoutePoint> route_;
    std::vector<double> distance_;
    const double wheelbase_;
    const std::uint64_t period_ns_;
    const double max_speed_mps_;
    std::uint32_t epoch_=0;
    std::uint64_t enable_=0;
    std::optional<std::uint64_t> last_ns_;
    std::optional<RoutePose> last_pose_;
    double progress_=0,angle_=0;
    const bool flat_stop_preview_;
    bool fault_=false;
};
} // namespace stratadrive::central
