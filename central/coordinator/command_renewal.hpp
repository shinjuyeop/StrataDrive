#pragma once
#include <algorithm>
#include <cstdint>
#include <limits>

namespace stratadrive::central {
// Explicit Host deployment choice; legacy component tests retain 20 ms.
// Neither profile changes input freshness, command expiry or the 20 ms wire
// envelope. Host normal renewal reserves 8 ms after the next nominal release
// for the 4 ms management phase and asynchronous grant/command handover.
// This is admission headroom, not a promise that arbitrary 20 ms delays succeed.
enum class CommandRenewal { Legacy20ms, Host10ms };
constexpr std::uint64_t allocation_period(CommandRenewal profile) {
    return profile==CommandRenewal::Host10ms?10000000ULL:20000000ULL;
}
constexpr std::uint64_t permission_support(CommandRenewal profile) {
    return allocation_period(profile)+(profile==CommandRenewal::Host10ms?8000000ULL:0ULL);
}
// An already dispatched Active root cannot acquire a later expiry by
// reallocating it. Keep the due job available for the next root when even
// instantaneous transport could not cover the next whole physical step.
constexpr bool await_active_replacement(std::uint64_t now,std::uint64_t command_expiry,
                                        std::uint64_t root_expiry) {
    return command_expiry > now && root_expiry == command_expiry &&
           root_expiry - now <= allocation_period(CommandRenewal::Host10ms);
}
// The pending job can survive a grid boundary while waiting for feedback.
constexpr auto host_controller_phase_ns = allocation_period(CommandRenewal::Host10ms) / 2;
constexpr bool controller_start_ready(std::uint64_t due, std::uint64_t now,
                                      std::uint64_t wheel, std::uint64_t grant_source) {
    if (now < due || wheel < due || wheel > now || grant_source > now) return false;
    constexpr auto period = allocation_period(CommandRenewal::Host10ms);
    const auto phase = (now - due) % period;
    return phase >= host_controller_phase_ns && grant_source >= now - phase && now - wheel <= period;
}

// A late arrival may supply an already scheduled release only if it was
// acquired by that release. Neither the grid nor the root's authority moves.
constexpr std::uint64_t carla_controller_input_wait_ns = 4000000;
constexpr std::uint64_t carla_late_input_wait_ns = 4500000;
// The settled batch covers this slot and the next one. Do not spend
// this release retransmitting its parent just before the Controller runs.
// Only the immediately preceding slot may yield. A missing replacement
// must never chain this preference across multiple allocation releases.
constexpr bool defer_active_repeat(std::uint64_t now, std::uint64_t release,
        std::uint64_t controller, std::uint64_t command_source,
        std::uint64_t command_end, std::uint64_t request_end) {
    constexpr auto period = allocation_period(CommandRenewal::Host10ms);
    return command_source && command_source < release && release - command_source <= period &&
           release <= now && now < controller && controller - release < period - carla_late_input_wait_ns &&
           command_end <= request_end && command_end > release && command_end - release > 2 * period;
}

// A duplicate batch cannot outlive its request. If the next grid point
// cannot cover a complete physical step, leave this due job available to
// the controller turn inside the slot. No extra release or permission.
constexpr bool reserve_active_allocation(std::uint64_t now, std::uint64_t release,
        std::uint64_t controller, std::uint64_t command_source,
        std::uint64_t command_end, std::uint64_t request_end) {
    constexpr auto period = allocation_period(CommandRenewal::Host10ms);
    if (!command_source || command_source > release || release > now || controller < release ||
        now > controller || command_end != request_end || command_end <= now) return false;
    // Do not carry an extra skipped slot or span another allocation release.
    // The existing final-step wait handles a controller already in its turn.
    return release - command_source < 2 * period &&
           controller - release < period - carla_late_input_wait_ns &&
           command_end - release <= 2 * period && command_end - now > period;
}

enum class CarlaControllerInput { Invalid, Ready, Wait, Hold };
constexpr CarlaControllerInput carla_controller_input(std::uint64_t release, std::uint64_t now,
        std::uint64_t wheel, std::uint64_t pose, bool new_pair, bool was_waiting, bool accept_late = false) {
    constexpr std::uint64_t max_age = 30000000;
    if (now < release || wheel > now || pose > now ||
        now - std::min(wheel, pose) > max_age) return CarlaControllerInput::Invalid;
    const auto delay = now - release;
    if (accept_late) {
        if (new_pair && wheel == pose && delay <= carla_late_input_wait_ns) return CarlaControllerInput::Ready;
        return delay < carla_late_input_wait_ns ? CarlaControllerInput::Wait : CarlaControllerInput::Hold;
    }
    if (new_pair && wheel == pose && wheel <= release &&
        (!was_waiting || delay <= carla_controller_input_wait_ns)) return CarlaControllerInput::Ready;
    return delay < carla_controller_input_wait_ns ? CarlaControllerInput::Wait : CarlaControllerInput::Hold;
}

// The NX may schedule an already validated wheel sample in a due allocation
// slot. This only chooses when to run the original allocator and never supplies
// the expiry it will assign to a command.
constexpr bool wheel_covers_allocation(std::uint64_t wheel, std::uint64_t lifetime,
        std::uint64_t release, std::uint64_t now, std::uint64_t held_expiry,
        std::uint64_t grant_expiry, std::uint64_t root_expiry) {
    if (!wheel || wheel > now || release > now || wheel > std::numeric_limits<std::uint64_t>::max() - lifetime)
        return false;
    // Dispatching early must not trade the next physical slot for a shorter
    // command. The original root and grant cap even a newly acquired wheel.
    const auto end = std::min(root_expiry, grant_expiry);
    if (wheel + lifetime < end) return false;
    constexpr auto profile = CommandRenewal::Host10ms;
    constexpr std::uint64_t dispatch_and_staging_reserves = 2000000 + 2000000;
    return end > now && end > held_expiry && end - release > permission_support(profile) &&
           end - now > allocation_period(profile) + dispatch_and_staging_reserves;
}
} // namespace stratadrive::central
