#pragma once

#include "available_force_reference.hpp"
#include "metric_world_model.hpp"
#include "pure_pursuit.hpp"

namespace stratadrive::central {

enum class PlanReason { None, Input, Identity, Deadline, Route, Force, Coverage, Clearance, Shape, Dynamics };
enum class PlannerKind { Classical, Learned };

struct TrajectoryPoint { double x_m=0,y_m=0,yaw_rad=0,v_mps=0; };
struct PlannerRouteConfig {
    double speed_cap_mps=2, mass_kg=1850, wheelbase_m=2.860470886230469;
    double front_m=3.86,rear_m=1.2,half_width_m=.94;
    // Only for a fixture with an independently verified initially clear
    // blind strip and no lateral ingress into that strip.
    bool closed_fixture_near_field=false;
    std::uint32_t revision=1;
    // Explicit, Classical-only functional profile. A larger speed alone never opts in.
    static constexpr std::uint32_t kStraight20Revision=1401;
    static constexpr double kStraight20Mps=20./3.6;
    static constexpr std::uint32_t kCurveRevision=1402;
    static constexpr double kCurveMps=3.;
    static constexpr std::uint32_t kStraight40Revision=1403;
    static constexpr double kStraight40Mps=40./3.6;
    static constexpr std::uint32_t kBend40Revision=1404;
    static constexpr std::uint32_t kFlat60Revision=1405;
    static constexpr double kFlat60Mps=60./3.6;
    bool flat60() const noexcept {return revision==kFlat60Revision;}
    bool long_corridor() const noexcept {return extended40() || flat60();}
    unsigned sight_m() const noexcept {return flat60()?120U:extended40()?80U:25U;}
    bool bend40() const noexcept {return revision==kBend40Revision;}
    bool extended40() const noexcept {return revision==kStraight40Revision || bend40();}
    bool curve_fixture() const noexcept {return revision==kCurveRevision;}
    bool m14_fixture() const noexcept {return straight20() || long_corridor() || curve_fixture();}
    bool straight20() const noexcept {return revision==kStraight20Revision;}
    double target_limit_mps() const noexcept {return flat60()?kFlat60Mps:extended40()?kStraight40Mps:straight20()?kStraight20Mps:curve_fixture()?kCurveMps:2.;}
    double pose_limit_mps() const noexcept {return flat60()?66./3.6:extended40()?44./3.6:straight20()?22./3.6:curve_fixture()?1.1*kCurveMps:2.2;}
};

struct PlanCandidate {
    PlannerKind kind=PlannerKind::Classical;
    std::uint64_t sequence=0,release_ns=0,expires_ns=0;
    LocalizationStamp anchor{},capture{};
    MetricPairIdentity pair{};
    std::uint32_t route_revision=0,calibration_revision=0,feature_revision=1,model_revision=0;
    std::uint64_t force_sequence=0,force_source_ns=0;
    std::array<double,5> anchor_state{};
    std::array<TrajectoryPoint,21> trajectory{};
    double target_speed_mps=0,risk=0;
    bool normal_stop=false;
};

// Every reference is an immutable input from its original producer.
struct PlanningInput {
    std::uint64_t now_ns;
    const LocalizationSnapshot& pose;
    const MetricScene& scene;
    const LocalizationSnapshot& capture_pose;
    const AvailableForce& force;
};
struct PlanningLimits {
    PlanReason reason=PlanReason::Input;
    double progress_m=0,speed_cap_mps=0,acceleration_mps2=0,deceleration_mps2=0;
    double clear_m=0,obstacle_gap_m=0,uncertainty_m=0,stop_distance_m=0,lead_speed_mps=0;
    bool obstacle=false,stop=false,moving_lead=false;
    bool bend_cruise_clear=false;
};

class PlanningRoute {
public:
    PlanningRoute(std::vector<RoutePoint>,PlannerRouteConfig);
    PlanningLimits limits(const PlanningInput&,const MetricWorldModel&) const noexcept;
    TrajectoryPoint point(const LocalizationSnapshot&,double progress_m,double advance_m) const noexcept;
    struct Projection {double progress_m,cross_m,heading_error_rad,distance_m;std::size_t segment;};
    Projection project(const LocalizationSnapshot&) const noexcept;
    std::optional<TrajectoryPoint> lookahead(const LocalizationSnapshot&,double progress_m,double advance_m) const noexcept;
    bool footprint_supported(const PlanningInput&,const TrajectoryPoint&,double clearance_m) const noexcept;
    const PlannerRouteConfig& config() const noexcept {return config_;}
private:
    double approach_speed(double progress_m,double ceiling) const noexcept;
    std::vector<RoutePoint> points_;
    std::vector<double> arc_,heading_;
    bool monotone_x_=true;
    PlannerRouteConfig config_;
};

class ClassicalPlanner {
public:
    explicit ClassicalPlanner(const PlanningRoute& route):route_(route) {}
    std::optional<PlanCandidate> plan(const PlanningInput&,const MetricWorldModel&,
        std::uint64_t sequence,PlanningLimits&) const noexcept;
private:
    const PlanningRoute& route_;
};

constexpr std::uint64_t kPlanLifetimeNs=80000000,kPlanSlotNs=10000000,kPlannerPeriodNs=50000000;
// One wall decision per physics step. A given history still advances by 50 ms.
constexpr std::uint64_t kInterleavedPeriodNs=kPlanSlotNs;
static_assert(kPlannerPeriodNs%kInterleavedPeriodNs==0);
constexpr unsigned kHistoryPhases=kPlannerPeriodNs/kInterleavedPeriodNs;
bool same_stamp(const LocalizationStamp&,const LocalizationStamp&) noexcept;
bool same_pair(const MetricPairIdentity&,const MetricPairIdentity&) noexcept;

} // namespace stratadrive::central
