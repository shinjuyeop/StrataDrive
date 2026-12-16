#pragma once

#include "classical_planner.hpp"

namespace stratadrive::central {

class ValidatedPlan {
public:
    const PlanCandidate& candidate() const noexcept {return plan_;}
    const PlanningLimits& limits() const noexcept {return limits_;}
    bool usable(std::uint64_t now,const LocalizationSnapshot&,const AvailableForce&) const noexcept;
    double speed_at(std::uint64_t now) const noexcept;
    double tracking_speed_at(std::uint64_t now,double requested_speed,
                             const PlanningLimits& live) const noexcept;
    RoutePoint goal_world() const noexcept;
    double remaining_m(const LocalizationSnapshot&) const noexcept;
    bool has_pursuit_goal(const LocalizationSnapshot&) const noexcept;
private:
    friend class PlanGate;
    ValidatedPlan(const PlanCandidate& plan,PlanningLimits limits,const PlannerRouteConfig& config)
        :plan_(plan),limits_(limits),mass_kg_(config.mass_kg),pose_limit_mps_(config.pose_limit_mps()) {}
    PlanCandidate plan_;
    PlanningLimits limits_;
    double mass_kg_,pose_limit_mps_;
};

class PlanGate {
public:
    explicit PlanGate(const PlanningRoute& route,bool allow_missing=false,
                      std::uint64_t minimum_interval_ns=0)
        :route_(route),allow_missing_(allow_missing),minimum_interval_ns_(minimum_interval_ns) {}
    std::optional<ValidatedPlan> evaluate(const PlanCandidate&,const PlanningInput&,
        const MetricWorldModel&,PlanReason&) noexcept;
private:
    const PlanningRoute& route_;
    bool allow_missing_;
    std::uint64_t minimum_interval_ns_;
    std::uint64_t last_sequence_=0,last_release_=0,last_frame_=0,last_source_=0;
    LocalizationStamp scene_{};
    MetricPairIdentity pair_{};
};

} // namespace stratadrive::central
