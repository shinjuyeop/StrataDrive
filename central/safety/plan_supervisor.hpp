#pragma once

#include "plan_gate.hpp"

namespace stratadrive::central {

enum class PlanAuthority { None, Classical, Learned, Protection };

// Session-scoped. Only a new global INIT constructs a fresh supervisor.
class PlanSupervisor {
public:
    explicit PlanSupervisor(const PlanningRoute& route):route_(route) {}
    bool admit(std::uint64_t release,std::uint64_t now,std::optional<ValidatedPlan> classical,
        std::optional<ValidatedPlan> learned) noexcept;
    const ValidatedPlan* select(const PlanningInput&,const MetricWorldModel&) noexcept;
    PlanReason check(const ValidatedPlan&,const PlanningInput&,const MetricWorldModel&) const noexcept;
    void protect(PlanReason reason) noexcept;
    PlanAuthority authority() const noexcept {return authority_;}
    PlanReason reason() const noexcept {return reason_;}
    unsigned recovery_count() const noexcept {return consecutive_;}
    std::uint64_t admitted_release() const noexcept {return release_;}
private:
    const PlanningRoute& route_;
    std::optional<ValidatedPlan> classical_,learned_;
    std::uint64_t release_=0;
    unsigned consecutive_=0;
    PlanAuthority authority_=PlanAuthority::None;
    PlanReason reason_=PlanReason::None;
};

} // namespace stratadrive::central
