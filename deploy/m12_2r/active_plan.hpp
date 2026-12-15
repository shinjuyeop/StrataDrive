#pragma once

#include "available_force_reference.hpp"
#include "pure_pursuit.hpp"
#include "../../central/coordinator/command_renewal.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <stdexcept>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace stratadrive::m12 {

// Private, same-Host ABI. The planner owns the validated trajectory. Central
// checks the reference against its current original pose, force and session.
struct ActivePlanPacket {
    enum : std::uint64_t { Pose = 1, Plan = 2, Invalidate = 3 };
    std::uint64_t kind, epoch, frame, source, release, expiry, decision,
        sequence, model, scene_source, scene_expiry, force_source, imu, wheel, gnss;
    double x, y, yaw, goal_x, goal_y, target, minimum_deceleration;
};
static_assert(sizeof(ActivePlanPacket) == 176);

struct ActiveReference {
    central::RoutePose pose;
    central::RoutePoint goal;
    std::uint64_t expiry, sequence, model;
    double target, remaining;
    std::uint64_t scene_expiry = 0;
    double minimum_deceleration = 0;
};

enum class ActiveRejection {
    None, IndependentInput, NoPlan, Force, PoseIdentity, PoseAge, Deadline, Anchor, Goal
};

enum class ActiveRelease { Publish, Wait, Hold, Protect };

// Near the scene boundary a redundant publication can use the last control
// slot before the next full physical interval. Observe arrivals in this slot
// only when the prior request already covers the entire candidate lifetime.
constexpr bool await_new_plan(std::uint64_t now, std::uint64_t old_expiry,
                              std::uint64_t candidate_expiry, bool same_plan) {
    constexpr auto step = central::allocation_period(central::CommandRenewal::Host10ms);
    return same_plan && old_expiry > now && old_expiry - now <= 2 * step &&
           candidate_expiry == old_expiry;
}

// A refresh of the same scene can get a new sequence without gaining
// any lifetime. Never delay a change of authority, target or braking bound.
constexpr bool same_scene_refresh(const ActiveReference& current, const ActiveReference& next) {
    return current.sequence != next.sequence && current.model == next.model &&
           current.scene_expiry && current.scene_expiry == next.scene_expiry &&
           next.expiry == next.scene_expiry && current.target == next.target &&
           current.minimum_deceleration == next.minimum_deceleration;
}

// During fallback the next Classical plan can have new motion inputs but
// the very same limiting power sample. Its later estimate of that sample's
// deadline cannot buy time. Only the allocator may reuse the power proof.
constexpr bool classical_power_handoff(const ActiveReference& current, const ActiveReference& next,
        std::uint64_t now, std::uint64_t request_end,
        const central::AvailableForce& prior, const central::AvailableForce& force) {
    constexpr auto step = central::allocation_period(central::CommandRenewal::Host10ms);
    return !current.model && !next.model && current.sequence && next.sequence > current.sequence &&
           current.pose.epoch == next.pose.epoch && next.pose.sequence > current.pose.sequence &&
           next.pose.source_ns > current.pose.source_ns && current.target == next.target &&
           next.target > 0 && current.minimum_deceleration == next.minimum_deceleration &&
           current.scene_expiry == next.scene_expiry && next.scene_expiry > request_end &&
           prior.epoch == current.pose.epoch && force.epoch == prior.epoch &&
           prior.source_ns && force.source_ns == prior.source_ns && prior.sequence == force.sequence &&
           prior.profile == central::ForceProfile::ReceiverPowerLimits && prior.profile == force.profile &&
           prior.propulsion_n == force.propulsion_n && prior.braking_n == force.braking_n &&
           prior.road_load_min_n == force.road_load_min_n && prior.road_load_max_n == force.road_load_max_n &&
           prior.expires_ns == request_end && force.expires_ns == request_end &&
           current.expiry == request_end && next.expiry == request_end &&
           request_end > now && request_end - now > 2 * step;
}

// The controller owns one calculation per grid slot. During that slot it may
// observe an incoming replacement while the previously published root is live.
constexpr ActiveRelease active_release(std::uint64_t slot, std::uint64_t now,
                                      std::uint64_t old_expiry, bool ready, bool invalidated) {
    if (invalidated || now < slot || now >= old_expiry) return ActiveRelease::Protect;
    if (ready && now - slot <= central::carla_late_input_wait_ns) return ActiveRelease::Publish;
    if (now - slot < central::carla_late_input_wait_ns) return ActiveRelease::Wait;
    return ActiveRelease::Hold;
}

