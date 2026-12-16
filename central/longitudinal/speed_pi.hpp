#pragma once

#include <cstdint>
#include <optional>

namespace stratadrive::central {

struct SpeedSample {
    std::uint32_t epoch;
    std::uint64_t sequence, source_ns;
    double speed_mps;
};

enum class SpeedPIReason {
    Normal, Uninitialized, Latched, SampleTime, Permission, Target,
    InvalidSpeed, Epoch, SourceAge, Identity
};

struct SpeedPIOutput {
    std::optional<double> acceleration_mps2;
    bool valid;
    SpeedPIReason reason;
    double integral;
    std::uint64_t source_ns;
};

// Read-only state observation supports model/code replay. The Controller
// does not issue session or actuator authority.
struct SpeedPIState {
    std::uint32_t epoch{0};
    double integral{0}, previous_mps2{0};
    std::optional<std::uint64_t> last_ns;
    std::optional<SpeedSample> sample;
    bool fault{false};
    std::optional<double> target_mps;
};

// Hand-written C++ port of the independent m6-pi-v1 Python design model.
// Single owner, binary64 round-to-nearest. Reference runs at 20 ms.
// The low-speed CARLA candidate uses fixed 10 ms releases.
// The caller must validate runtime authority and map sensor/session identity.
// A failed step has NO acceleration demand and latches until a newer INIT.
class SpeedPI {
public:
    static constexpr std::uint64_t kPeriodNs = 20000000;
    static constexpr std::uint64_t kMaxAgeNs = 60000000;
    static constexpr double kKp = 1.0, kKi = 0.2;
    static constexpr double kSlewMps3 = 2.0, kLowMps2 = -5.0, kHighMps2 = 2.0;
    static constexpr double kMaxTargetMps = 40.0 / 3.6;
    static constexpr double kBrakingPreviewS = 0.12;

    enum class Profile { Reference, CarlaWall, CarlaWall100Hz, CarlaFlat60 };
    static constexpr double max_target_mps(Profile profile) noexcept {
        return profile==Profile::CarlaFlat60 ? 60./3.6 : kMaxTargetMps;
    }
    SpeedPI() = default;
    explicit SpeedPI(Profile profile) noexcept : profile_(profile) {}

    std::uint64_t period_ns() const noexcept {
        return profile_ == Profile::CarlaWall100Hz ? 10000000 : kPeriodNs;
    }
    // An on-time release without a new sensor input produces no demand.
    bool hold_release(std::uint64_t now_ns) noexcept;
    bool initialize(std::uint32_t epoch) noexcept;
    SpeedPIOutput step(std::uint64_t now_ns, double target_mps,
                       const std::optional<SpeedSample>& sample, bool permission,
                       bool propulsion_saturated = false, bool braking_saturated = false,
                       std::optional<std::uint64_t> observed_ns = std::nullopt,
                       bool propulsion_allowed = true) noexcept;
    const SpeedPIState& state() const noexcept { return state_; }

private:
    SpeedPIReason validate(std::uint64_t now_ns, double target_mps,
                           const std::optional<SpeedSample>& sample, bool permission, std::uint64_t observed_ns) const noexcept;
    Profile profile_{Profile::Reference};
    SpeedPIState state_;
};

}  // namespace stratadrive::central
