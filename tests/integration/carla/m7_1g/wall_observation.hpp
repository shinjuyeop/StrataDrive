#pragma once
#include "wall_bridge.hpp"
#include <array>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

namespace stratadrive::m12 {
// Original wheel observations. Optional peer echoes can only request terminal protection.
class WallObservation {
    int fd_ = -1;
    std::array<std::uint64_t, 12> wire_{};
    using Echo = std::array<std::uint64_t, 2>; // frame and original Host wheel source
    std::array<Echo, 32> recent_{};
    std::uint64_t last_source_ = 0;
    bool guard_ = false, latched_ = false;

  public:
    explicit WallObservation(const m7_native::WallBridge &b) {
        const auto *path = std::getenv("STRATADRIVE_M12_WHEEL_OBSERVER");
        if (!path)
            return;
        sockaddr_un addr{};
        addr.sun_family = AF_UNIX;
        if (std::strlen(path) >= sizeof(addr.sun_path))
            throw std::invalid_argument("wheel observer path");
        std::strcpy(addr.sun_path, path);
        fd_ = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (const char *endpoint = std::getenv("STRATADRIVE_M12_LINK_GUARD")) {
            sockaddr_un back{};
            back.sun_family = AF_UNIX;
            if (std::strlen(endpoint) >= sizeof(back.sun_path))
                throw std::invalid_argument("guard address");
            std::strcpy(back.sun_path, endpoint);
            if (bind(fd_, reinterpret_cast<sockaddr *>(&back), sizeof(back)))
                throw std::runtime_error("guard bind");
            guard_ = true;
        }
        if (fd_ < 0 || connect(fd_, reinterpret_cast<sockaddr *>(&addr), sizeof(addr))) {
            if (fd_ >= 0)
                close(fd_);
            throw std::runtime_error("wheel observer unavailable");
        }
        wire_[0] = 1;
        wire_[1] = b.session;
        wire_[2] = b.actor;
        wire_[3] = b.generation;
        wire_[4] = b.signal.application;
    }
    ~WallObservation() {
        if (fd_ >= 0)
            close(fd_);
    }
    bool expired(std::uint64_t now) {
        if (!guard_ || latched_)
            return latched_;
        // Once a round trip is established, neither a repeated echo nor a
        // delayed new echo can reopen or extend an expired original source.
        constexpr std::uint64_t max_age = 60000000; // existing SpeedPI sample lifetime
        if (last_source_ && now - last_source_ >= max_age)
            return latched_ = true;
        for (unsigned i = 0; i < 4; ++i) {
            Echo echo{};
            auto n = recv(fd_, echo.data(), sizeof(echo), MSG_DONTWAIT | MSG_TRUNC);
            if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
                break;
            if (n != sizeof(echo) || !echo[1] || echo != recent_[echo[0] % recent_.size()] || echo[1] > now ||
                now - echo[1] >= max_age)
                return latched_ = true;
            if (echo[1] > last_source_)
                last_source_ = echo[1];
        }
        return false;
    }
    void publish(const m7_native::SharedReceipt &r) {
        if (fd_ < 0)
            return;
        recent_[r.frame % recent_.size()] = {r.frame, r.acquired_begin};
        wire_[5] = r.frame;
        wire_[6] = r.acquired_begin;
        wire_[7] = r.acquired_end;
        wire_[8] = r.begin;
        wire_[9] = r.end;
        std::memcpy(&wire_[10], &r.omega[2], 2 * sizeof(double));
        // A missing observer can drop samples without stalling CARLA. The sink
        // compares sequence coverage to the independently retained solver trace.
        (void)send(fd_, wire_.data(), sizeof(wire_), MSG_DONTWAIT | MSG_NOSIGNAL);
    }
};
} // namespace stratadrive::m12