class ActivePlanState {
    static constexpr std::uint64_t ms = 1000000;
    std::array<ActivePlanPacket, 4> poses_{};
    ActivePlanPacket plan_{}, previous_{};
    std::uint64_t decision_ = 0, latest_frame_ = 0, latest_source_ = 0;
    std::uint32_t epoch_ = 0;
    bool invalid_ = false;

    static bool fresh(std::uint64_t source, std::uint64_t now, std::uint64_t age) noexcept {
        return source && source <= now && now - source <= age;
    }
    static bool geometry(const ActivePlanPacket& p) noexcept {
        return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.yaw) &&
            std::abs(p.x) < 1e6 && std::abs(p.y) < 1e6 && std::abs(p.yaw) <= 3.14159265358979323846;
    }
public:
    void start_epoch(std::uint32_t epoch) noexcept {
        if (epoch > epoch_) {
            *this = {};
            epoch_ = epoch;
        }
    }
    bool ingest(const ActivePlanPacket& p, std::uint64_t now, bool learned_enabled) noexcept {
        if (!epoch_ || p.epoch != epoch_ || invalid_) return false;
        if (p.kind == ActivePlanPacket::Pose) {
            if (p.frame <= latest_frame_ || p.source <= latest_source_ ||
                !fresh(p.source, now, 30*ms) || !geometry(p) ||
                !fresh(p.imu,p.source,20*ms) || !fresh(p.wheel,p.source,30*ms) ||
                !fresh(p.gnss,p.source,150*ms-1)) return false;
            latest_frame_ = p.frame;
            latest_source_ = p.source;
            poses_[p.frame % poses_.size()] = p;
            return true;
        }
        if (!fresh(p.decision,now,80*ms) || p.decision <= decision_) return false;
        if (p.kind == ActivePlanPacket::Invalidate) {
            invalid_ = true;
            return true;
        }
        if (p.kind != ActivePlanPacket::Plan || !p.sequence || p.release <= plan_.release ||
            !p.frame || !p.source || p.source > p.release || !p.scene_source ||
            p.scene_source > p.source || p.scene_expiry < p.scene_source ||
            p.scene_expiry-p.scene_source != 200*ms || !p.force_source || p.force_source > p.release ||
            p.decision < p.release || p.expiry < p.release || p.expiry-p.release > 80*ms ||
            p.expiry > p.scene_expiry || now >= p.expiry || (p.model && !learned_enabled) ||
            !geometry(p) ||
            !std::isfinite(p.goal_x) || !std::isfinite(p.goal_y) ||
            !std::isfinite(p.target) || p.target < 0 || p.target > .5 ||
            !std::isfinite(p.minimum_deceleration) || p.minimum_deceleration < .2 ||
            p.minimum_deceleration > 1.) return false;
        decision_ = p.decision;
        previous_ = plan_;
        plan_ = p;
        return true;
    }
    bool invalidated() const noexcept { return invalid_; }

    std::optional<ActiveReference> select(std::uint64_t slot, std::uint64_t now,
        std::uint64_t physical_frame, std::uint64_t physical_source,
        const central::AvailableForce& force,ActiveRejection* reason=nullptr,
        const ActivePlanPacket** examined=nullptr) const noexcept {
        if (examined) *examined=nullptr;
        const auto reject=[&](ActiveRejection value)->std::optional<ActiveReference> {
            if (reason) *reason=value;
            return std::nullopt;
        };
        const auto& plan=plan_.decision<=slot?plan_:previous_;
        if (invalid_ || !plan.sequence || plan.decision > slot || slot > now)
            return reject(ActiveRejection::NoPlan);
        if (force.epoch != epoch_ || force.source_ns < plan.force_source ||
            force.source_ns > slot || force.expires_ns <= now ||
            !std::isfinite(force.braking_n) || !std::isfinite(force.road_load_min_n) ||
            (.9*force.braking_n+force.road_load_min_n)/1696.+1e-6 < plan.minimum_deceleration)
            return reject(ActiveRejection::Force);
        const ActivePlanPacket* pose = nullptr;
        for (const auto& p : poses_)
            if (p.frame >= plan.frame && p.source >= plan.source && p.frame <= physical_frame &&
                p.source <= slot && (!pose || p.frame > pose->frame)) pose = &p;
        if (!pose || pose->source > physical_source ||
            (pose->frame==physical_frame && pose->source!=physical_source))
            return reject(ActiveRejection::PoseIdentity);
        if (examined) *examined=pose;
        if (!fresh(pose->imu,now,20*ms) || !fresh(pose->wheel,now,30*ms) ||
            !fresh(pose->gnss,now,150*ms-1)) return reject(ActiveRejection::PoseAge);
        const auto expiry=std::min({plan.expiry,force.expires_ns,pose->source+60*ms+1});
        if (expiry <= now || expiry-now < 10*ms) return reject(ActiveRejection::Deadline);
        const auto age=double(now-plan.release)*1e-9;
        if (std::hypot(pose->x-plan.x,pose->y-plan.y)>2.2*age+.08 ||
            std::abs(std::remainder(pose->yaw-plan.yaw,6.28318530717958647692))>.06+.25*age)
            return reject(ActiveRejection::Anchor);
        const auto dx=plan.goal_x-pose->x,dy=plan.goal_y-pose->y;
        if (std::cos(pose->yaw)*dx+std::sin(pose->yaw)*dy <= central::PurePursuit::kMinimumGoalM)
            return reject(ActiveRejection::Goal);
        if (reason) *reason=ActiveRejection::None;
        return ActiveReference{{epoch_,pose->frame,pose->source,pose->x,pose->y,pose->yaw},
            {plan.goal_x,plan.goal_y},expiry,plan.sequence,plan.model,plan.target,std::hypot(dx,dy),
            plan.scene_expiry,plan.minimum_deceleration};
    }
};

