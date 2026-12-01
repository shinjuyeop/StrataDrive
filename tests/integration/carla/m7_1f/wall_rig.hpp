#pragma once
#include "functional_rig.hpp"
#include <iosfwd>

namespace stratadrive::m7_functional {
inline constexpr Time wall_domain=0x4d374d4f4e4f3031ULL;
// This interface accepts ONLY original observations already in the owner's
// CLOCK_MONOTONIC domain. A simulation timestamp cannot be supplied as a wall
// timestamp. CARLA/model clock conversion is deliberately not implicit here.
struct WallReceipt {
    WheelSample wheel;
    m7_external::SolverWork work;
    Time clock=0;
    std::optional<m7_external::CarlaWork> carla{};
};
// One exposure attested by the physical observer and its renderer, in the
// original model and monotonic domains. Only the finite Host stop trial uses it.
struct WitnessedPedestrian {
    Time epoch, physical_frame, renderer_frame, source_ns, acquired_ns, callback_ns, state_received_ns;
    bool person=true;
    Time scene_age_ns=100000000;
    Time received_ns=0, source_witness_ns=0, visual_witness_ns=0;
    bool follows(const WitnessedPedestrian& previous) const {
        return epoch==previous.epoch && physical_frame>previous.physical_frame &&
               renderer_frame>previous.renderer_frame && source_ns>previous.source_ns &&
               acquired_ns>previous.acquired_ns;
    }
    Time deadline() const {
        if(scene_age_ns==200000000) return acquired_ns+scene_age_ns;
        return std::min({acquired_ns+scene_age_ns,callback_ns+scene_age_ns,state_received_ns+100000000});
    }
};
struct WallStopAdmission {
    WitnessedPedestrian input;
    Time service_ns, release, sequence, checked_ns, request_expiry_ns=0, current_state_ns=0, scheduled_ns=0;
};
struct WallStopReleasePhases {
    Time controller, management_after_controller;
    std::optional<Time> power_after_management;
    bool poll_on_controller_grid=false;
    std::optional<Time> drive_before_management;
};
struct WallReport {
    Report native;
    Time initial=0,protected_at=0;
    bool failed=false;
    std::string reason;
};
// New INIT in a new domain. Exactly one thread mutates the native actors and
// response/EV models. Each service call executes at NOW once, never replays old
// ECU jobs. Receipt parsing/blocking IO belongs outside this owner.
class WallRig {
public:
    WallRig(Scope scope,std::uint32_t actor,Time initial,Time model_initial=0,Time model_step=10000000,Time hv_dependency_ns=30000000,unsigned endurance_seconds=0);
    ~WallRig();
    WallRig(const WallRig&)=delete;
    WallRig& operator=(const WallRig&)=delete;
    void request_profile(std::vector<RequestPhase> profile);
    void enable_continuous_stop(std::optional<WallStopReleasePhases> phases={});
    const std::vector<WallStopAdmission>& stop_requests() const;
    unsigned write_stop_transport(std::ostream&) const;
    void execution_watch(WallExecutionWatch* watch);
    WallReport service(Time now,const std::optional<WallReceipt>& receipt={},
                       std::optional<WitnessedPedestrian> pedestrian={}, Time state_received_ns=0);
    std::optional<WallStopAdmission> stop_admission(unsigned epoch=42) const;
    bool ready_for_rejoin(Time now) const;
    void reinitialize(std::uint32_t application,Time now);
    std::array<simulation::LeafStartupObservation,5> startup_observations() const;
    std::optional<vecu::DriveFaultObservation> drive_fault_observation() const;
    void protect(const char* reason);
private:
    std::unique_ptr<FunctionalRig::Native> native_;
    Scope scope_;
    std::uint32_t actor_;
    Time model_initial_=0;
    Time model_step_=10000000;
    Time horizon_ms_=10000;
    Time initial_,last_=0,last_frame_=0,last_source_=0;
    std::thread::id owner_=std::this_thread::get_id();
    std::string failure_;
};
}
