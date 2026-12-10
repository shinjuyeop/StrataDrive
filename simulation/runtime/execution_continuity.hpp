#pragma once

#include <atomic>
#include <cstdint>
#include <algorithm>

namespace stratadrive::simulation {

inline constexpr std::uint64_t control_continuity_ns = 10000000;
inline constexpr std::uint64_t monitor_continuity_ns = 8000000;

// Single publisher per channel. Keep the first gap even if the stalled thread
// resumes before an independent observer gets CPU time.
struct ExecutionContinuity {
    std::atomic<std::uint64_t> completed{0}, first_gap{0};

    void reset() {
        completed.store(0, std::memory_order_relaxed);
        first_gap.store(0, std::memory_order_relaxed);
    }

    void finish(std::uint64_t now, std::uint64_t start, std::uint64_t budget) {
        const auto last = std::max(start, completed.load(std::memory_order_relaxed));
        if (!first_gap.load(std::memory_order_relaxed) && now >= last && now - last >= budget)
            first_gap.store(last + budget, std::memory_order_release);
        completed.store(now, std::memory_order_release);
    }

    std::uint64_t missed(std::uint64_t now, std::uint64_t start, std::uint64_t budget) const {
        const auto last = std::max(start, completed.load(std::memory_order_acquire));
        const auto gap = first_gap.load(std::memory_order_acquire);
        if (gap && gap <= now) return gap;
        return now >= last && now - last >= budget ? last + budget : 0;
    }
};

}  // namespace stratadrive::simulation
