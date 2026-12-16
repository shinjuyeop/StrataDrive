#pragma once
#include <algorithm>
#include <cstdint>
#include <optional>

namespace stratadrive::m7_functional {
enum class RouteProfile { Curve30, Straight30, Combined, CombinedV2, Straight30Stop, Localization, Classical, Classical20, Classical20Obstacle, Classical20Follow, Classical20Braking, ClassicalCurve, Classical40, Classical40Obstacle, ClassicalBend40, Classical60 };
constexpr bool extended40_profile(RouteProfile profile) noexcept {
    return profile==RouteProfile::Classical40 || profile==RouteProfile::Classical40Obstacle ||
        profile==RouteProfile::ClassicalBend40;
}
constexpr bool long_profile(RouteProfile profile) noexcept {
    return extended40_profile(profile) || profile==RouteProfile::Classical60;
}
constexpr bool straight20_profile(RouteProfile profile) noexcept {
    return profile==RouteProfile::Classical20 || profile==RouteProfile::Classical20Obstacle ||
        profile==RouteProfile::Classical20Follow || profile==RouteProfile::Classical20Braking;
}
constexpr bool m14_profile(RouteProfile profile) noexcept {
    return straight20_profile(profile) || long_profile(profile) || profile==RouteProfile::ClassicalCurve;
}
constexpr bool planned_route(RouteProfile profile) noexcept {
    return profile==RouteProfile::Classical || m14_profile(profile);
}
// Fixed scenario fixture, not a production Planner. Marker events latch once
// from the current validated rear-axle projection on the 20ms controller grid.
class RouteSpeedProfile {
public:
    static constexpr std::uint64_t kLocalizationReadyNs=1'400'000'000ULL;
    // First 20 ms release after each ramp, then 5 s settling + 10 s scoring.
    static constexpr auto kFlat60StopNs=kLocalizationReadyNs+65'000'000'000ULL;
    static constexpr auto kStraight40StopNs=kLocalizationReadyNs+48'340'000'000ULL;
    static constexpr auto kBendStopNs=kLocalizationReadyNs+70'000'000'000ULL;
    static constexpr auto kStraight20StopNs=kLocalizationReadyNs+28'340'000'000ULL;
    static constexpr auto kCurveStopNs=kLocalizationReadyNs+22'200'000'000ULL;
    static constexpr auto kFollowStopNs=kLocalizationReadyNs+48'340'000'000ULL;
    explicit RouteSpeedProfile(RouteProfile profile):profile_(profile) {}
    bool timed_stop_due(std::uint64_t elapsed_ns) const noexcept {
        return (profile_==RouteProfile::Classical60 && elapsed_ns>=kFlat60StopNs) ||
               (profile_==RouteProfile::Classical40 && elapsed_ns>=kStraight40StopNs) ||
               (profile_==RouteProfile::ClassicalBend40 && elapsed_ns>=kBendStopNs) ||
               (profile_==RouteProfile::ClassicalCurve && elapsed_ns>=kCurveStopNs) ||
               (profile_==RouteProfile::Classical20 && elapsed_ns>=kStraight20StopNs) ||
               (profile_==RouteProfile::Classical20Follow && elapsed_ns>=kFollowStopNs);
    }
    double step(std::uint64_t elapsed_ns,double progress_m) {
        const double t=double(elapsed_ns)*1e-9;
        if(m14_profile(profile_)) {
            if(elapsed_ns<=kLocalizationReadyNs || timed_stop_due(elapsed_ns))return 0;
            if(long_profile(profile_))
                return std::min(profile_==RouteProfile::Classical60?60.:40.,1.2*double(elapsed_ns-kLocalizationReadyNs)*1e-9)/3.6;
            return std::min(profile_==RouteProfile::ClassicalCurve?10.8:20.,1.5*double(elapsed_ns-kLocalizationReadyNs)*1e-9)/3.6;
        }
        if(profile_==RouteProfile::Localization)
            return 2*std::clamp((t-1.4)/3,0.,1.);
        if(profile_==RouteProfile::Straight30Stop)return (30/3.6)*std::min(1.,t/20);
        if(!combined()) {
            if(t<20)return (30/3.6)*t/20;
            if(t<40)return 30/3.6;
            if(t<55)return (30/3.6)*(55-t)/15;
            return 0;
        }
        const bool v2=profile_==RouteProfile::CombinedV2;
        if(!slow_ && progress_m>=(v2?230:180))slow_=elapsed_ns;
        if(slow_ && !stop_ && progress_m>=(v2?380:330))stop_=elapsed_ns;
        if(stop_)return (20/3.6)*std::max(0.,1-double(elapsed_ns-*stop_)*1e-9/8);
        if(slow_)return (30/3.6)-(10/3.6)*std::min(1.,double(elapsed_ns-*slow_)*1e-9/6);
        return (30/3.6)*std::min(1.,t/(v2?20:10));
    }
    std::optional<std::uint64_t> slow_ns() const {return slow_;}
    std::optional<std::uint64_t> stop_ns() const {return stop_;}
    double requested_mps(double target) const {
        return combined()?(stop_?0.:slow_?20/3.6:30/3.6):target;
    }
    bool combined() const {return profile_==RouteProfile::Combined || profile_==RouteProfile::CombinedV2;}
private:
    RouteProfile profile_;
    std::optional<std::uint64_t> slow_,stop_;
};
} // namespace stratadrive::m7_functional