class ActivePlanInbox {
    int fd_ = -1;
    uid_t producer_;
    std::filesystem::path path_;
    ActivePlanState state_;
public:
    explicit ActivePlanInbox(const std::filesystem::path& folder) : path_(folder/"active.sock") {
        struct stat info{};
        sockaddr_un address{};
        const auto name=path_.string();
        if (name.size() >= sizeof(address.sun_path) || ::stat(folder.c_str(),&info) != 0)
            throw std::runtime_error("active planner directory");
        producer_=info.st_uid;
        address.sun_family=AF_UNIX;
        std::memcpy(address.sun_path,name.c_str(),name.size()+1);
        fd_=::socket(AF_UNIX,SOCK_DGRAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
        int pass=1;
        if (fd_<0 || ::setsockopt(fd_,SOL_SOCKET,SO_PASSCRED,&pass,sizeof(pass)) != 0 ||
            ::bind(fd_,reinterpret_cast<const sockaddr*>(&address),sizeof(address)) != 0) {
            if (fd_>=0) ::close(fd_);
            throw std::runtime_error("active planner socket");
        }
        if (::chmod(path_.c_str(),0600) != 0 || ::chown(path_.c_str(),producer_,static_cast<gid_t>(-1)) != 0) {
            ::close(fd_);
            ::unlink(path_.c_str());
            throw std::runtime_error("active planner socket owner");
        }
    }
    ActivePlanInbox(const ActivePlanInbox&) = delete;
    ActivePlanInbox& operator=(const ActivePlanInbox&) = delete;
    ~ActivePlanInbox() { ::close(fd_); ::unlink(path_.c_str()); }

    const ActivePlanState& poll(std::uint32_t epoch,std::uint64_t now,bool learned) noexcept {
        return poll(epoch,now,learned,[](const ActivePlanPacket&,bool){});
    }
    template<class Observe>
    const ActivePlanState& poll(std::uint32_t epoch,std::uint64_t now,bool learned,
                                Observe observe) noexcept {
        state_.start_epoch(epoch);
        for (unsigned i=0;i<12;++i) {
            ActivePlanPacket packet{};
            iovec vector{&packet,sizeof(packet)};
            alignas(cmsghdr) std::array<char,CMSG_SPACE(sizeof(ucred))> ancillary{};
            msghdr message{};
            message.msg_iov=&vector;message.msg_iovlen=1;
            message.msg_control=ancillary.data();message.msg_controllen=ancillary.size();
            const auto bytes=::recvmsg(fd_,&message,MSG_DONTWAIT);
            if (bytes<0) break;
            if (bytes!=sizeof(packet) || message.msg_flags&(MSG_TRUNC|MSG_CTRUNC)) continue;
            const auto* credential=CMSG_FIRSTHDR(&message);
            if (!credential || credential->cmsg_level!=SOL_SOCKET || credential->cmsg_type!=SCM_CREDENTIALS ||
                credential->cmsg_len!=CMSG_LEN(sizeof(ucred))) continue;
            ucred sender{};
            std::memcpy(&sender,CMSG_DATA(credential),sizeof(sender));
            if (sender.uid==producer_) {
                const bool accepted=state_.ingest(packet,now,learned);
                if (packet.kind==ActivePlanPacket::Pose) observe(packet,accepted);
            }
        }
        return state_;
    }
};
} // namespace stratadrive::m12
