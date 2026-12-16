#pragma once
#include "../../../../interfaces/common/native_fault_observation.hpp"

namespace stratadrive::m7_functional {
// A completed gateway dispatch retains its original exclusive expiry. The
// prospective check does not replace the actuator or receipt checks.
inline bool dispatch_covers(const std::optional<NativeObservation>& sent,
                            std::uint32_t epoch, std::uint32_t writes,
                            std::uint64_t now, std::uint64_t interval_end) noexcept {
    return sent && sent->qualified && sent->epoch==epoch && sent->writes==writes &&
           sent->observed_ns<=now && sent->root && sent->root->epoch==epoch &&
           sent->root->source_ns<=sent->observed_ns && sent->valid_until_ns &&
           *sent->valid_until_ns==sent->root->expiry_ns && *sent->valid_until_ns>interval_end;
}
} // namespace stratadrive::m7_functional
