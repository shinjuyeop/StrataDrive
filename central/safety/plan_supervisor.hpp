#pragma once

#include "plan_gate.hpp"

namespace stratadrive::central {

enum class PlanDecision { AtDeadline, InterleavedWall };
enum class PlanAuthority { None, Classical, Learned, Protection };

// Session-scoped. Only a new global INIT constructs a fresh supervisor.
class PlanSupervisor {
public:
    explicit PlanSupervisor(const PlanningRoute& route,bool allow_release_gaps=false,
                            std::uint64_t minimum_interval_ns=0,PlanDecision timing=PlanDecision::AtDeadline)
        :route_(route),allow_release_gaps_(allow_release_gaps),minimum_interval_ns_(minimum_interval_ns),
         period_(timing==PlanDecision::InterleavedWall?kInterleavedPeriodNs:kPlannerPeriodNs),
         recovery_slots_(timing==PlanDecision::InterleavedWall?2*kHistoryPhases+1:3) {}
    bool admit(std::uint64_t release,std::uint64_t now,std::optional<ValidatedPlan> classical,
        std::optional<ValidatedPlan> learned) noexcept;
    const ValidatedPlan* select(const PlanningInput&,const MetricWorldModel&) noexcept;
    bool monitor(std::uint64_t release,const PlanningInput&,const MetricWorldModel&,
        std::uint64_t last_offer_expiry,std::uint64_t sequence,std::uint64_t model,
        std::uint64_t request_expiry,bool repeated_sample=false,
        std::uint64_t dispatched_classical=0) noexcept;
    PlanReason check(const ValidatedPlan&,const PlanningInput&,const MetricWorldModel&) const noexcept;
    void protect(PlanReason reason) noexcept;
    PlanAuthority authority() const noexcept {return authority_;}
    PlanReason reason() const noexcept {return reason_;}
    unsigned recovery_count() const noexcept {return consecutive_;}
    std::uint64_t admitted_release() const noexcept {return release_;}
private:
    const PlanningRoute& route_;
    const bool allow_release_gaps_;
    const std::uint64_t minimum_interval_ns_;
    const std::uint64_t period_;
    const unsigned recovery_slots_;
    std::optional<ValidatedPlan> classical_,learned_,previous_classical_;
    std::uint64_t release_=0,last_check_=0;
    LocalizationStamp monitored_pose_{};
    unsigned consecutive_=0;
    PlanAuthority authority_=PlanAuthority::None;
    PlanReason reason_=PlanReason::None;
};

} // namespace stratadrive::central
