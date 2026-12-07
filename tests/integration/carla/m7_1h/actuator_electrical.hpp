#pragma once
#include "async_leaf_owner.hpp"
#include "brake_pressure_response.hpp"
#include "drive_sil_plant.hpp"
#include "ev_power_model.hpp"
#include "steering_response.hpp"
#include "solver_work.hpp"
#include <iosfwd>
#include <memory>
#include <string>

namespace stratadrive::m7_external {
using Time=std::uint64_t;
using Wheel=battery::ModelMeasurement<double>;
struct ElectricalAudit {
    Time begin=0,end=0,wheel_source=0,wheel_oldest=0;
    double wheel_rad_s=0,torque_nm=0,mechanical_j=0,total_mechanical_j=0,soc=0,balance_j=0;
    double motor_loss_j=0,auxiliary_j=0,ohmic_j=0,capacitor_delta_j=0,circuit_loss_j=0,chemical_j=0;
};
enum class PlantExecution { Zoh, CoupledObservedWork, DeferredObservedWork, CarlaObservedWork, CoupledLatchedWork };
// Two explicit coordinates, never an offset conversion. `work` retains CARLA
// model time and raw solver dt. The other times are original host acquisitions.
// The coil witness is sampled by the one response owner before physics starts.
struct CarlaWork {
    SolverWork work;
    Time applied=0, acquired_begin=0, acquired_end=0, oldest=0, coil_source=0;
    power::CoilCommand coils{};
};
// The simulation-time rig calls this typed port at the same native service
// boundaries for the local fixture and the single remote plant owner.
class PlantPort {
public:
    virtual ~PlantPort() = default;
    using Outputs = std::array<std::optional<simulation::OwnerActuation>,5>;
    virtual bool step(Time,const std::optional<Wheel>&,const Outputs&,std::uint32_t,bool)=0;
    virtual const std::optional<simulation::OwnerSensors>& sensors() const=0;
    virtual const ElectricalAudit& audit() const=0;
    virtual bool ok() const=0;
    virtual const std::string& error() const=0;
    virtual Time last_success() const=0;
    virtual bool begin_work_frame(const SolverWork&)=0;
    virtual bool finish_work_frame(Time)=0;
    virtual void commit_work_frame()=0;
    virtual void complete_boundary(Time,Time,const Outputs&,std::uint32_t,bool) {commit_work_frame();}
    virtual void abort_work_frame()=0;
    virtual Time electrical_time() const=0;
    virtual Time electrical_acquisition() const=0;
    virtual Time applied_coil_source() const=0;
    virtual power::CoilCommand applied_coils() const=0;
    virtual bool advance_actuators(Time,const std::optional<Wheel>&,const Outputs&,std::uint32_t,bool)=0;
    virtual bool settle_observed_frame(const SolverWork&)=0;
    virtual bool settle_carla_frame(const CarlaWork&)=0;
    virtual bool prepare_wall_rejoin(std::uint32_t,std::uint32_t)=0;
    virtual bool electrical_ok() const=0;
    virtual bool begin_terminal_response()=0;
};
std::unique_ptr<PlantPort> attach_remote_plant(int descriptor,Time start,std::uint32_t application);
void serve_remote_plant(int descriptor);
void audit_latched_plant(const char* directory,std::ostream& output);
// Separate M7 test owner: actuator response + circuit/battery, NO motion model.
// Values reuse the named M6 functional fixture, not CARLA/OEM calibration.
// Legacy mode uses beginning-speed ZOH prediction. Both observed-work modes
// use one EvPowerModel and no ZOH. Deferred mode has separate response/energy
// cursors and historical coils; all public operations still have ONE mutation
// owner. An IO thread must hand off receipts, never mutate this model directly.
class ActuatorElectrical final : public PlantPort {
public:
    ActuatorElectrical(Time start,std::uint32_t first_application,bool solver_work=false);
    ActuatorElectrical(Time start,std::uint32_t first_application,PlantExecution execution,Time model_start=0,Time model_step=10000000);
    ~ActuatorElectrical() override;
    ActuatorElectrical(const ActuatorElectrical&)=delete;
    ActuatorElectrical& operator=(const ActuatorElectrical&)=delete;
    // wheel must be an acquisition at/before the interval BEGIN. End samples
    // cannot retrospectively drive the EV step. Faults latch; no partial commit.
    bool step(Time now,const std::optional<Wheel>& wheel,
              const std::array<std::optional<simulation::OwnerActuation>,5>& outputs,
              std::uint32_t released_application,bool protect=false);
    const std::optional<simulation::OwnerSensors>& sensors() const {return sensors_;}
    const ElectricalAudit& audit() const {return audit_;}
    bool ok() const {return error_.empty() && electrical_error_.empty();}
    const std::string& error() const {return error_.empty()?electrical_error_:error_;}
    Time last_success() const;
    bool begin_work_frame(const SolverWork& work);
    // Energy-only settlement of original completed physics. Uses the coils
    // fixed at the physical boundary, with no synthetic actuator samples.
    bool settle_latched_work(const SolverWork&,const power::CoilCommand&);
    void rollback_pending_work();
    bool finish_work_frame(Time end);
    void commit_work_frame();
    void abort_work_frame();
    double settled_work() const;
    Time electrical_time() const;
    // Single owner, separate progress: response needs no solver receipt. The
    // caller supplies one declared clock domain; this is NOT a wall/sim mapping.
    // Cached electrical/wheel measurements retain their original timestamps.
    bool advance_actuators(Time now,const std::optional<Wheel>& wheel,
        const std::array<std::optional<simulation::OwnerActuation>,5>& outputs,
        std::uint32_t released_application,bool protect=false);
    // Atomic electrical-only commit using historical applied coils. Never rolls
    // back response state. Bad/replayed/missing-history work latches an energy
    // fault; subsequent actuator steps continue terminal protection, no rearm.
    bool settle_observed_frame(const SolverWork& work);
    // Arm a higher application at the guarded stationary wall barrier. The
    // actuator protection stays active until the actual new RunLease release.
    bool prepare_wall_rejoin(std::uint32_t retired,std::uint32_t next);
    bool settle_carla_frame(const CarlaWork& frame);
    Time electrical_acquisition() const;
    Time applied_coil_source() const;
    // Irreversible Host terminal selection for the remote CARLA fixture.
    bool begin_protected_power(Time selected);
    bool settle_carla_frame(const CarlaWork& frame, Time applied_protection_sample);
    const vecu::PowerControlOutput* terminal_power() const;
    const std::optional<power::SensorSnapshot>& terminal_observation() const { return terminal_sensor_; }
    Time terminal_tick() const { return terminal_tick_; }
    bool actuators_ok() const {return error_.empty();}
    bool electrical_ok() const {return error_.empty() && electrical_error_.empty();}
    // One-way terminal handoff after a committed coupled frame. Keeps the same
    // response/EV state; no new work or normal authority belongs to this branch.
    bool begin_terminal_response();
    std::size_t pending_intervals() const {return history_count_;}
    power::CoilCommand applied_coils() const;
private:
    struct State;
    bool fail(const char* reason);
    bool settle(State& candidate,Time end,const power::CoilCommand& coils);
    bool settle_latched_energy(const SolverWork&,const power::CoilCommand&);
    bool advance_response(State& candidate,Time now,const std::optional<Wheel>& wheel,
        const std::array<std::optional<simulation::OwnerActuation>,5>& outputs,
        std::uint32_t released,bool protect,simulation::OwnerSensors& measured);
    bool fail_electrical(const char* reason);
    void capture_electrical(State& candidate,simulation::OwnerSensors& measured);
    std::unique_ptr<State> state_;
    std::unique_ptr<State> checkpoint_;
    std::optional<simulation::OwnerSensors> sensors_;
    ElectricalAudit audit_{};
    ElectricalAudit checkpoint_audit_{};
    std::string error_;
    std::string electrical_error_;
    bool deferred_=false,protection_latched_=false,terminal_=false;
    bool carla_=false,latched_=false;
    std::uint32_t pending_release_=0;
    Time carla_step_=10000000;
    std::optional<vecu::PowerController> terminal_controller_;
    std::optional<power::SensorSnapshot> terminal_sensor_;
    Time terminal_selection_=0,terminal_tick_=0,terminal_coil_source_=0,last_unsafe_power_ns_=0;
    Time acquired_=0,dependency_=0,last_applied_=0;
    std::optional<Wheel> last_wheel_;
    struct CoilInterval {Time begin=0,end=0;power::CoilCommand coils{};};
    // Bounded applied-output history, not a freshness allowance. Overflow
    // invalidates further electrical settlement; protective response continues.
    std::array<CoilInterval,128> history_{};
    std::size_t history_head_=0,history_count_=0;
};
} // namespace stratadrive::m7_external
