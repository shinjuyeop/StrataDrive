#pragma once

#include "functional_rig.hpp"

namespace stratadrive::m7_functional {

struct ClassicalExecution {
    ClassicalExecution(const std::vector<central::RoutePoint>& points,central::PlannerRouteConfig config,bool wider,
            bool supervised):
        world({},!wider?central::MetricCorridorProfile::Standard:
            config.flat60()?central::MetricCorridorProfile::Flat120Probe:
            config.extended40()?central::MetricCorridorProfile::LongStraightFixture:
            config.straight20()?central::MetricCorridorProfile::WideStraightFixture:
                                central::MetricCorridorProfile::WideFlatFixture),
        route(points,config),planner(route),gate(route,supervised) {}
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
    void record_request(Time now,Time expiry,std::uint32_t sequence,bool stop,double target);
    central::PlanReason step_supervised(Time now,bool controller_due,bool allocating,bool stopping,
        const std::optional<central::LocalizationSnapshot>& localization,
        const std::optional<central::AvailableForce>& force);
#endif
    struct SceneAndPose {
        central::MetricScene scene;
        std::optional<central::LocalizationSnapshot> pose;
        Time available_ns;
    };
    central::MetricWorldModel world;
    central::PlanningRoute route;
    central::ClassicalPlanner planner;
    central::PlanGate gate;
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
    std::unique_ptr<central::LearnedShadow> learned;
    std::shared_ptr<const central::LearnedAudit> learned_audit;
    std::optional<central::LocalizationImu> current_imu;
    std::optional<central::PlanSupervisor> supervisor;
    std::optional<central::ValidatedPlan> pending_classical;
    std::optional<SupervisorAudit> selection;
    std::optional<PlanRequestAudit> request;
    Time pending_release=0,stop_admission_ns=0;
    PlannerFault fault=PlannerFault::None,injected=PlannerFault::None,admitted_fault=PlannerFault::None;
#endif
    std::optional<SceneAndPose> pending,current;
    std::optional<central::ValidatedPlan> plan;
    Time next_release=0,sequence=0,control_sequence=0,control_expiry=0;
    std::shared_ptr<const ClassicalAudit> audit;
    std::optional<SimulationStopRequest> stop_request;
    central::PlanReason protection=central::PlanReason::None;
};

} // namespace stratadrive::m7_functional
