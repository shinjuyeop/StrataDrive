#pragma once

#include "classical_planner.hpp"

namespace stratadrive::m7_functional {
// Evidence about the immediately preceding live release. Never a GRU input.
struct SampledPose {
    central::LocalizationSnapshot pose;
    central::LocalizationImu imu;
    central::MetricPairIdentity pair;
    central::LocalizationStamp capture;
    std::uint64_t release;
    bool unchanged(const central::LocalizationSnapshot& p,const central::LocalizationImu& i) const {
        return same_stamp(pose.stamp,p.stamp) && same_stamp(imu.stamp,i.stamp) &&
            imu.ax_mps2==i.ax_mps2 && pose.status==p.status && pose.reason==p.reason &&
            pose.imu_ns==p.imu_ns && pose.gnss_ns==p.gnss_ns && pose.wheel_ns==p.wheel_ns &&
            pose.state==p.state && pose.covariance==p.covariance && pose.yaw_rate_rad_s==p.yaw_rate_rad_s;
    }

    bool expired_repeat(std::uint64_t slot,const central::LocalizationSnapshot& p,
                        const central::LocalizationImu& i,const central::MetricScene& scene) const {
        const auto& next=scene.capture;
        return slot>release && slot-release==central::kInterleavedPeriodNs &&
            unchanged(p,i) && p.valid_at(release) && !p.valid_at(slot) &&
            scene.status==central::MetricStatus::Observed && scene.expires_ns>slot &&
            same_pair(pair,scene.pair) && next.epoch==capture.epoch && next.clock==capture.clock &&
            (same_stamp(next,capture) || (next.frame>capture.frame && next.source_ns>capture.source_ns));
    }
};
} // namespace stratadrive::m7_functional
