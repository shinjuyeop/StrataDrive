#pragma once

#include "control_allocation.hpp"
#include "command_renewal.hpp"
#include "normal_stop.hpp"

namespace stratadrive::central {
struct CoordinatorSession { std::uint32_t epoch; std::uint64_t enable_ns; };
struct CoordinatorExecution {
    bool external_releases{false};
    CommandRenewal renewal{CommandRenewal::Legacy20ms};
    bool stationary_feedback{false};
};
enum class OperationStatus { Pending, Accepted, Rejected };
enum class AsyncTransportFault { None,Clock,Continuity,Send,ResultMismatch,ResultLate,ResultRejected,ResultTimeout,FrameCount };
// Original transport detector state, captured before closing authority. A
// missing request is explicit; no lifecycle/vehicle root is synthesized.
struct TransportFaultObservation {
    AsyncTransportFault fault;
    CoordinatorSession session;
    std::uint64_t detected_ns;
    int operation{-1};
    std::uint64_t token{0},sent_ns{0},deadline_ns{0};
    bool stop_handoff{false};
};
// Trusted single-owner adapter. Callbacks are bounded, nonblocking and must
// retain original roots/expiry. ACK means output selection/enqueue, not physics.
class CoordinatorPort {
public:
    virtual ~CoordinatorPort() = default;
    virtual std::uint64_t now_ns() noexcept = 0;
    virtual bool session_ready(CoordinatorSession session) noexcept = 0;
    virtual bool healthy(std::uint32_t epoch) noexcept = 0;
    virtual std::optional<TransportFaultObservation> transport_observation() const noexcept { return std::nullopt; }
    virtual bool authorize_lifecycle(const LifecycleRequest& root) noexcept = 0;
    virtual bool authorize_vehicle(const VehicleRequest& root) noexcept = 0;
    virtual bool arm(std::uint32_t epoch) noexcept = 0;
    virtual OperationStatus arm_status(std::uint32_t epoch) noexcept {
        return arm(epoch)?OperationStatus::Accepted:OperationStatus::Rejected;
    }
    virtual void observe_permission(const PermissionSupport&,const can::BmsMessage&) noexcept {}
    virtual bool deliver_power(const VehicleManagementOutput& output) noexcept = 0;
    // False defers this due release without constructing/queueing a replacement
    // command. Resume from current inputs and qualify the current nominal slot
    // after missed releases; never renew transport/command authority while waiting.
    virtual bool allocation_ready(const VehicleManagementOutput&,std::uint64_t) noexcept { return true; }
    // Freshness is measured from the original waiting release; remaining
    // authority must support the current execution slot. Existing ports keep
    // their conservative single-release check unless they implement both.
    virtual bool allocation_ready(const VehicleManagementOutput& output,std::uint64_t current_release,
                                  std::uint64_t /*due_release*/) noexcept {
        return allocation_ready(output,current_release);
    }
    virtual bool commands_settled() const noexcept { return true; }
    virtual std::optional<can::BmsCurrentSample> current_permission() noexcept = 0;
    // Async ingress can still contain an older issued grant. Its independently
    // retained parent must match that received sample, not the latest issuance.
    virtual std::optional<can::BmsParentContext> received_permission_parent() noexcept { return std::nullopt; }
    virtual bool deliver_commands(const AllocatedCommands& commands) noexcept = 0;
    virtual bool select_stop(const NormalStopPlan& plan) noexcept = 0;
    virtual OperationStatus stop_status(const NormalStopPlan& plan) noexcept {
        return select_stop(plan)?OperationStatus::Accepted:OperationStatus::Rejected;
    }
    virtual bool protect() noexcept = 0;
};
enum class CoordinatorReceive { Accepted, Unchanged, Rejected, NotInitialized, NotReady, Latched, StopRequired, Stopping };
enum class CoordinatorFault { None, ClockError, ControlDeadline, SessionMismatch, Management, Allocation, Stop,
    RequestDelivery, Arm, PowerDelivery, CommandDelivery, Handoff, LocalProtection };
struct CoordinatorDecision {
    CoordinatorFault fault;
    bool normal_armed, stopping, protection_selected;
    VehicleManagementDecision management;
    AllocationDecision allocation;
    NormalStopDecision stop;
};
struct CoordinatorFaultObservation {
    CoordinatorFault fault;
    std::uint32_t epoch;
    std::uint64_t enable_ns,detected_ns;
    std::optional<NormalStopPlan> handoff;
    AllocationFault allocation_fault{AllocationFault::None};
    std::optional<VehicleRequest> vehicle;
    std::optional<TransportFaultObservation> transport;
};
struct ProtectionObservation {
    std::uint32_t epoch;
    std::uint64_t requested_ns,observed_ns;
    bool accepted;
};
// Owns all three Central state owners; never issues an application Epoch,
// advances a plant, resets remote participants or turns cached data into fresh
// input. tick uses independently validated current samples from this cycle.
class VehicleCoordinator {
public:
    explicit VehicleCoordinator(CoordinatorPort& port,CoordinatorExecution execution = {}, const AllocationConfig& allocation = {}, NormalStopConfig stop = {});
    bool align_allocation_releases(std::uint64_t phase_ns) noexcept;
    bool start_session(CoordinatorSession session);
    CoordinatorReceive receive_lifecycle(const LifecycleRequest& root, std::uint64_t now_ns);
    CoordinatorReceive receive_vehicle(const VehicleRequest& root, std::uint64_t now_ns,
        std::optional<VehicleInputDependency> input = std::nullopt);
    CoordinatorReceive receive_stop(const NormalStopRequest& root, std::uint64_t now_ns);
    void request_protection(std::uint64_t now_ns);
    // 10 ms management; allocation follows the explicit renewal profile. True means
    // a cycle ran (possibly selecting protection); inspect decision().
    bool tick(const NormalDriveReadinessInputs& feedback, std::uint64_t now_ns,bool management_release = true);
    CoordinatorDecision decision() const;
    const NormalStop& normal_stop() const noexcept { return stop_; }
    const std::optional<VehicleRequest>& last_vehicle_request() const noexcept { return vehicle_; }
    const std::optional<VehicleInputDependency>& last_vehicle_input() const noexcept { return vehicle_input_; }
    const std::optional<CoordinatorFaultObservation>& fault_observation() const noexcept { return fault_observation_; }
    const std::array<std::optional<ProtectionObservation>,2>& protection_observations() const noexcept { return protections_; }
    std::uint64_t next_allocation_ns() const;
private:
    bool advance(std::uint64_t now_ns);
    bool checkpoint();
    void fail(CoordinatorFault fault,std::optional<std::uint64_t> detected_ns = std::nullopt);
    bool accept_lifecycle(const LifecycleRequest& root);
    bool accept_vehicle(const VehicleRequest& root, std::optional<VehicleInputDependency> input = std::nullopt);
    bool allocate(const NormalDriveReadinessInputs& inputs);
    void record_allocation_release();
    OperationStatus progress_handoff();
    CoordinatorPort& port_;
    const CoordinatorExecution execution_;
    VehicleManagement management_;
    ControlAllocation allocation_;
    NormalStop stop_;
    std::uint32_t epoch_{0};
    std::uint64_t enable_ns_{0}, observed_ns_{0}, cycle_start_ns_{0};
    std::uint64_t allocation_grid_origin_ns_{0};
    std::optional<std::uint64_t> allocation_phase_ns_;
    std::optional<std::uint64_t> tick_ns_, allocation_ns_;
    std::optional<LifecycleRequest> lifecycle_;
    std::optional<VehicleRequest> vehicle_;
    std::optional<VehicleInputDependency> vehicle_input_;
    std::optional<VehicleManagementOutput> last_power_;
    std::optional<NormalStopPlan> pending_handoff_;
    CoordinatorFault fault_{CoordinatorFault::None};
    bool normal_armed_{false}, stopping_{false}, protection_selected_{false}, protection_attempted_{false}, in_cycle_{false};
    std::optional<CoordinatorFaultObservation> fault_observation_;
    std::array<std::optional<ProtectionObservation>,2> protections_{};
};
}  // namespace stratadrive::central
