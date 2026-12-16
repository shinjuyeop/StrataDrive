#pragma once
#include "frame_clock.hpp"
#include "actuator_electrical.hpp"
#include "native_export.hpp"
#include "pure_pursuit.hpp"
#include "localization.hpp"
#include "route_speed_profile.hpp"
#include "normal_stop.hpp"
#include "perception_2k_receiver.hpp"
#include "diagnostics.hpp"
#include "available_force_estimator.hpp"
#include "speed_supervisor.hpp"
#include "plan_supervisor.hpp"
#include "metric_trace.hpp"
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
#include "learned_planner.hpp"
#endif
#include <array>
#include <istream>
#include <memory>
#include <optional>
#include <vector>

namespace stratadrive::m7_functional {
class WallExecutionWatch;
struct BarrierStop {Time logical_ns;unsigned selected_mask,credit_mask;bool normal;};
// Trusted local sensor binding, not a CAN command/actuation permission. The
// source is one PhysX telemetry RPC bracketed by the same CARLA snapshot frame.
struct WheelSample {
    std::uint32_t actor=0;
    Time frame=0,source=0;
    std::array<double,4> omega{}; // FL, FR, RL, RR; rad/s, signed, no abs/clamp
};
struct RequestPhase { Time end_ms; double acceleration,curvature,braking; bool hold; };
struct WheelAudit {Time source;double rad_s;};
enum class PlantMode { StationaryFixture,ExternalWheelZoh,ExternalSolverWork };
struct SpeedControlAudit {
    Time release_ns,origin_ns,source_ns,expiry_ns,input_expiry_ns;
    std::uint32_t sequence;
    double target_mps,speed_mps,acceleration_mps2,integral;
};
struct RouteReferenceAudit {
    double requested_mps;
    std::optional<Time> slow_elapsed_ns,stop_elapsed_ns;
};
struct SupervisedSpeedAudit {
    central::SupervisedSpeed decision;
    std::optional<central::AvailableForce> force;
    std::optional<central::FeasibleReference> reference;
    std::optional<central::SupervisedSpeedFault> fault;
};
enum class SpeedTerminal { None, NormalStop, SpeedInputLoss, StopProtection, NormalStop30, PedestrianSimulation, Classical };
enum class DiagnosticFault { Disabled, None, SpeedInputLoss, StopAckLoss, FrontCommandLoss, BrakingTimeout, FrontLinkFailure };
struct SimulationStopRequest {
    Time frame, source_ns, scene_expiry_ns, request_ns, expiry_ns;
    std::uint32_t sequence;
};
struct ClassicalAudit {
    Time release_ns=0;
    central::PlanReason reason=central::PlanReason::Input;
    central::PlanningLimits limits;
    std::optional<central::PlanCandidate> candidate;
    std::optional<central::LocalizationSnapshot> pose,capture_pose;
    std::optional<central::MetricScene> scene;
    std::optional<central::AvailableForce> force;
    std::array<std::optional<central::MetricRelativeTrack>,2*central::kMaxDetections> relative{};
};
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
enum class PlannerFault { None, Timeout, Invalid, BothInvalid, SharedInput };
struct SupervisorAudit {
    Time release_ns,decision_ns;
    central::PlanAuthority authority;
    central::PlanReason reason;
    unsigned recovery;
    PlannerFault injected;
    central::PlanReason live_reason;
    double clear_m,obstacle_gap_m,stop_distance_m;
};
struct PlanRequestAudit {
    Time plan_sequence,plan_release_ns,plan_expiry_ns,scene_source_ns,pose_source_ns,force_source_ns;
    Time request_ns,request_expiry_ns;
    std::uint32_t model_revision,request_sequence;
    central::PlannerKind kind;
    bool stop;
    double target_mps,goal_x,goal_y;
};
#endif
// The isolated 60 km/h lane admits no other traffic. A raised surface
// vetoes propulsion before the planner runs, even with no RGB association.
// Retain the actual capture and admission for independent pixel replay.
struct DepthVeto {
    Time frame,source_ns,admitted_ns;
    double first_obstacle_m;
};
inline std::optional<DepthVeto> flat_depth_veto(const central::PlannerRouteConfig& config,
        const central::MetricScene& scene) noexcept {
    if(!config.flat60() || !scene.corridor.first_obstacle_m)return std::nullopt;
    return DepthVeto{scene.capture.frame,scene.capture.source_ns,scene.admitted_ns,
        *scene.corridor.first_obstacle_m};
}

struct Report {
    std::optional<DepthVeto> depth_veto;
    std::shared_ptr<const ClassicalAudit> classical;
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
    std::shared_ptr<const central::LearnedAudit> learned;
    std::optional<central::LearnedCompletion> discarded_learned;
    std::optional<SupervisorAudit> supervisor;
    std::optional<PlanRequestAudit> plan_request;
#endif
    Time classical_control_sequence=0,classical_control_expiry=0;
    central::PlanReason classical_protection=central::PlanReason::None;
    std::optional<central::LocalizationSnapshot> localization;
    std::optional<Time> localization_control_source;
    Time localization_protection_ns=0;
    DiagnosticFault diagnostic_fault=DiagnosticFault::Disabled;
    std::uint64_t fault_omissions=0,command_loss_ns=0;
    // Absent in wall mode; immutable batch keeps Report noexcept-copyable.
    std::shared_ptr<const std::vector<diagnostics::Event>> diagnostic_events;
    SpeedTerminal terminal_mode=SpeedTerminal::None;
    Time trigger_ns=0,detection_ns=0,handoff_ns=0;
    central::NormalStopState stop_state=central::NormalStopState::NotInitialized;
    bool power_off=false;
    std::optional<SimulationStopRequest> simulation_stop_request;
    Time simulation_confirmation_ns=0;
    central::NormalStopConfig stop_configuration{};
    int stop_fault=0,speed_fault=0;
    std::optional<remote::OwnerPacket> power_status;
    bool propulsion_antiwindup=false;
    bool saturation_used=false,braking_saturation_used=false;
    std::optional<central::PropulsionSelection> allocation_selection,speed_selection;
    std::optional<SpeedControlAudit> speed_control;
    std::optional<SupervisedSpeedAudit> supervised_speed;
    std::optional<RouteReferenceAudit> route_reference;
    std::optional<central::PursuitOutput> lateral_control;
    Time now=0,next_frame=0,lease_source=0,lease_expiry=0;
    unsigned release_mask=0,credit_mask=0,service_mask=0;
    bool armed=false,actual_interval=false;
    std::array<Time,3> actual_sources{};
    std::array<std::size_t,5> commands{};
    std::array<Time,5> leaf_body{};
    std::size_t controller_releases=0;
    std::optional<WheelAudit> sensor_wheel,returned_wheel;
    std::optional<double> returned_torque;
    std::optional<Time> regen_oldest;
    std::optional<m7_external::ElectricalAudit> electrical;
    std::array<m7_external::ElectricalAudit,12> electrical_steps{};
    unsigned electrical_count=0;
    power::CoilCommand coils{};
    Time coil_source=0,electrical_acquired=0;
    Time hv_source=0,hv_dependency=0;
    std::optional<NativeExport> native_export;
};
// Real native actors/session/credit + M6 actuator/electrical fixture. Optional
// M7-1g mode replaces only the ECU sensor. M7-1h explicitly selects a separate
// external-wheel electrical/actuator owner. M7-1r explicitly replaces ZOH with
// observed solver work; the external adapter remains the sole CARLA writer.
class FunctionalRig {
public:
    explicit FunctionalRig(Scope scope,std::uint32_t trusted_wheel_actor=0,PlantMode mode=PlantMode::StationaryFixture,bool export_actual=false,Time horizon_ms=10000,int plant_fd=-1);
    ~FunctionalRig();
    FunctionalRig(const FunctionalRig&)=delete;
    FunctionalRig& operator=(const FunctionalRig&)=delete;
    Report observe(const Observation& observation);
    Report observe(const Observation& observation,const WheelSample& wheel);
    Report observe(const Observation& observation,const WheelSample& wheel,const m7_external::SolverWork& work);
    // Explicit test fault injection, set before observe. Missing processing is
    // never counted as an ACK. Credit loss keeps the original native age rules.
    // Fixed before INIT; evaluated at each original 20ms Controller release.
    void request_profile(std::vector<RequestPhase> phases);
    // M8 fixed V1 0->10->0 km/h profile, simulation time only.
    void localization_profile(double curvature_inv_m,std::optional<central::LocalizationConfig>,bool closed_loop);
    void classical_profile(double speed_cap_mps,bool closed_fixture_near_field,bool wider_corridor);
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
    void learned_shadow(const std::filesystem::path& manifest);
    void learned_control(const std::filesystem::path& manifest,PlannerFault);
#endif
    void metric_session(central::MetricPairIdentity,Time wall_enable);
    void bind_metric_depth(int read_fd);
    void metric_frame(MetricInput,std::istream*);
    void localization_frame(central::LocalizationFrame);
    void speed_profile(SpeedTerminal terminal=SpeedTerminal::None);
    // Dedicated simulation-time camera fixture. Input can be staged only at
    // a completed CARLA barrier by the authenticated tick owner.
    void pedestrian_profile(Time wall_enable_ns);
    void pedestrian_frame(central::Native2kFrame frame,Time barrier_frame,Time state_wall_ns);
    void route_profile(std::vector<central::RoutePoint> points,RouteProfile profile=RouteProfile::Curve30,bool antiwindup=false);
    // Opt-in runtime composition; fixed SIL road-load envelope must be supplied
    // explicitly. Uses live receiver BMS limits and original wheel acquisition.
    void supervise_speed(central::RoadLoadBounds);
    // Explicit consumer-boundary injection. Restoration cannot clear the latch.
    void omit_force_input(bool value);
    // Explicit trusted local request at a healthy, stationary/HV-off protected
    // barrier. Keep the same physical owner, energy ledger and diagnostic hooks.
    void reinitialize(std::uint32_t application);
    void pose(central::RoutePose sample,std::uint32_t actor);
    // M7-only scheduling phase study; periods/expiry rules remain unchanged.
    void controller_phase(Time delay_after_enable);
    void omit_role(int role);
    void stop_credit(bool value);
    void drop_actual(bool value);
    // Fixed STOP30 diagnostic campaign; select before INIT. Each omission acts
    // at its actual consumer/transport boundary, never on a diagnostic record.
    void diagnostic_profile(DiagnosticFault fault);
    // Trusted local safety request; original actors produce the protection Actual.
    void request_protection();
    // Diagnostic instrumentation only, never a clock conversion or tick permit.
    void execution_watch(WallExecutionWatch* watch);
    // Terminal local selection at the LAST completed barrier. No replay, new
    // acquisition, model advance, Actual export, or further observe is allowed.
    BarrierStop stop_at_barrier();
    // Terminal diagnostic branch only: local response time advances by actual
    // monotonic elapsed time from a completed barrier. Not a CARLA clock mapping
    // and never yields another tick. Same thread owns models and all ECU calls.
    void begin_terminal_response(Time monotonic_ns);
    Report service_terminal_response(Time monotonic_ns);
private:
    friend class WallRig;
    struct Native;
    Report observe_impl(const Observation&,const std::optional<WheelSample>&);
    Scope scope_;FrameClock clock_;std::unique_ptr<Native> native_;
    std::uint32_t wheel_actor_;
    PlantMode plant_mode_;
    bool export_actual_;
    const Time horizon_ms_;
    const int plant_fd_;
    std::optional<m7_external::SolverWork> work_;
    Time perception_wall_enable_=0;
    std::vector<RequestPhase> profile_;
    Time controller_phase_=14*ms;
    int omitted_=-1;bool stop_credit_=false,drop_actual_=false;
    SpeedTerminal terminal_mode_=SpeedTerminal::None;
    DiagnosticFault diagnostic_fault_=DiagnosticFault::Disabled;
    std::optional<double> localization_curvature_;
    std::optional<central::Localization> localization_;
    std::optional<central::LocalizationFrame> localization_frame_;
    bool localization_closed_loop_=false;
    std::optional<central::PlannerRouteConfig> classical_config_;
    bool classical_wider_corridor_=false;
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
    std::optional<std::filesystem::path> learned_manifest_;
    bool learned_control_=false;
    PlannerFault planner_fault_=PlannerFault::None;
#endif
    std::optional<std::pair<central::MetricPairIdentity,Time>> metric_session_;
    std::optional<MetricInput> metric_input_;
    std::vector<std::uint8_t> metric_pixels_;
    std::shared_ptr<const std::uint8_t> metric_mapping_;
    bool speed_profile_=false;
    std::vector<central::RoutePoint> route_;
    bool antiwindup_=false;
    std::optional<central::RoadLoadBounds> road_load_;
    bool omit_force_=false;
    RouteProfile route_profile_=RouteProfile::Curve30;
    std::optional<central::RoutePose> pose_;
    bool protect_=false;
    WallExecutionWatch* watch_=nullptr;
    Time terminal_wall_=0,terminal_local_=0,last_terminal_wall_=0;
    std::thread::id owner_=std::this_thread::get_id();
};
} // namespace stratadrive::m7_functional
