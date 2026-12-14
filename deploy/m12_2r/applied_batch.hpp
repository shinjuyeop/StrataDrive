#pragma once
#include <array>
#include <cstdint>
#include <cstdlib>
#include <string_view>

namespace stratadrive::m12 {

// The private Plant stream already checks the run, actor, generation and
// application. An Active sender echoes the selected NX proof time immediately
// before the route pose. The original three P05 identities stay on NX.
inline bool active_receipts() noexcept {
    const auto* mode = std::getenv("STRATADRIVE_M13_WALL_ACTIVE");
    return mode && (std::string_view(mode) == "classical" || std::string_view(mode) == "learned");
}

struct AppliedBatch {
    std::uint64_t frame{}, observed{};
    std::array<std::uint32_t, 3> causal{};

    bool matches(std::uint64_t command_ns, std::uint32_t sequence) const noexcept {
        return frame && command_ns && observed >= command_ns &&
            causal[0] == sequence && causal[1] == sequence && causal[2] == sequence;
    }
};

class AppliedHistory {
    // One owner, one immutable stream scope. Eviction can only withhold credit.
    std::array<AppliedBatch, 128> recent_{};
    std::size_t next_{};
public:
    void sent(std::uint64_t observed, const std::array<std::uint32_t, 3>& causal) noexcept {
        recent_[next_] = {0, observed, causal};
        next_ = (next_ + 1) % recent_.size();
    }
    AppliedBatch lookup(std::uint64_t frame, std::uint64_t observed) const noexcept {
        if (observed) {
            for (const auto& p : recent_)
                if (p.observed == observed) return {frame, observed, p.causal};
        }
        return {frame, 0, {}};
    }
};

} // namespace stratadrive::m12
