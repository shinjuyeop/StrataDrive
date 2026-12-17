#pragma once
#include "transport_trace.hpp"

#include "owner_transport.hpp"
#include "session_participant.hpp"
#include "latest_snapshot.hpp"
#include "session_reset.hpp"
#include "steering_actuator.hpp"
#include "brake_actuator.hpp"
#include "drive_controller.hpp"
#include "bms_controller.hpp"
#include "power_controller.hpp"
#include "m4_faults.hpp"
#include "leaf_authority_observation.hpp"
#include "native_sensor_fault.hpp"
#include <functional>

namespace stratadrive::simulation {
struct OwnerSensors {
    std::uint64_t source_ns{0};
    std::optional<steering::AngleMeasurement> angle;
    std::optional<brake::PressureMeasurement> pressure;
    std::optional<drive::TorqueMeasurement> torque;
    drive::LocalSensors drive;
    std::optional<power::SensorSnapshot> power;
    battery::SensorSnapshot battery;
    std::uint64_t nx_validated_ns{0}; // local ingress evidence, never serialized or used as a sensor source
};
SessionResetEvidence reset_evidence(const OwnerSensors& sensors);
struct OwnerActuation {
    std::uint32_t epoch{0}; std::uint64_t source_ns{0};
    std::optional<steering::Actuation> steering;
    std::optional<brake::Actuation> brake;
    std::optional<drive::Actuation> drive;
    std::optional<power::CoilCommand> coils;
};
using BmsGateChannel=runtime::LatestSnapshot<std::optional<power::BmsSafetyGate>>;
enum class DriveSensorIngress { ControlTick, BeforeIo };
enum class MotionRelease { Nominal10ms, Wall5ms, Wall2ms };
struct LeafOwnerConfig {
    DriveSensorIngress drive_sensor_ingress{DriveSensorIngress::ControlTick};
    std::optional<std::uint64_t> hv_dependency_age_ns;
    std::size_t input_event_capacity{12000}; // finite harness budget, allocated before launch
    bool power_rejoin_open_command{false};
    bool power_between_remote_releases{false};
    // Host/NX CARLA transport study. The canonical actuator controllers allow
    // 1 ms service. Only the remote fixture opts into faster feedback.
    bool service_new_motion_command = false;
    MotionRelease motion_release{MotionRelease::Nominal10ms};
    std::function<std::optional<OwnerSensors>()> read_drive_sensors{};
};
// Fixed owner-local startup observations; original times, no clock/authority changes.
struct LeafStartupObservation {
    std::uint32_t epoch{0};
    std::uint64_t enable_ns{0},initialized_ns{0},first_due_ns{0},first_wait_ns{0},last_wait_ns{0},wait_calls{0};
    std::uint64_t first_body_ns{0},first_due_source_ns{0},first_due_power_dependency_ns{0},first_due_battery_dependency_ns{0};
    std::uint64_t first_body_source_ns{0},first_body_power_dependency_ns{0},first_body_battery_dependency_ns{0};
    unsigned first_wait_mask{0};int first_body_fault{0};
};
class AsyncLeafOwner final : public session::ParticipantPort {
public:
    void transport_trace(transport::TransportTrace* sink,bool outputs=true) {
        trace_=sink; trace_outputs_=outputs;
    } // before launch only
    AsyncLeafOwner(transport::Leaf leaf,transport::Clock& clock,transport::RunGate& gate,transport::LeafLink& link,
        runtime::LatestSnapshot<OwnerSensors>& sensors,runtime::LatestSnapshot<OwnerActuation>& output,BmsGateChannel& bms_gate,
        LeafOwnerConfig config={});
    std::uint64_t now_ns() noexcept override { return clock_.now_ns(); }
    session::Preparation prepare(const session::Plan& plan) noexcept override;
    bool initialize(const session::Plan& plan) noexcept override;
    void protect() noexcept override;
    void service() noexcept override;
    bool drop_actual{false},reject_arm{false};
    bool omit_native_input{false}; // logical fixture: BMS electrical group / Power current; input copy only
    unsigned native_bms_trip_mask{0};
    PowerSensorFault native_power_fault{PowerSensorFault::None};
    PowerLifecycleSensorFault native_power_lifecycle_fault{PowerLifecycleSensorFault::None};
    std::uint32_t epoch() const { return epoch_; }
    transport::Leaf leaf() const { return leaf_; }
    std::uint64_t last_body_ns() const { return last_body_; }
    std::size_t received_commands() const { return commands_; }
    bool faulted() const;
    int fault_code() const;
    const std::optional<transport::LeafAuthorityObservation>& expiry_observation() const { return expiry_observation_; }
    const std::optional<transport::LeafAuthorityObservation>& command_success_observation() const { return command_success_; }
    std::uint64_t enable_ns() const { return enable_; }
    const LeafStartupObservation& startup_observation() const { return startup_; }
    const std::optional<std::uint64_t>& protection_selected_ns() const { return protection_selected_; }
    const vecu::BmsController* bms_controller() const { return std::get_if<vecu::BmsController>(&actor_); }
    const vecu::DriveController* drive_controller() const { return std::get_if<vecu::DriveController>(&actor_); }
    const vecu::PowerController* power_controller() const { return std::get_if<vecu::PowerController>(&actor_); }
    const std::vector<M4Event>& input_events() const { return input_events_; } // joined only
    void clear_captured_input_events() { input_events_.clear(); } // owner only, after evidence transfer
    bool input_event_capacity_exhausted() const { return input_events_.size()>=input_events_.capacity(); }
    void execution_deadline(bool enabled) { execution_deadline_=enabled; } // startup only
    bool set_power_release_phase(std::uint64_t phase_ns) noexcept;
private:
    transport::TransportTrace* trace_{nullptr};
    bool trace_outputs_{true};
    std::optional<transport::LeafRequest> traced_command_; // owner-local, diagnostic only
    std::optional<transport::LeafRequest> accepted_command_;
    std::optional<transport::LeafAuthorityObservation> expiry_observation_,command_success_;
    std::optional<std::uint64_t> protection_selected_;
    using Actor=std::variant<vecu::SteeringActuator,vecu::BrakeActuator,vecu::DriveController,vecu::BmsController,vecu::PowerController>;
    static Actor make_actor(transport::Leaf leaf,const LeafOwnerConfig& config);
    bool expire_command(std::uint64_t now);
    void handle(const transport::LeafRequest& request);
    void publish(const transport::Feedback& feedback);
    bool receive(const transport::LeafRequest& request);
    void runnable(const OwnerSensors& sensors,std::uint64_t now);
    void output(std::uint64_t now);
    void record_native_input_loss(std::uint64_t now,std::uint64_t source,std::uint64_t dependency);
    void service_impl();
    transport::Leaf leaf_; transport::Clock& clock_; transport::RunGate& gate_; transport::LeafLink& link_;
    runtime::LatestSnapshot<OwnerSensors>& sensors_; runtime::LatestSnapshot<OwnerActuation>& output_; BmsGateChannel& bms_gate_;
    const LeafOwnerConfig config_;
    std::optional<std::uint64_t> power_release_phase_;
    Actor actor_; std::uint32_t epoch_{0},quiesced_{0}; std::uint64_t enable_{0},last_body_{0},next_body_{0}; bool started_{false}; std::size_t commands_{0};
    can::BmsTxState bms_tx_{can::BmsFrameKind::PowerLimits},power_tx_{can::BmsFrameKind::PowerStatus};
    std::vector<M4Event> input_events_;
    std::uint64_t serviced_command_source_=0, serviced_sensor_source_=0, serviced_wheel_source_=0;
    std::uint64_t command_expiry_ns_{0},command_source_ns_{0}; bool expiry_reported_{false};
    std::uint32_t prepared_epoch_{0};
    bool native_input_omitted_{false};
    bool execution_deadline_{false}; std::uint64_t body_release_{0},body_deadline_{0},receive_begin_{0};
    LeafStartupObservation startup_{};
    bool startup_dependencies_ready_{false};
};
}  // namespace stratadrive::simulation
