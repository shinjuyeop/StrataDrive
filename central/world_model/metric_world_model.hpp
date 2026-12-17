#pragma once

#include "localization.hpp"
#include "perception_2k_receiver.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace stratadrive::central {

struct MetricPoint { double x=0,y=0; };
struct CameraPoint { double x=0,y=0,z=0; };
struct CameraPixel { double u=0,v=0; };

// Pinhole used by the aligned 2K CARLA pair. The mounting location is
// relative to the rear axle, in ego forward/left/up coordinates.
struct MetricCalibration {
    std::uint32_t revision=1;
    double fx=1280,fy=1280,cx=1280,cy=768;
    CameraPoint mount{2.9886322021484376,-7.6293945e-8,1.3404590606689453};
    double pitch_rad=-0.08726646259971647;
    double ground_z_m=-0.355;
};

MetricCalibration metric_calibration(MetricCameraProfile) noexcept;

double carla_axial_depth_m(const std::uint8_t* bgra) noexcept;
CameraPoint deproject_axial(const MetricCalibration&, CameraPixel, double depth_m) noexcept;
std::optional<CameraPixel> project_to_image(const MetricCalibration&, CameraPoint ego) noexcept;

struct MetricPairIdentity {
    std::uint64_t episode=0;
    std::uint32_t ego=0,rgb_sensor=0,depth_sensor=0;
};

struct DepthObservation {
    MetricPairIdentity pair;
    LocalizationStamp stamp;
    std::uint32_t revision=0,width=0,height=0;
    std::uint64_t received_wall_ns=0;
    const std::uint8_t* bgra=nullptr;
    std::size_t bytes=0;
};

enum class MetricStatus { Observed, Incomplete, Unavailable };
enum class MetricReason { None, Session, PairIdentity, DepthLayout, BadTime, Perception,
    CapturePose, Expired, MissingDepth, CorridorSupport, UnassociatedObstacle };
enum class TrackStatus { PositionOnly, PositionVelocity, Unavailable };
enum class TrackReason { None, NeedObservations, DepthUnsupported, OutsideRange, Lost, GeometryDiscontinuity,
                         ContinuousSideSurface, ContinuousSideDivider, CoincidentVehicleLabel, DepthConfirmedLoss, DepthOutsideCorridor, DuplicateCarLoss };
enum class MetricCorridorProfile { Standard, WideFlatFixture, WideStraightFixture, LongStraightFixture, Flat120Probe };
enum class CorridorStatus { ClearObserved, DetectedObject, UnassociatedObject, InsufficientSupport, Invalid };

struct MetricTrack {
    std::uint64_t track_id=0,frame=0,source_ns=0,expires_ns=0;
    std::uint32_t class_id=0;
    double confidence=0,range_m=0;
    ImageDetection image_box{};
    MetricPoint surface_world_m{},surface_ego_m{},velocity_world_mps{},velocity_relative_mps{};
    MetricPoint sigma_position_m{},sigma_velocity_mps{};
    // Class extent priors used with the observed surface and uncertainty.
    double half_length_m=0,half_width_m=0,unknown_speed_bound_mps=0;
    unsigned observations=0;
    TrackStatus status=TrackStatus::Unavailable;
    TrackReason reason=TrackReason::None;
};

// Without a measured distance the planner uses this central image band.
inline bool overlaps_corridor_bearing(const ImageDetection& box,std::uint32_t revision) noexcept {
    constexpr auto reference=camera_contract(MetricCameraProfile::Reference2k);
    constexpr auto shadow=camera_contract(MetricCameraProfile::Nano960Shadow);
    if(revision!=reference.revision && revision!=shadow.revision)return true;
    const double width=revision==shadow.revision?shadow.width:reference.width;
    return box.x1<.56*width && box.x2>.44*width;
}

struct MetricCorridor {
    CorridorStatus status=CorridorStatus::Invalid;
    double near_blind_m=0,clear_to_m=0,far_limit_m=0,half_width_m=0;
    std::optional<double> first_obstacle_m;
    unsigned supported_ground_cells=0,total_ground_cells=0;
};

struct MetricScene {
    MetricPairIdentity pair;
    LocalizationStamp capture;
    std::uint32_t revision=0;
    std::uint64_t rgb_received_wall_ns=0,depth_received_wall_ns=0,admitted_ns=0,expires_ns=0;
    MetricStatus status=MetricStatus::Unavailable;
    MetricReason reason=MetricReason::Session;
    MetricCorridor corridor;
    std::array<MetricTrack,2*kMaxDetections> tracks{};
    std::size_t count=0;
    bool detector_empty=false;
};

struct MetricRelativeTrack {
    MetricPoint surface_ego_m{};
    std::optional<MetricPoint> velocity_relative_mps;
    MetricPoint sigma_position_m{};
    std::uint64_t source_ns=0,expires_ns=0;
    bool predicted=false;
};

// Single-owner Host state. Pixel buffers must stay valid only during ingest().
class MetricWorldModel {
public:
    explicit MetricWorldModel(MetricCalibration={},MetricCorridorProfile=MetricCorridorProfile::Standard,
                              MetricCameraProfile=MetricCameraProfile::Reference2k);
    bool start_session(Native2kSession,MetricPairIdentity) noexcept;
    bool ingest(const Native2kFrame&,MetricPairIdentity rgb_pair,const DepthObservation&,
                Native2kNow,const Localization&);
    void missing(Native2kNow);
    MetricScene snapshot(std::uint64_t now_ns) const noexcept;
    std::optional<MetricRelativeTrack> relative(const MetricScene&,const MetricTrack&,
        const LocalizationSnapshot& current,std::uint64_t now_ns,bool predict=false) const noexcept;
private:
    struct Sample { std::uint64_t ns=0; MetricPoint point; };
    struct History {
        std::uint64_t id=0;
        std::array<Sample,5> samples{};
        unsigned size=0;
    };
    void reject(Native2kNow,MetricReason);
    void fuse(const DepthObservation&,const LocalizationSnapshot&,std::uint64_t admission_ns);
    void update_motion(MetricTrack&,const LocalizationSnapshot&,History&);

    MetricCalibration calibration_;
    MetricCorridorProfile corridor_profile_;
    MetricCameraContract camera_;
    Native2kReceiver perception_;
    MetricPairIdentity pair_;
    MetricScene scene_;
    std::array<History,kMaxDetections> histories_{};
    // World endpoints for the solid panel and stepped base, respectively.
    // Never substitute a depth match for a detector observation.
    std::array<std::optional<std::array<MetricPoint,4>>,2> side_{};
};

} // namespace stratadrive::central
