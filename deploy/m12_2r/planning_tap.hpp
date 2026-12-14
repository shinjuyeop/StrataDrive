#pragma once
#include "available_force_estimator.hpp"
#include <array>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <stdexcept>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

namespace stratadrive::m12 {
// Private, lossy observation socket. No path from this socket to an ECU input.
class PlanningTap {
  int fd_ = -1;
  sockaddr_un destination_{};
  std::uint64_t next_ = 0;
  std::uint64_t period_ = 50000000;
  std::uint64_t phase_ = 0;
  bool learned_ = false;
  template <class T> void publish(const T &data) const noexcept {
    if (fd_ >= 0)
      (void)::sendto(fd_, &data, sizeof(data), MSG_DONTWAIT | MSG_NOSIGNAL,
                     reinterpret_cast<const sockaddr *>(&destination_),
                     sizeof(destination_));
  }

public:
  explicit PlanningTap(const std::filesystem::path &folder) {
    if (!std::getenv("STRATADRIVE_M12_LIVE_PLANNER"))
      return;
    if (const auto* mode=std::getenv("STRATADRIVE_M13_WALL_ACTIVE");
        mode && std::strcmp(mode,"classical")==0)
      period_=5000000;
    else if (mode && std::strcmp(mode,"learned")==0) {
      // Offset all histories once, before the first sample. Avoid the
      // measured Plant/pose arrival burst without moving any active slot.
      learned_=true;
      period_=10000000;
      phase_=2000000;
    }
    const auto path = (folder / "plan.sock").string();
    if (path.size() >= sizeof(destination_.sun_path))
      throw std::invalid_argument("planner socket path");
    destination_.sun_family = AF_UNIX;
    std::memcpy(destination_.sun_path, path.c_str(), path.size() + 1);
    fd_ = ::socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd_ < 0)
      throw std::runtime_error("planner observation socket");
  }
  ~PlanningTap() {
    if (fd_ >= 0)
      ::close(fd_);
  }
  PlanningTap(const PlanningTap &) = delete;
  PlanningTap &operator=(const PlanningTap &) = delete;
  void frame(const std::array<std::uint8_t, 36> &run, std::uint64_t session,
             std::uint64_t epoch, std::uint64_t ego, std::uint64_t frame,
             std::uint64_t stamp) const noexcept {
    struct Packet {
      std::uint64_t kind, session, epoch, ego, frame, stamp;
      std::array<std::uint8_t, 36> run;
    };
    publish(Packet{1, session, epoch, ego, frame, stamp, run});
  }
  void release(const central::NormalDriveReadinessInputs &feedback,
               std::uint64_t observed, bool enabled,
               const central::AvailableForceEstimator &estimator,
               std::uint64_t plan_sequence = 0, std::uint64_t model = 0,
               std::uint64_t request_expiry = 0) {
    if (fd_ < 0 || !feedback.epoch || !feedback.session_enable_ns ||
        observed < feedback.session_enable_ns || observed-feedback.session_enable_ns < phase_)
      return;
    const auto slot =
        observed - (observed - feedback.session_enable_ns - phase_) % period_;
    if (slot < next_)
      return;
    next_ = slot + period_;
    const auto force =
        enabled ? estimator.estimate(feedback, slot) : std::nullopt;
    struct Packet {
      std::uint64_t kind, epoch, slot, observed, sequence, source, expiry,
          profile;
      double drive, brake, low, high;
    };
    Packet packet{2, feedback.epoch, slot, observed, 0, 0, 0, 0, 0, 0, 0, 0};
    if (force) {
      packet.sequence = force->sequence;
      packet.source = force->source_ns;
      packet.expiry = force->expires_ns;
      packet.profile = static_cast<unsigned>(force->profile);
      packet.drive = force->propulsion_n;
      packet.brake = force->braking_n;
      packet.low = force->road_load_min_n;
      packet.high = force->road_load_max_n;
    }
    if (learned_) {
      // Scheduling observation only. No permission is granted by this packet.
      struct WithRequest {
        Packet force;
        std::uint64_t sequence, model, expiry;
      };
      publish(WithRequest{packet, plan_sequence, model, request_expiry});
    } else {
      publish(packet);
    }
  }
};
} // namespace stratadrive::m12
