#pragma once
#include "speed_pi.hpp"
#include "allocated_commands.hpp"

namespace stratadrive::central {
enum class SpeedRequestFault { None, Session, Permission, Feedback, Source, Controller, Sequence, PropulsionSelection };
struct SpeedRequestFaultObservation {
    SpeedRequestFault fault;
    SpeedPIReason controller_reason;
    std::uint32_t epoch;
    std::uint64_t enable_ns, detected_ns;
    std::optional<can::DriveMessage> input;
    std::optional<SpeedSample> previous_input;
};
struct SpeedRequestSuccessObservation {
    std::uint32_t epoch;
    std::uint64_t enable_ns,issued_ns;
    can::DriveMessage input;
    VehicleRequest request;
};
// Central-owner adapter. Input MUST be the trusted DriveReceiver current_sample,
// never last_accepted or plant truth. This class grants no driving authority.
class SpeedRequest {
public:
    explicit SpeedRequest(double wheel_radius_m = kWheelRadiusM, bool propulsion_antiwindup = false,
                          SpeedPI::Profile profile = SpeedPI::Profile::Reference);
    bool start_session(std::uint32_t epoch, std::uint64_t enable_ns) noexcept;
    std::optional<VehicleRequest> step(std::uint64_t now_ns, double target_mps,
        const std::optional<can::DriveMessage>& current, bool permission,
        std::optional<PropulsionSelection> selection = std::nullopt) noexcept;
    std::optional<DerivedVehicleRequest> step_derived(std::uint64_t now_ns, double target_mps,
        const std::optional<can::DriveMessage>& current, bool permission,
        std::optional<PropulsionSelection> selection = std::nullopt,
        std::optional<std::uint64_t> observed_ns = std::nullopt, bool propulsion_allowed = true,
        bool active_plan_handoff = false) noexcept;
    std::uint64_t period_ns() const noexcept { return pi_.period_ns(); }
    bool hold_release(std::uint64_t now) noexcept { return fault_ == SpeedRequestFault::None && pi_.hold_release(now); }
    SpeedRequestFault fault() const noexcept { return fault_; }
    const SpeedPIState& state() const noexcept { return pi_.state(); }
    const std::optional<SpeedRequestFaultObservation>& fault_observation() const noexcept { return observation_; }
    const std::optional<SpeedRequestSuccessObservation>& success_observation() const noexcept { return success_; }
    static constexpr double kWheelRadiusM = .3;
    static constexpr std::uint64_t kSourceAgeNs = 30000000;
private:
    std::optional<VehicleRequest> step_sample(std::uint64_t slot, std::uint64_t observed, double target,
        const std::optional<can::DriveMessage>& current, bool permission,
        std::optional<PropulsionSelection> selection, bool propulsion_allowed = true,
        bool active_plan_handoff = false) noexcept;
    void fail(SpeedRequestFault, std::uint64_t, const std::optional<can::DriveMessage>&,
              SpeedPIReason = SpeedPIReason::Normal) noexcept;
    const double wheel_radius_m_;
    const bool propulsion_antiwindup_;
    std::optional<std::uint64_t> last_selection_ns_;
    SpeedPI pi_;
    std::uint64_t enable_ns_{0}, sequence_{0};
    SpeedRequestFault fault_{SpeedRequestFault::None};
    std::optional<SpeedRequestFaultObservation> observation_;
    std::optional<SpeedRequestSuccessObservation> success_;
};
} // namespace stratadrive::central
