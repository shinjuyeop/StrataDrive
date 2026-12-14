#pragma once
#include "wall_bridge.hpp"
#include "applied_batch.hpp"
#include "someip/owner_message_binding.hpp"
#include <atomic>
#include <filesystem>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

namespace stratadrive::m12 {
using Packet = m7_native::SharedPacket;
using Role = session::Role;
inline Packet packet(const remote::OwnerMessage &m) {
    auto p = remote::encode_owner_message(m);
    if (!p)
        throw std::runtime_error("Plant original owner packet");
    return m7_native::shared_packet(p);
}
struct Command {
    uint32_t sequence = 0;
    Packet raw;
};
struct RoleProof {
    uint64_t serviced = 0, enable = 0, epoch = 0, allowed = 0, armed = 0, closed = 0;
    Packet lease, permission, stationary_selection;
    std::array<Packet, 8> releases;
    std::array<Packet, 3> actual;
    std::array<uint32_t, 3> causal{};
    std::array<bool, 3> normal{};
    std::array<Command, 4> commands;
    uint32_t latest_command=0;
};
struct RoleChannels {
    std::array<m7_native::SharedLatest<RoleProof>,8> roles;
    m7_native::SharedLatest<m7_native::PhysicalRoutePose> pose; // Plant writes, Central reads
    m7_native::SharedLatest<AppliedBatch> applied;
    std::atomic<std::uint64_t> ended_epoch{0}; // published once after the validated EndAck flush
    std::atomic<std::uint64_t> stationary_epoch{0}; // Central publishes after hold and HV-off confirmation
};
// Each role writes one exclusive channel. The Plant adapter is its sole reader.
class ProofMap {
    RoleChannels *data_;

  public:
    explicit ProofMap(const std::filesystem::path &folder, bool create = false) {
        const int fd = open((folder / "sil-io" / "carla-proof").c_str(),
                            O_RDWR | O_NOFOLLOW | O_CLOEXEC | (create ? O_CREAT | O_EXCL : 0), 0600);
        if (fd < 0)
            throw std::runtime_error("open CARLA proof mapping");
        if (create && ftruncate(fd, sizeof(RoleChannels))) {
            close(fd);
            throw std::runtime_error("size proof mapping");
        }
        struct stat info{};
        if (fstat(fd, &info) || info.st_size != static_cast<off_t>(sizeof(RoleChannels))) {
            close(fd);
            throw std::runtime_error("CARLA proof mapping layout mismatch");
        }
        auto p = mmap(nullptr, sizeof(RoleChannels), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        close(fd);
        if (p == MAP_FAILED)
            throw std::runtime_error("map CARLA proof");
        data_ = create ? new (p) RoleChannels{} : static_cast<RoleChannels *>(p);
    }
    auto &pose_channel() { return data_->pose; }
    auto &applied_channel() { return data_->applied; }
    auto &stationary_epoch() { return data_->stationary_epoch; }
    auto &ended_epoch() { return data_->ended_epoch; }
    ProofMap(const ProofMap &) = delete;
    ~ProofMap() { munmap(data_, sizeof(RoleChannels)); }
    auto &operator[](unsigned i) { return data_->roles.at(i); }
};
class RoleWriter {
    std::unique_ptr<ProofMap> mapping_;
    m7_native::SharedWriter<RoleProof> writer_;
    m7_native::SharedReader<m7_native::PhysicalRoutePose> pose_reader_;
    m7_native::SharedReader<AppliedBatch> applied_reader_;
    unsigned role_;
    std::optional<remote::RunLease> encoded_lease_;

  public:
    RoleProof state{};
    explicit RoleWriter(const std::filesystem::path &folder, unsigned role) : role_(role) {
        if (std::getenv("STRATADRIVE_CARLA_PLANT"))
            mapping_ = std::make_unique<ProofMap>(folder);
    }
    std::optional<m7_native::PhysicalRoutePose> route_pose() {
        m7_native::PhysicalRoutePose value;
        if(!mapping_ || role_!=7 || !pose_reader_.read(mapping_->pose_channel(),value))return {};
        return value;
    }
    AppliedBatch applied_batch() {
        AppliedBatch value{};
        if (mapping_ && role_ == 7) applied_reader_.read(mapping_->applied_channel(), value);
        return value;
    }
    explicit operator bool() const { return bool(mapping_); }
    void confirm_stationary(std::uint32_t epoch) {
        if (mapping_ && role_ == 7 && epoch)
            mapping_->stationary_epoch().store(epoch, std::memory_order_release);
    }
    bool stationary(std::uint32_t epoch) const {
        return mapping_ && epoch && mapping_->stationary_epoch().load(std::memory_order_acquire) == epoch;
    }
    bool ended(std::uint32_t epoch) const {
        return mapping_ && epoch && mapping_->ended_epoch().load(std::memory_order_acquire)==epoch;
    }
    void publish(uint64_t t, uint32_t epoch, bool allowed, bool fault) {
        state.serviced = t;
        state.epoch = epoch;
        state.allowed = allowed;
        state.closed = fault;
        writer_.publish((*mapping_)[role_], state);
    }
    void lease(const std::optional<remote::RunLease> &l) {
        if (!l) {
            if (encoded_lease_) state.lease = {};
            encoded_lease_.reset();
            return;
        }
        if (encoded_lease_ && session::same_plan(l->plan, encoded_lease_->plan) &&
            l->sequence == encoded_lease_->sequence && l->source_time_ns == encoded_lease_->source_time_ns &&
            l->expires_at_ns == encoded_lease_->expires_at_ns) return;
        state.lease = packet({Role::CentralIngress, static_cast<Role>(role_), someip::kDomain, *l});
        encoded_lease_ = l;
    }
};
inline std::optional<can::ActuatorMetadata> metadata(const transport::Feedback &frame) {
    return std::visit(
        [](const auto &f) -> std::optional<can::ActuatorMetadata> {
            using T = std::decay_t<decltype(f)>;
            if constexpr (std::is_same_v<T, can::SteeringFrame>) {
                if (auto m = can::decode_steering_frame(f))
                    return can::ActuatorMetadata{m->sequence,        m->epoch,       m->source_time_ns,
                                                 m->causal_sequence, m->local_state, m->origin};
            }
            if constexpr (std::is_same_v<T, can::BrakeFrame>) {
                if (auto m = can::decode_brake_frame(f))
                    return *m;
            }
            if constexpr (std::is_same_v<T, can::DriveFrame>) {
                if (auto m = can::decode_drive_frame(f))
                    return *m;
            }
            return {};
        },
        frame);
}
} // namespace stratadrive::m12
