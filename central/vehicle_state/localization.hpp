#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace stratadrive::central {

struct LocalizationStamp {
    std::uint32_t epoch=0;
    std::uint64_t clock=0, frame=0, source_ns=0;
};

struct LocalizationImu { LocalizationStamp stamp; double ax_mps2, yaw_rate_rad_s; };
struct LocalizationFix { LocalizationStamp stamp; double x_m, y_m; };
struct LocalizationWheel {
    LocalizationStamp stamp;
    double speed_mps;
    // Optional free axle, acquired in the same physical observation.
    std::optional<double> front_mps{};
};

struct LocalizationFrame {
    LocalizationStamp stamp;
    std::optional<LocalizationImu> imu;
    std::optional<LocalizationFix> gnss;
    std::optional<LocalizationWheel> wheel;
};

enum class LocalizationStatus { Initializing, Valid, Degraded, Unavailable };
enum class LocalizationReason { None, Settling, StationarySamples, Identity, Order, Range,
    GnssOutlier, GnssAge, ImuAge, WheelAge, Uncertainty, Numeric };

struct LocalizationSnapshot {
    LocalizationStamp stamp;
    LocalizationStatus status=LocalizationStatus::Initializing;
    LocalizationReason reason=LocalizationReason::Settling;
    std::uint64_t imu_ns=0, gnss_ns=0, wheel_ns=0;
    // x, y, yaw, speed, gyro bias in project coordinates. Covariance is row major.
    std::array<double,5> state{};
    std::array<std::array<double,5>,5> covariance{};
    double yaw_rate_rad_s=0;
    std::optional<double> gnss_nis;
    bool valid_at(std::uint64_t now_ns) const noexcept;
};

struct LocalizationConfig {
    double initial_yaw_rad, antenna_x_m, antenna_y_m;
    // Calibration for dry CARLA NoDrive, rear wheels and the long M14 profiles only.
    bool compensate_braking_slip=false;
    bool carla_flat60=false;
};

class Localization {
public:
    explicit Localization(LocalizationConfig);
    bool start_session(std::uint32_t epoch, std::uint64_t clock, std::uint64_t enable_ns) noexcept;
    const LocalizationSnapshot& step(const LocalizationFrame&) noexcept;
    // Exact acquisition for metric fusion. History includes only valid outputs.
    const LocalizationSnapshot* at_frame(std::uint64_t frame, std::uint64_t source_ns) const noexcept;
private:
    static constexpr std::size_t kHistory=32;
    void predict(double dt) noexcept;
    bool update_fix(const LocalizationFix&) noexcept;
    void update_wheel(double speed) noexcept;
    void initialize(const LocalizationFrame&) noexcept;
    const LocalizationSnapshot& fail(LocalizationReason) noexcept;

    LocalizationConfig config_;
    std::uint64_t enable_=0;
    LocalizationSnapshot latest_;
    std::array<LocalizationSnapshot,kHistory> history_{};
    std::optional<LocalizationImu> imu_;
    std::array<double,2> fix_sum_{};
    double bias_sum_=0, filtered_acceleration_=0;
    unsigned fixes_=0, gyro_count_=0;
    bool initialized_=false;
    std::optional<LocalizationReason> failure_;
};

} // namespace stratadrive::central
