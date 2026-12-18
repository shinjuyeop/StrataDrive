#include "fixture_placement.hpp"
#include "planning_tap.hpp"
// Opt-in Host adapter. Eight real participants; no pilot grants or synthetic feedback.
#include "adapter_transport.hpp"
#include "plant_io.hpp"
#include "process_leaf.hpp"
#include "owner_trace_file.hpp"
#include "m4_owner_network.hpp"
#include "energy_scenario.hpp"
#include "role_proof.hpp"
#include "speed_request.hpp"
#include "../carla/m7_1f/native_export.hpp"
#include "remote_leaf_endpoint.hpp"
#include "remote_zone_endpoint.hpp"
#include "run_lease_issuer.hpp"
#include "epoch_store.hpp"
#include "bootstrap_journal.hpp"
#include "native_execution_watch.hpp"
#include "../runtime/leaf_can_bus.hpp"
#include "native_diagnostic_routes.hpp"
#include "native_continuity_service.hpp"
#include <filesystem>
#include <future>
#include <iostream>
#include <map>
#include "fixture_signals.hpp"
#include "pure_pursuit.hpp"
#include "owner_schedule.hpp"
#include <string_view>

namespace stratadrive::m12 { int run_carla_plant(const std::filesystem::path&,someip::test::FixtureSignals&); }
namespace fs=std::filesystem;
using namespace stratadrive;
using namespace stratadrive::someip;
namespace {
using Role=session::Role;
using Clock=simulation::m4_detail::Clock;
bool energy_enabled(){return std::getenv("STRATADRIVE_ENERGY_CYCLE")!=nullptr;}
bool no_charge(){const auto* p=std::getenv("STRATADRIVE_ENERGY_CYCLE");return p && std::string(p)=="no-charge";}
bool native_enabled(){return std::getenv("STRATADRIVE_NATIVE_WATCH")!=nullptr;}
bool three_enabled(){return std::getenv("STRATADRIVE_THREE_ECU")!=nullptr;}
bool diagnostics_enabled(){return std::getenv("STRATADRIVE_NATIVE_DIAGNOSTICS")!=nullptr;}
std::string boot_store(const fs::path& folder){const auto* p=std::getenv("STRATADRIVE_BOOTSTRAP_STORE_ROOT");return p?std::string(p):(folder/"bootstrap-incidents").string();}
bool service_fault(const std::string_view& name){const auto* value=std::getenv("STRATADRIVE_SERVICE_FAULT");return value && name==value;}
unsigned fault_zone(){return std::getenv("STRATADRIVE_FAULT_REAR")?1:0;}
bool fifo_enabled(){return std::getenv("STRATADRIVE_NATIVE_FIFO")!=nullptr;}
std::uint64_t run_duration(){const auto* v=std::getenv("STRATADRIVE_NATIVE_DURATION_MS");return v?std::stoull(v)*kMs:9000*kMs;}
// Local stop observation only. The controller and execution monitor keep
// their independent deadlines, and the outer run limit still applies.
constexpr central::NormalStopConfig fixture_stop{};
constexpr auto stop_observation_ns =
    fixture_stop.braking_timeout_ns + fixture_stop.shutdown_timeout_ns + 500*kMs;

// Fixture observation duration only; no control/protection/lease deadline changes.
std::uint64_t service_hold_ns() {
    static const auto value=[] {
        const auto* text=std::getenv("STRATADRIVE_SERVICE_HOLD_MS");
        const auto ms=text?std::stoull(text):500ULL;
        if(ms<500 || ms>60000 || (text && !std::getenv("STRATADRIVE_DIAGNOSTIC_SERVICE")))throw std::invalid_argument("service hold range/profile");
        return ms*kMs;
    }();
    return value;
}
std::uint64_t service_extra_ns(){return 2*(service_hold_ns()-500*kMs);}
std::size_t service_trace_capacity(){return 196608+static_cast<std::size_t>(service_extra_ns()/kMs)*16;}
struct NativeIteration {
    simulation::NativeExecutionWatch* watch;std::optional<std::size_t> job;std::uint64_t cpu;
    NativeIteration(simulation::NativeExecutionWatch* w,std::uint64_t requested):watch(w),cpu(w?w->m4_cpu():0){if(w)job=w->begin(requested);}
    void finish(){if(watch){watch->finish(job,cpu);watch=nullptr;}}
    ~NativeIteration(){finish();}
};
constexpr remote::ClockAgreement agreement{kDomain,kDomain,0,0,true};
// Test orchestration metadata only. The plant publishes the original recorded
// sample time; a non-RT observer writes the prerequisite marker off its runnable.
class PhysicalPrerequisite {
    std::atomic<std::uint64_t> source_{0};std::atomic<bool> stop_{false},failed_{false};std::thread writer_;
public:
    explicit PhysicalPrerequisite(const fs::path& folder) {
        if(diagnostics_enabled())writer_=std::thread([this,folder] {
            try {
                simulation::NativeExecutionWatch::configure_thread(stratadrive::someip::test::auxiliary_io_cpu(),0);
                while(!stop_ && !source_.load(std::memory_order_acquire))std::this_thread::sleep_for(std::chrono::milliseconds(1));
                if(const auto source=source_.load(std::memory_order_acquire)) {std::ofstream out(folder/"diagnostic-physical-normal");out<<source<<'\n';if(!out)failed_=true;}
            } catch(...) {failed_=true;}
        });
    }
    void observe(std::uint64_t ns) {source_.store(ns,std::memory_order_release);}
    bool failed() const {return failed_.load();}
    ~PhysicalPrerequisite(){stop_=true;if(writer_.joinable())writer_.join();}
};
using Trace=someip::test::Trace;
struct Owners final:session::CoordinatorPort {
    someip::test::FixtureSignals& signals;
    const Ecu ecu;const bool remote,three;const unsigned zi;const fs::path folder;const std::string tag;
    Clock clock{true};transport::RunGate gate;std::array<transport::RunGate,5> leaf_gates;
    std::array<transport::ZoneLink,2> zones;std::array<transport::LeafLink,5> leaves;
    std::array<runtime::LatestSnapshot<simulation::OwnerSensors>,8> sensors;
    std::array<runtime::LatestSnapshot<simulation::OwnerActuation>,5> outputs;
    simulation::BmsGateChannel bms;
    central::AsyncCoordinatorPort port{clock,gate,zones[0],zones[1],central::CommandRenewal::Host10ms};central::VehicleCoordinator core{port,{true,central::CommandRenewal::Host10ms}};
    std::array<std::unique_ptr<zone::AsyncZoneOwner>,2> zone;
    std::array<std::unique_ptr<simulation::m4_detail::ZoneSession>,2> zone_session;
    std::array<std::unique_ptr<simulation::AsyncLeafOwner>,5> leaf;
    simulation::m4_detail::CentralIngress ingress{port,clock,sensors[7]};
    session::SessionLinks links;
    std::array<std::unique_ptr<simulation::SessionOwnerLoop>,8> sessions;
    std::array<std::unique_ptr<simulation::RemoteLeafEndpoint>,5> remote_leaf;
    std::unique_ptr<simulation::RemoteZoneEndpoint> remote_zone;
    Transport& net;PlantIO io;
    m12::RoleWriter proof{folder,remote?zi:7};
    struct DeliveredActual {
        std::size_t actuator;
        can::ActuatorMetadata metadata;
        m12::Packet packet;
    };
    m7_functional::DeliveredCapture<DeliveredActual> captured;
    const bool controller100=std::getenv("STRATADRIVE_CARLA_PLANT") && std::getenv("STRATADRIVE_M12_CONTROLLER_HZ") &&
        std::string_view(std::getenv("STRATADRIVE_M12_CONTROLLER_HZ"))=="100";
    const std::string_view controller_wait_mode=std::getenv("STRATADRIVE_M12_CONTROLLER_INPUT_WAIT") ?
        std::getenv("STRATADRIVE_M12_CONTROLLER_INPUT_WAIT") : "0";
    const bool controller_late_input=controller100 && controller_wait_mode=="2";
    const bool controller_input_wait=controller_late_input || (controller100 && controller_wait_mode=="1");
    central::SpeedRequest speed{.355, false, controller100 ? central::SpeedPI::Profile::CarlaWall100Hz : std::getenv("STRATADRIVE_CARLA_PLANT")
        ? central::SpeedPI::Profile::CarlaWall : central::SpeedPI::Profile::Reference};
    std::unique_ptr<central::PurePursuit> pursuit;
    double target_mps=.5;
    uint64_t speed_slot=0, input_wait_slot=0, in_speed_band_since=0;
    const std::uint64_t plateau_ns=std::getenv("STRATADRIVE_PLATEAU_MS")?std::stoull(std::getenv("STRATADRIVE_PLATEAU_MS"))*kMs:500*kMs;
    const uint64_t stationary_init_ns=std::getenv("STRATADRIVE_M12_STATIONARY_INIT_MS")
        ? std::stoull(std::getenv("STRATADRIVE_M12_STATIONARY_INIT_MS"))*kMs : 0;
    bool cruise_observed=false;
    std::optional<uint64_t> init_phase;

    std::unique_ptr<m12::PlanningTap> planner_tap;
    std::optional<central::AvailableForceEstimator> planner_force;
    void capture_feedback() {
        proof.state.enable=coordinator.plan().enable_ns;
        if(!coordinator.run_enabled())return; // a snapshot services RX; INIT owns the receiver clock
        const auto feedback=port.feedback();
        const auto capture=[&](unsigned i,const auto& m) {
            proof.state.actual[i]={};
            if(!m)return;
            auto original=captured.find([&](const auto& item){
                return item.packet.size && item.actuator==i && item.metadata.epoch==m->epoch &&
                       item.metadata.sequence==m->sequence && item.metadata.source_time_ns==m->source_time_ns;
            });
            if(!original)return;
            proof.state.actual[i]=original->packet;
            proof.state.causal[i]=m->causal_sequence;
            proof.state.normal[i]=m->origin==can::ActuatorOrigin::NormalPath &&
                (m->local_state==can::ActuatorLocalState::Normal || m->local_state==can::ActuatorLocalState::Degraded);
        };
        capture(0,feedback.front.steering_actual);capture(1,feedback.front.brake_actual);capture(2,feedback.rear.drive_actual);
        proof.state.armed=core.decision().normal_armed;
    }
    session::SessionCoordinator coordinator{*this};central::RunLeaseIssuer issuer{coordinator};
    struct Event {std::uint64_t ns;const char* name;std::uint32_t epoch;unsigned role;std::uint64_t value,deadline;};
    std::ofstream event_file;
    std::unique_ptr<runtime::AsyncEvidence<Event>> event_stream;
    void format_event(std::ostream& out,const Event& e){out<<e.ns<<','<<e.name<<','<<e.epoch<<','<<e.role<<','<<e.value<<','<<e.deadline<<'\n';}
    std::vector<Event> event_rows;bool event_overflow=false;Trace trace;
    transport_test::LeafCanBus::Links zone_can;
    std::unique_ptr<transport_test::LeafCanBus> can_bus;
    std::unique_ptr<someip::test::ProcessLeaves> processes;
    bool process_failed=false,replacement_started=false;
    std::uint32_t retired_leaf_epoch=0;
    std::uint32_t epoch=0,root_seq=0,vehicle_seq=0;std::uint64_t released=0,next_management=0,last_credit=0,vehicle_release=0,lifecycle_slot=0;
    std::uint64_t armed_ns=0,protected_ns=0,selected_ns=0,last_lease_expiry=0,actual_count=0,result_count=0,accepted_results=0;
    std::optional<remote::RunLease> pending_credit;
    unsigned credit_recipient=0;
    void service_credit(std::uint64_t t,bool drop_lease) {
        if(drop_lease || stop_credit || !gate.allows(epoch)) {pending_credit.reset();return;}
        const bool initial=!last_credit;
        if(!pending_credit && (initial || t-last_credit>=10*kMs)) {
            pending_credit=issuer.issue(t);
            if(!pending_credit)return;
            credit_recipient=0;
            last_credit=t;
            last_lease_expiry=pending_credit->expires_at_ns;
            event("credit-issued",7,pending_credit->sequence,last_lease_expiry);
        }
        if(!pending_credit)return;
        if(t>=pending_credit->expires_at_ns || pending_credit->plan.epoch!=epoch) {
            pending_credit.reset();
            fail("credit-distribution-expired");
            return;
        }
        // Acquire the first cohort together. During CARLA renewal keep one
        // immutable issued lease and send at most one peer per service turn.
        // Each peer's original gate continues to enforce its previous expiry.
        while(credit_recipient<7) {
            const auto peer=static_cast<Role>(credit_recipient++);
            if(!is_remote(peer))continue;
            emit(remote::OwnerMessage{Role::CentralIngress,peer,kDomain,*pending_credit});
            if(proof && !initial)break;
        }
        if(credit_recipient==7)pending_credit.reset();
    }
    std::uint64_t protection_token=0,release_acks=0;std::array<std::uint64_t,2> protection_sent{};bool stop_credit=false;
    std::map<std::uint64_t,transport::ZoneRequest> pending;
    std::optional<transport::ZoneRequest> last_request;
    std::map<std::pair<std::uint32_t,std::uint64_t>,std::uint64_t> diagnostic_pending;
    std::uint64_t diagnostic_sent=0,diagnostic_rejected=0,diagnostic_expired=0,diagnostic_late=0,pending_expired=0,state_violations=0,pre_init_rejected=0;
    std::uint64_t last_step=0,max_poll_gap=0;
    double max_validated_wheel_speed=0;std::uint64_t wheel_speed_samples=0,last_wheel_source=0;
    struct EnergyFeedback {std::uint64_t now,source;std::uint32_t epoch;double torque,speed,capability,charge;bool cap_present,charge_present;};
    std::vector<EnergyFeedback> energy_feedback;bool energy_feedback_overflow=false;const char* energy_phase=nullptr;
    int observed_regen=-1;
    bool freeze_normal=false,full_fixture_quiesced=false;std::array<remote::ProtectionReceipt,2> receipt;
    bool stop_requested=false;std::uint32_t stop_seq=0;std::uint64_t stop_started=0,stop_complete=0,last_stop=0;
    someip::test::StopRequestRelease stop_release;
    std::atomic<std::uint64_t> monitor_delay{0};
    std::unique_ptr<simulation::NativeExecutionWatch> watch;
    someip::test::NativeDiagnosticRoutes* diagnostic_routes{nullptr};
    void sample_diagnostics() {
        if(!diagnostic_routes)return;
        const auto observed=now();
        if(!remote)diagnostic_routes->central(coordinator,core,observed);
        else {
            diagnostic_routes->zone(zi,*zone[zi],gate.allows(zone[zi]->epoch()),remote_zone->diagnostic_evidence(),observed);
            for(unsigned i=0;i<5;++i)if(leaf[i])diagnostic_routes->leaf(i,*leaf[i],leaf_gates[i].allows(leaf[i]->epoch()),remote_leaf[i]->diagnostic_evidence(),observed);
        }
    }
    void start_watch() {
        if(!native_enabled()) {
            if(std::getenv("STRATADRIVE_SPLIT_OWNER_IO")) {
                const int priority=std::getenv("STRATADRIVE_OWNER_FIFO")?(remote?18:11):0;
                simulation::NativeExecutionWatch::configure_thread(remote?(zi?7:2):1,priority);
                simulation::runtime_support::ThreadInfo actual;actual.capture();
                std::ofstream out(folder/(tag+".owner.runtime.json"));actual.write_json(out);
                check(static_cast<bool>(out),"owner placement write failed");
            }
            return;
        }
        const auto origin=now();
        // A surviving Zone spans both generations. Allocate slots through the
        // complete restart; each release still has its original 4ms deadline.
        const auto horizon=std::getenv("STRATADRIVE_PROCESS_REJOIN_WATCH") ? 16000*kMs : run_duration()+(three?2500*kMs:0);
        watch=std::make_unique<simulation::NativeExecutionWatch>((folder/"sil-io"/(ecu==Ecu::Central?"watch-central.bin":ecu==Ecu::Front?"watch-front.bin":"watch-rear.bin")).string(),remote?zi:7,origin,horizon,fifo_enabled(),[this](std::uint32_t e){
            gate.close();for(auto& g:leaf_gates)g.close();for(auto& z:zones)z.protection.request(e);for(auto& l:leaves)l.protection.request(e);
        },[this]{if(const auto delay=monitor_delay.exchange(0))simulation::runtime_support::sleep_until(now()+delay);});
        simulation::NativeExecutionWatch::configure_thread(remote?(zi?7:2):1,fifo_enabled()?(remote?18:11):0);watch->owner_info.capture();
    }
    ~Owners(){
    if(!remote && energy_enabled()) {
        std::ofstream f(folder/(tag+".energy-feedback.csv"));f<<"ns,source_ns,epoch,torque_nm,wheel_speed_rad_s,capability_nm,charge_w,cap_present,charge_present\n";
        for(const auto& e:energy_feedback)f<<e.now<<','<<e.source<<','<<e.epoch<<','<<e.torque<<','<<e.speed<<','<<e.capability<<','<<e.charge<<','<<e.cap_present<<','<<e.charge_present<<'\n';
    }

        if(watch)watch->write((folder/(tag+".native")).string());
        if(event_stream)event_stream->finish();
        else {
            std::ofstream events(folder/(tag+".events.csv"));events<<"ns,event,epoch,role,value,deadline\n";
            for(const auto& e:event_rows)format_event(events,e);
        }
    }
    explicit Owners(someip::test::FixtureSignals& files,Ecu e,Transport& n,const fs::path& d,const std::string& label,someip::test::NativeDiagnosticRoutes* diagnostic=nullptr):signals(files),ecu(e),remote(e!=Ecu::Central),three(three_enabled()),zi(e==Ecu::Rear?1:0),folder(d),tag(label),net(n),io((d/"sil-io"/"plant.bin").string()),trace(d/(tag+".transport.csv"),energy_enabled() || std::getenv("STRATADRIVE_DIAGNOSTIC_SERVICE")?service_trace_capacity():65536),diagnostic_routes(diagnostic) {
        if(proof && !remote && std::getenv("STRATADRIVE_M12_LIVE_PLANNER")) {
            planner_tap=std::make_unique<m12::PlanningTap>(folder);
            double low=0,high=0;
            std::ifstream bounds(folder/"planner-load.txt");
            check(bool(bounds>>low>>high),"planner road load envelope");
            planner_force.emplace(central::AllocationConfig{},central::RoadLoadBounds{low,high});
        }
        if(proof && !remote){
            if(const auto target=std::getenv("STRATADRIVE_TARGET_MPS")) {
                target_mps=std::stod(target);
                check(target_mps==.5 || target_mps==1. || target_mps==2.,"CARLA speed outside declared ODD");
            }
            if(std::getenv("STRATADRIVE_M12_ROUTE")){
                std::ifstream file(folder/"route-points.txt");
                std::vector<central::RoutePoint> points;
                double x,y;
                while(file>>x>>y)points.push_back({x,y});
                check(file.eof() && points.size()>=2,"frozen route input");
                pursuit=std::make_unique<central::PurePursuit>(std::move(points),2.860470886230469,
                    controller100 ? central::PurePursuit::Profile::CarlaWall100Hz : central::PurePursuit::Profile::Reference);
            }
        }
        if(runtime::carla_streaming_enabled()){
            event_file.open(folder/(tag+".events.csv"));event_file<<"ns,event,epoch,role,value,deadline\n";
            event_stream=std::make_unique<runtime::AsyncEvidence<Event>>([this](const Event& e){format_event(event_file,e);});
        } else event_rows.reserve(std::getenv("STRATADRIVE_DIAGNOSTIC_SERVICE")?service_trace_capacity():65536);if(energy_enabled() && !remote)energy_feedback.reserve(2000);
        if(remote && std::getenv("STRATADRIVE_SOMEIP_VCAN")) {
            check(three,"SocketCAN profile requires separate Front and Rear Zones");
            if(std::getenv("STRATADRIVE_PROCESS_LEAVES")){
                check(!diagnostic_routes,"split Leaf diagnostic producer routes unavailable");
                processes=std::make_unique<someip::test::ProcessLeaves>(folder,tag,zi,trace);
            }else can_bus=std::make_unique<transport_test::LeafCanBus>("sdleaf",zone_can,leaves,
                zi?2:0,zi?5:2,trace);
        }
        std::array<transport::LeafLink*,5> ptr{};
        for(unsigned i=0;i<5;++i)ptr[i]=can_bus?&zone_can[i]:&leaves[i];
        if(remote || !three) {
            const unsigned z=remote?zi:1;
            zone[z]=std::make_unique<zone::AsyncZoneOwner>(z==0?zone::ZoneScope::Front:zone::ZoneScope::Rear,clock,gate,zones[z],ptr);
            zone[z]->transport_trace(&trace);
            zone_session[z]=std::make_unique<simulation::m4_detail::ZoneSession>(*zone[z],clock,sensors[z]);
            if(remote)remote_zone=std::make_unique<simulation::RemoteZoneEndpoint>(static_cast<Role>(zi),*zone_session[z],*zone[z],gate,zones[z],agreement);
            else sessions[1]=std::make_unique<simulation::SessionOwnerLoop>(Role::RearZone,*zone_session[1],links[1]);
            for(unsigned i=z==0?0:2;i<(z==0?2:5);++i) {
                if(processes)continue;
                simulation::LeafOwnerConfig leaf_config;
                if(service_extra_ns())leaf_config.input_event_capacity=12000+service_extra_ns()/kMs;
                leaf[i]=std::make_unique<simulation::AsyncLeafOwner>(static_cast<transport::Leaf>(i),clock,remote?leaf_gates[i]:gate,leaves[i],sensors[i+2],outputs[i],bms,leaf_config);
                leaf[i]->transport_trace(&trace);
                if(remote)remote_leaf[i]=std::make_unique<simulation::RemoteLeafEndpoint>(static_cast<Role>(i+2),*leaf[i],leaf_gates[i],leaves[i],agreement);
                else sessions[i+2]=std::make_unique<simulation::SessionOwnerLoop>(static_cast<Role>(i+2),*leaf[i],links[i+2]);
            }
        }
        if(!remote){sessions[7]=std::make_unique<simulation::SessionOwnerLoop>(Role::CentralIngress,ingress,links[7]);port.transport_trace(&trace);}
    }
    bool is_remote(Role role) const {return remote_role(role) || (three && owns_role(Ecu::Rear,role));}
    std::uint64_t leaf_commands(unsigned i) const {
        return processes?processes->commands(i):leaf[i]?leaf[i]->received_commands():0;
    }
    std::uint64_t command_count() const {std::uint64_t n=0;for(unsigned i=0;i<5;++i)n+=leaf_commands(i);return n;}

    void event(const char* name,unsigned role,std::uint64_t value=0,std::uint64_t deadline=0){Event e{now(),name,epoch,role,value,deadline};if(event_stream){if(!event_stream->append(e))event_overflow=true;}
        else if(event_rows.size()<event_rows.capacity())event_rows.push_back(e);else event_overflow=true;}
    std::uint64_t now_ns() noexcept override{return clock.now_ns();}
    bool quiesce_central() noexcept override {gate.close();core.request_protection(now());port.protect();return true;}
    bool commit_central(central::CoordinatorSession s) noexcept override {
        if(proof) {
            const auto* phase=std::getenv("STRATADRIVE_M12_WHEEL_PHASE");
            port.require_remote_wheel_headroom(phase && std::string_view(phase)=="1");
            if(!core.align_allocation_releases((s.enable_ns+3*kMs)%(10*kMs)))return false;
        }
        return core.start_session(s);
    }
    void protect_central() noexcept override{gate.close();core.request_protection(now());port.protect();}
    bool send(const session::Control& c) noexcept override {
        event("session-send",static_cast<unsigned>(c.role),static_cast<unsigned>(c.phase),c.plan.commit_deadline_ns);
        return is_remote(c.role)?net.send({Role::CentralIngress,c.role,kDomain,c}):links[static_cast<unsigned>(c.role)].controls.push(c);
    }
    std::uint32_t issue_epoch() {
        // Durable storage can block in fsync. No control authority exists yet;
        // finish it before enabling this generation's native execution guard.
        event("epoch-store-begin",7);
        const auto e=diagnostics::record_bootstrap(boot_store(folder),diagnostics::BootRole::Central,diagnostics::BootOperation::EpochIssue,
            [&]{return session::EpochStore((folder/"epochs").string()).issue();});
        event("epoch-store-return",7,e);return e;
    }
    void begin(std::uint32_t e){epoch=e;event("host-renewal-period",7,central::allocation_period(central::CommandRenewal::Host10ms),central::permission_support(central::CommandRenewal::Host10ms));check(coordinator.begin(e,now(),init_phase),"real session begin");event("epoch-issued",7,e);}
    std::array<std::uint64_t,5> physical_output_source{};
    void publish_physical_outputs() {
        for(unsigned i=0;i<5;++i)if(leaf[i])if(auto value=outputs[i].read())
            if(value->source_ns!=physical_output_source[i] && io.write_output(i,*value))
                physical_output_source[i]=value->source_ns;
    }
    void physical_io() {
        if(auto sample=io.read_sensors())for(auto& snapshot:sensors)snapshot.publish(*sample);
        publish_physical_outputs(); // retry only originals not yet transferred
        if(!remote && released)io.write_release(static_cast<std::uint32_t>(released));
    }
    void emit(const std::optional<remote::OwnerMessage>& m){
        if(m && std::holds_alternative<session::Ack>(m->payload)){const auto& a=std::get<session::Ack>(m->payload);if(a.accepted && a.phase==session::Phase::Initialize) {
            net.initialized_epoch[static_cast<unsigned>(a.role)].store(a.plan.epoch);
            // A received INIT is only a request. Retire old diagnostic timestamps
            // after this actual Zone owner initialized successfully at enable time.
            if(remote && a.role==static_cast<Role>(zi)){event("initialized-diagnostic-reset",zi,protected_ns,selected_ns);protected_ns=selected_ns=0;}
        }event("local-ack-produced",static_cast<unsigned>(a.role),static_cast<unsigned>(a.phase),a.accepted);}
        if(m && !net.send(*m))fail(net.overflow?"outbound-full":"outbound-unavailable");
    }
    void fail(const char* why) {
        if(!protected_ns){protected_ns=now();event(why,remote?zi:7);}
        if(remote){if(processes)processes->protect(epoch);remote_zone->lost();for(auto& e:remote_leaf)if(e)e->continuity_lost();}
        else {protect_central();if(coordinator.state()!=session::State::Failed)coordinator.cancel(now());}
    }
    void ack(const session::Ack& a) {
        const auto received=now();
        const auto result=coordinator.receive(a,received);
        event("session-ack",static_cast<unsigned>(a.role),static_cast<unsigned>(a.phase)*10+static_cast<unsigned>(result),a.plan.commit_deadline_ns);
        if(a.phase==session::Phase::Release && a.accepted && result==session::AckResult::Accepted){if(proof)proof.state.releases[static_cast<unsigned>(a.role)]=m12::packet({a.role,Role::CentralIngress,kDomain,a});release_acks|=1ULL<<static_cast<unsigned>(a.role);if(diagnostic_routes)diagnostic_routes->accepted_release(static_cast<unsigned>(a.role),a.plan.epoch,received);}
    }
    void receive(remote::OwnerMessage m) {
        if(remote) {
            if(const auto* c=std::get_if<session::Control>(&m.payload)) {
                event("control-received",static_cast<unsigned>(m.to),static_cast<unsigned>(c->phase),c->plan.epoch);
                if(retired_leaf_epoch && process_failed && c->phase==session::Phase::Prepare &&
                   c->plan.epoch>retired_leaf_epoch) {
                    processes->resume_replacement();
                    process_failed=false;
                    event("replacement-prepare",zi,retired_leaf_epoch,c->plan.epoch);
                    retired_leaf_epoch=0;
                }
                if(c->phase==session::Phase::Initialize){epoch=c->plan.epoch;pre_init_rejected=net.rejected;event("pre-init-binding-rejections",0,pre_init_rejected);}
            }
            if(m.to==static_cast<Role>(zi)) {
                const auto commands=command_count();const auto old_gate=gate.epoch();
                const auto rejected=remote_zone->rejected;
                const auto response=remote_zone->receive(m);
                if(remote_zone->rejected>rejected && remote_zone->expired==0 &&
                   (commands!=command_count() || old_gate!=gate.epoch()))++state_violations;
                emit(response);
            }
            else if(processes){
                try{if(!process_failed || std::getenv("STRATADRIVE_REJOIN_LEAF"))processes->receive(m);}
                catch(const std::exception& e){std::cerr<<e.what()<<'\n';process_failed=true;fail("process-leaf-channel-lost");}
            }else emit(remote_leaf[static_cast<unsigned>(m.to)-2]->receive(m));
        } else if(auto* a=std::get_if<session::Ack>(&m.payload))ack(*a);
        else if(auto* r=std::get_if<transport::TxResult>(&m.payload)) {
            const auto key=std::make_pair(r->epoch,r->token);
            if(auto it=diagnostic_pending.find(key);it!=diagnostic_pending.end()) {
                check(!r->accepted,"diagnostic invalid command accepted");
                if(now()>=it->second){++diagnostic_late;++diagnostic_expired;}else ++diagnostic_rejected;
                diagnostic_pending.erase(it);event("diagnostic-result",0,r->token,r->source_ns);return;
            }
            // Late diagnostic replies remain negative evidence, never current control results.
            if(r->token>=1000000000ULL){check(!r->accepted,"late invalid accepted");++diagnostic_late;return;}
            ++result_count;if(r->accepted)++accepted_results;
            if(auto it=pending.find(r->token);it!=pending.end()) {
                event("result",0,r->token,it->second.deadline_ns);pending.erase(it);
            }
            if(!zones[static_cast<unsigned>(m.from)].results.push(*r))fail("result-overflow");
        } else if(auto* f=std::get_if<transport::Feedback>(&m.payload)) {
            if(const auto* frame=std::get_if<can::BmsFrame>(f))if(const auto message=can::decode_bms_frame(*frame))
                if(const auto* status=std::get_if<can::BmsPowerStatus>(&message->content)) {
                    transport::TransportTraceRow row;row.stage="power-owner-ingress";row.time_ns=now();row.epoch=message->epoch;
                    row.peer=message->sequence;row.token=message->causal_sequence;row.operation=-1;
                    row.original_source_ns=message->source_time_ns;row.payload_source_ns=status->accepted_request_source_time_ns;trace.record(row);
                }
            if(energy_enabled())if(const auto* frame=std::get_if<can::DriveFrame>(f)) {
                const auto actual=can::decode_drive_frame(*frame);
                if(actual && actual->regen_capability)event("wire-capability",7,actual->regen_capability->source_time_ns,actual->regen_capability->input_time_ns);
            }
            if(proof && f->index()<3) {
                // Keep the same 32 delivery positions, including frames without
                // Actual metadata. Select only the receiver's current identity.
                const auto meta=m12::metadata(*f);
                if(meta)captured.delivered(DeliveredActual{f->index(),*meta,m12::packet(m)});
                else captured.delivered({});
            }
            ++actual_count;if(!zones[static_cast<unsigned>(m.from)].feedback.push(*f))fail("feedback-overflow");
        } else if(auto* a=std::get_if<remote::ProtectionAck>(&m.payload)) {
            const unsigned z=static_cast<unsigned>(m.from);
            if(z<2 && receipt[z].receive(m,now())) {
                zones[z].protection.selected.store(epoch);event("remote-protection-selected",z,a->selected_ns,a->request.deadline_ns);
            }
        }
    }
    void step(bool drop_commands=false,bool drop_results=false,bool drop_status=false,bool drop_lease=false,bool corrupt_can=false) {
        const auto observed=now();if(last_step)max_poll_gap=std::max(max_poll_gap,observed-last_step);last_step=observed;
        physical_io();
        someip::test::IngressTurn ingress_turn;
        if(!remote)ingress_turn.drain(net,[this](const auto& message){receive(message);});
        if(watch){watch->epoch(epoch);if(watch->faulted())fail("native-watch-protection");}
        if(net.overflow)fail("transport-overflow");
        if(remote) {
            // This priority path remains active even when normal receive consumption stops.
            emit(remote_zone->poll());
            if(can_bus && !can_bus->service(epoch,corrupt_can))fail("socketcan-transport-failed");
            if(processes)processes->observe_protection(leaves);
            const auto replacement=std::getenv("STRATADRIVE_REJOIN_LEAF");
            if(replacement && zi==fault_zone() && process_failed && protected_ns && !gate.allows(epoch)) {
                if(!replacement_started && signals.exists(folder/"replace-dead-leaf")) {
                    processes->replace_dead(folder,tag+"-replacement",replacement);
                    replacement_started=true;
                }
                if(replacement_started && !retired_leaf_epoch && processes->replacement_ready()) {
                    retired_leaf_epoch=epoch;
                    signals.mark(folder/"replacement-ready");
                }
            }
            if(processes && (!process_failed || std::getenv("STRATADRIVE_REJOIN_LEAF")))try {
                processes->service(leaves,[this](const remote::OwnerMessage& message){emit(message);},corrupt_can);
            }catch(const std::exception& e){
                std::cerr<<e.what()<<'\n';process_failed=true;fail("process-leaf-channel-lost");
                transport::TransportTraceRow row;row.stage="socketcan-link-failed";row.time_ns=now();row.epoch=epoch;row.outcome=-1;trace.record(row);
            }
            for(auto& e:remote_leaf)if(e)emit(e->poll());
            if(can_bus && !can_bus->service(epoch,corrupt_can))fail("socketcan-transport-failed");
            publish_physical_outputs(); // publish this turn before sleeping for ingress
            if(zone[zi]->faulted() && !protected_ns){protected_ns=now();event("local-protection-service",zi,observed,protected_ns);event("local-protection",zi,remote_zone->lease_fault(),remote_zone->last_lease_expiry);
                for(unsigned i=0;i<5;++i){
                    if(leaf[i])event("leaf-first-fault",i+2,leaf[i]->fault_code());
                    else if(processes && (zi==0 ? i<2 : i>=2)){
                        const auto sample=processes->fault(i);
                        event("leaf-first-fault",i+2,static_cast<std::uint32_t>(sample),sample>>32);
                    }
                }}
            if(zone[zi]->protected_selected() && !selected_ns){selected_ns=now();event("leaf-protection-selected",zi);}
            while(auto r=zones[zi].results.pop()) {
                event("result-produced",0,r->token,r->source_ns);
                if(epoch==3 && zi==0 && service_fault("stop-ack-loss") && r->operation==transport::Operation::Stop)event("service-stop-ack-omitted",zi,r->token,r->source_ns);
                else if(!drop_results)emit(remote::OwnerMessage{static_cast<Role>(zi),Role::CentralIngress,kDomain,*r});
            }
            while(auto f=zones[zi].feedback.pop()){
                if(epoch==3 && zi==0 && service_fault("actual-loss") && signals.exists(folder/"service-fault-inject") && std::holds_alternative<can::BrakeFrame>(*f))event("service-actual-omitted",zi);
                else if(!drop_status)emit(remote::OwnerMessage{static_cast<Role>(zi),Role::CentralIngress,kDomain,*f});
            }
            return;
        }
        for(unsigned i=0;i<8;++i)if(sessions[i])sessions[i]->step();
        for(auto& l:links)while(auto a=l.acks.pop())ack(*a);
        coordinator.poll(now());
        if(coordinator.run_enabled()) {
            const auto t=now();const auto plan=coordinator.plan();
            constexpr auto management_phase=4*kMs;
            if(!released){released=epoch;gate.release(epoch);next_management=plan.enable_ns+10*kMs+management_phase;event("all-eight-released",7,release_acks);}
            if(!proof || !last_credit)service_credit(t,drop_lease);
            const bool due=t>=next_management;
            if(stop_requested && stop_release.due(plan.enable_ns,t,due) && !(epoch==3 && last_stop && service_fault("stop-request-loss"))) {
                const auto accepted=core.receive_stop({{epoch,stop_seq++,t,t+60*kMs},.02},now());
                check(accepted==central::CoordinatorReceive::Accepted,"normal stop request rejected");last_stop=t;
                event("stop-root-issued",7,t,t+60*kMs);
            }
            const auto slot=t>=plan.enable_ns+management_phase?(t-plan.enable_ns-management_phase)/(20*kMs)+1:0;
            if(!stop_requested && !freeze_normal && due && slot!=lifecycle_slot){lifecycle_slot=slot;core.receive_lifecycle({{epoch,root_seq++,t,t+60*kMs},can::BmsPowerAction::Enable},now());}
            const auto allocation_release=plan.enable_ns+((t-plan.enable_ns)/(10*kMs))*(10*kMs);
            if(proof && !stop_requested && !freeze_normal && core.decision().normal_armed) {
                if(!speed_slot && t>=core.next_allocation_ns() && port.remote_inputs_ready(core.next_allocation_ns(),t)) {
                    check(speed.start_session(epoch,plan.enable_ns),"initialize CARLA SpeedRequest");
                    if(pursuit)check(pursuit->start_session(epoch,plan.enable_ns),"initialize CARLA PurePursuit");
                    speed_slot=t;
                    if(controller100)event("carla-controller-period",7,speed.period_ns(),speed_slot);
                }
                if(speed_slot && t>=speed_slot) {
                    const auto feedback=port.feedback();
                    const auto permission=port.current_permission();
                    const auto grant=permission?std::get_if<can::BmsDriveGrant>(&permission->message.content):nullptr;
                    const bool allowed=core.decision().management.normal_allowed && grant &&
                        permission->message.epoch==epoch && grant->permission==can::BmsDrivePermission::AllowNormal &&
                        t<grant->expires_at_ns;
                    if(t-speed_slot>=speed.period_ns()) {fail("carla-speed-missed-release");return;}
                    const auto sampled_pose=controller100 && pursuit ? proof.route_pose() : std::nullopt;
                    const auto& previous=speed.success_observation();
                    const auto& drive_actual=feedback.rear.drive_actual;
                    bool held=false;
                    bool wait_for_input=false;
                    std::uint64_t held_wheel_source=0;
                    std::optional<std::uint64_t> late_observation;
                    if(controller100 && previous && allowed && drive_actual && drive_actual->wheel_speed) {
                        const auto wheel=*drive_actual->wheel_speed;
                        const auto old=*previous->input.wheel_speed;
                        const bool same_wheel=wheel.source_time_ns==old.source_time_ns && wheel.value_rad_s==old.value_rad_s;
                        bool same_pose=false, usable_pose=!pursuit;
                        if(sampled_pose && pursuit->last_pose()) {
                            const auto& pose=*sampled_pose;
                            const auto& last=*pursuit->last_pose();
                            same_pose=pose.frame==last.sequence && pose.source_ns==last.source_ns &&
                                pose.x_m==last.x_m && pose.y_m==last.y_m && pose.yaw_rad==last.yaw_rad;
                            usable_pose=(same_pose || (pose.frame>last.sequence && pose.source_ns>last.source_ns)) &&
                                pose.source_ns<=speed_slot && speed_slot-pose.source_ns<=30*kMs;
                        }
                        held=usable_pose && (same_wheel || same_pose) && (same_wheel || wheel.source_time_ns>old.source_time_ns) &&
                            wheel.source_time_ns<=speed_slot && speed_slot-wheel.source_time_ns<=30*kMs;
                        held_wheel_source=wheel.source_time_ns;
                        if(controller_input_wait) {
                            // Require monotonically newer original inputs on both channels.
                            if(!same_wheel && wheel.source_time_ns<=old.source_time_ns) {
                                fail("carla-speed-wheel-order");return;
                            }
                            const auto pose_source=sampled_pose ? sampled_pose->source_ns : wheel.source_time_ns;
                            const bool pose_order=!pursuit || (sampled_pose && pursuit->last_pose() &&
                                (same_pose || (sampled_pose->frame>pursuit->last_pose()->sequence &&
                                 pose_source>pursuit->last_pose()->source_ns)));
                            if(!pose_order) {fail("carla-speed-pose-order");return;}
                            const auto decision=central::carla_controller_input(speed_slot,t,wheel.source_time_ns,
                                pose_source,!same_wheel && !same_pose,input_wait_slot==speed_slot,controller_late_input);
                            if(decision==central::CarlaControllerInput::Invalid) {fail("carla-speed-input-age");return;}
                            wait_for_input=decision==central::CarlaControllerInput::Wait;
                            held=decision==central::CarlaControllerInput::Hold;
                            if(held && t-old.source_time_ns>30*kMs) {fail("carla-speed-held-wheel-age");return;}
                            if(wait_for_input && input_wait_slot!=speed_slot) {
                                input_wait_slot=speed_slot;
                                const auto wait_ns=controller_late_input ? central::carla_late_input_wait_ns :
                                    central::carla_controller_input_wait_ns;
                                event("carla-controller-input-wait",7,speed_slot,speed_slot+wait_ns);
                            }
                            if(decision==central::CarlaControllerInput::Ready && wheel.source_time_ns>speed_slot)
                                late_observation=t;
                            held_wheel_source=old.source_time_ns;
                        }
                    }
                    if(held) {
                        if(!speed.hold_release(speed_slot) || (pursuit && !pursuit->hold_release(speed_slot))) {
                            fail("carla-controller-hold");return;
                        }
                        event("carla-controller-held",7,speed_slot,held_wheel_source);
                    } else if(!wait_for_input) {
                        // The M11 EKF requires ten real stationary GNSS fixes after its 250ms start interval.
                        // This fixed fixture dwell holds a zero speed request without giving AI authority.
                        const auto target=speed_slot<plan.enable_ns+stationary_init_ns ? 0.0 : target_mps;
                        auto result=speed.step_derived(speed_slot,target,feedback.rear.drive_actual,allowed,std::nullopt,late_observation);
                        const auto diagnose=[&] {
                            const auto& drive=feedback.rear.drive_actual;
                            event("speed-wheel-source",7,drive && drive->wheel_speed ? drive->wheel_speed->source_time_ns : 0,speed_slot);
                            event("speed-grant-source",7,permission ? permission->message.source_time_ns : 0,grant ? grant->expires_at_ns : 0);
                            event("speed-grant-allowed",7,allowed,core.decision().management.normal_allowed);
                        };
                        if(!result) {
                            diagnose();
                            event("speed-generation-reason",7,static_cast<unsigned>(speed.fault()),t);
                            fail("carla-speed-generation");return;
                        }
                        if(pursuit){
                            const auto pose=controller100 ? sampled_pose : proof.route_pose();
                            const auto& drive=feedback.rear.drive_actual;
                            if(!pose || !drive || !drive->wheel_speed || !allowed){
                                diagnose();event("speed-pose-source",7,pose ? pose->source_ns : 0,speed_slot);
                                fail("carla-route-input");return;
                            }
                            central::RoutePose input{epoch,pose->frame,pose->source_ns,pose->x_m,pose->y_m,pose->yaw_rad};
                            const auto lateral=pursuit->step(speed_slot,input,.355*drive->wheel_speed->value_rad_s,
                                std::numeric_limits<double>::infinity(),std::nullopt,late_observation);
                            if(!lateral){
                                diagnose();event("speed-pose-source",7,input.source_ns,speed_slot);
                                fail("carla-route-rejected");return;
                            }
                            result->request.curvature_inv_m=lateral->curvature_inv_m;
                            result->input.source_time_ns=std::min(result->input.source_time_ns,input.source_ns);
                            result->input.expires_at_ns=std::min(result->input.expires_at_ns,input.source_ns+60*kMs+1);
                            result->request.expires_at_ns=std::min(result->request.expires_at_ns,result->input.expires_at_ns);
                            event("carla-route-source",7,input.sequence,input.source_ns);
                        }
                        const auto received=core.receive_vehicle(result->request,t,result->input);
                        if(received!=central::CoordinatorReceive::Accepted) {
                            diagnose();
                            event("speed-parent-validity",7,result->input.source_time_ns,result->input.expires_at_ns);
                            event("speed-receive-reason",7,static_cast<unsigned>(received),t);
                            fail("carla-speed-coordinator");return;
                        }
                        if(late_observation)event("carla-controller-late-root",7,speed_slot,result->request.source_time_ns);
                        event("carla-speed-request",7,result->input.source_time_ns,result->request.expires_at_ns);
                        const auto& drive=feedback.rear.drive_actual;
                        const bool at_target=allowed && drive && drive->wheel_speed &&
                            std::abs(.355*drive->wheel_speed->value_rad_s-target_mps)<=.05;
                        if(!at_target)in_speed_band_since=0;
                        else if(!in_speed_band_since)in_speed_band_since=speed_slot;
                        else if(!cruise_observed && speed_slot-in_speed_band_since>=plateau_ns) {
                            cruise_observed=true;
                            event("carla-target-held",7,in_speed_band_since,speed_slot);
                        }
                    }
                    if(!wait_for_input) {
                        speed_slot+=speed.period_ns();
                        port.next_controller_release(speed_slot);
                    }
                }
            }
            if(!proof && !stop_requested && !freeze_normal && core.decision().normal_armed && t>=core.next_allocation_ns() && vehicle_release!=allocation_release) {
                vehicle_release=allocation_release;
                auto demand=someip::test::EnergyDemand{"fixed",.2,false};
                if(service_extra_ns()) {
                    const auto feedback=port.feedback();
                    if(feedback.rear.drive_actual && feedback.rear.drive_actual->wheel_speed)
                        demand.acceleration=std::clamp(.5*(.5-.3*feedback.rear.drive_actual->wheel_speed->value_rad_s),-.2,.2);
                }
                if(energy_enabled() && armed_ns) {
                    demand=someip::test::energy_demand(t-armed_ns);
                    if(energy_phase!=demand.phase){energy_phase=demand.phase;event(demand.phase,7,t-armed_ns);}
                }
                core.receive_vehicle({epoch,vehicle_seq++,t,t+60*kMs,demand.acceleration,.02,0,demand.hold},now());
            }
            if(due)next_management=plan.enable_ns+management_phase+((t-plan.enable_ns-management_phase)/(10*kMs)+1)*(10*kMs);
            ingress_turn.drain(net,[this](const auto& message){receive(message);});
            const auto feedback=port.feedback();
            if(planner_tap)planner_tap->release(feedback,now(),gate.allows(epoch) && !stop_requested &&
                !freeze_normal && !protected_ns && core.decision().normal_armed,*planner_force);
            if(due && feedback.rear.power_status) {
                const auto& message=feedback.rear.power_status->message;
                if(const auto* status=std::get_if<can::BmsPowerStatus>(&message.content)) {
                    transport::TransportTraceRow row;row.stage="power-vm-snapshot";row.time_ns=now();row.epoch=message.epoch;
                    row.peer=message.sequence;row.token=message.causal_sequence;row.operation=-1;
                    row.original_source_ns=message.source_time_ns;row.payload_source_ns=status->accepted_request_source_time_ns;trace.record(row);
                }
            }
            if(feedback.rear.drive_actual && feedback.rear.drive_actual->wheel_speed) {
                const auto& wheel=*feedback.rear.drive_actual->wheel_speed;
                if(wheel.source_time_ns>last_wheel_source){last_wheel_source=wheel.source_time_ns;++wheel_speed_samples;max_validated_wheel_speed=std::max(max_validated_wheel_speed,wheel.value_rad_s);
                    if(energy_enabled()) {
                        const auto& d=*feedback.rear.drive_actual;const auto* limits=feedback.rear.power_limits?std::get_if<can::BmsPowerLimits>(&feedback.rear.power_limits->message.content):nullptr;
                        if(energy_feedback.size()<energy_feedback.capacity())energy_feedback.push_back({now(),wheel.source_time_ns,epoch,d.torque_nm.value_or(0),wheel.value_rad_s,d.regen_capability?d.regen_capability->torque_limit_nm:0,limits?limits->charge_power_w.value_or(0):0,d.regen_capability.has_value(),limits && limits->charge_power_w.has_value()});else energy_feedback_overflow=true;
                    }
                }
            }
            // Capacity fixtures stop creating work before the consumer pauses.
            // Existing requests still finish through port.feedback()/service()
            // with their original deadlines; the real capacity fault protects.
            if(!full_fixture_quiesced)core.tick(feedback,now(),due);
            if(energy_enabled() && static_cast<int>(core.decision().allocation.regen)!=observed_regen) {
                observed_regen=static_cast<int>(core.decision().allocation.regen);
                const auto cap=feedback.rear.drive_actual?feedback.rear.drive_actual->regen_capability:std::nullopt;
                event("regen-admission",7,observed_regen,cap?std::min(cap->source_time_ns+30*kMs+1,cap->input_time_ns+70*kMs+1):0);
                if(cap)event("regen-capability-input",7,cap->source_time_ns,cap->input_time_ns);
            }
            if(stop_requested && !stop_complete && core.decision().stop.state==central::NormalStopState::Complete){
                stop_complete=now();proof.confirm_stationary(epoch);event("normal-stop-complete",7);
            }

        }
        for(auto it=pending.begin();it!=pending.end();) {
            if(now()>=it->second.deadline_ns){event("pending-expired",0,it->first,it->second.deadline_ns);++pending_expired;it=pending.erase(it);}else ++it;
        }
        for(auto it=diagnostic_pending.begin();it!=diagnostic_pending.end();) {
            if(now()>=it->second){++diagnostic_expired;it=diagnostic_pending.erase(it);}else ++it;
        }
        if(core.decision().normal_armed && gate.allows(epoch) && !armed_ns){armed_ns=now();event("normal-armed",7);signals.mark(folder/"armed");}
        if(core.decision().fault!=central::CoordinatorFault::None){event_first_fault();fail("central-protection");}
        if(coordinator.state()==session::State::Failed)gate.close();
        for(unsigned z=0;z<(three?2U:1U);++z) {
            while(auto r=zones[z].work.pop()) {
                if(z==fault_zone())last_request=*r;
                pending[r->token]=*r;event("command-enqueue",z,r->token,r->deadline_ns);
                if(!(drop_commands && z==fault_zone()))emit(remote::OwnerMessage{Role::CentralIngress,static_cast<Role>(z),kDomain,*r});
            }
            if(zones[z].protection.pending(epoch) && released && !protection_sent[z]) {
                protection_sent[z]=now();++protection_token;
                const remote::ProtectionRequest request{epoch,protection_token,protection_sent[z],protection_sent[z]+20*kMs};
                check(receipt[z].expect(request,static_cast<Role>(z),kDomain,now()),"protection receipt expectation");
                emit(remote::OwnerMessage{Role::CentralIngress,static_cast<Role>(z),kDomain,request});
                event("protection-request",z,protection_token,protection_sent[z]+20*kMs);
            }
        }
        // Queue the grant/command and any protection request from this turn
        // before distributing the next peer's ordinary lease renewal.
        if(proof && coordinator.run_enabled() && last_credit)service_credit(now(),drop_lease);
    }

    bool observed_normal_response() {
        const auto f=port.feedback();
        if(std::getenv("STRATADRIVE_SIMPLE_VEHICLE") && (!f.rear.drive_actual || !f.rear.drive_actual->wheel_speed || f.rear.drive_actual->wheel_speed->value_rad_s<.1))return false;
        return f.rear.drive_actual && f.rear.drive_actual->torque_nm && *f.rear.drive_actual->torque_nm>1 &&
            f.front.brake_actual && f.front.brake_actual->pressure_pa && *f.front.brake_actual->pressure_pa<1;
    }
    void diagnostic(transport::ZoneRequest r) {
        check(diagnostic_pending.size()<8,"diagnostic pending bound");
        diagnostic_pending[{r.epoch,r.token}]=now()+20*kMs;++diagnostic_sent;
        emit(remote::OwnerMessage{Role::CentralIngress,static_cast<Role>(fault_zone()),kDomain,r});
        event("diagnostic-send",0,r.token,r.deadline_ns);
    }
    void event_first_fault(){if(!protected_ns){
        const auto decision=core.decision();
        event("central-fault",7,static_cast<unsigned>(decision.fault),static_cast<unsigned>(port.fault()));
        if(std::getenv("STRATADRIVE_CARLA_PLANT"))event("central-stop-fault",7,static_cast<unsigned>(decision.stop.fault),static_cast<unsigned>(decision.stop.state));
        if(processes || std::getenv("STRATADRIVE_PROCESS_LEAVES"))event("central-management-fault",7,static_cast<unsigned>(decision.management.fault),static_cast<unsigned>(decision.management.state));
        event("central-allocation-fault",7,static_cast<unsigned>(decision.allocation.fault),static_cast<unsigned>(decision.allocation.state));
    }}
};
int plant(const fs::path& folder,someip::test::FixtureSignals& signals) {
    Clock clock{true};transport::RunGate gate;transport::Protection override_signal;
    std::array<runtime::LatestSnapshot<simulation::OwnerSensors>,8> sensors;
    std::array<runtime::LatestSnapshot<simulation::OwnerActuation>,5> outputs;
    std::vector<simulation::M4Event> events;events.reserve(4000);const auto start=now();
    simulation::m4_detail::PhysicalOwner physical{clock,gate,sensors,outputs,start,events,override_signal,1,std::getenv("STRATADRIVE_SIMPLE_VEHICLE")!=nullptr,no_charge()?.96:.63};physical.trace.reserve(4000+service_extra_ns()/(10*kMs));physical.energy_trace.reserve(4000+service_extra_ns()/(10*kMs));
    PlantIO io((folder/"sil-io"/"plant.bin").string(),true);
    std::unique_ptr<simulation::NativeExecutionWatch> watch;
    std::vector<std::unique_ptr<simulation::NativeMonitorObserver>> observers;
    if(native_enabled()) {
        watch=std::make_unique<simulation::NativeExecutionWatch>((folder/"sil-io/watch-plant.bin").string(),8,start,18000*kMs,fifo_enabled(),[&](std::uint32_t e){override_signal.request(e);});watch->epoch(1);
        for(const auto* name:{"central","front","rear","plant"})if(three_enabled() || std::string(name)!="rear")observers.push_back(std::make_unique<simulation::NativeMonitorObserver>((folder/"sil-io"/(std::string("watch-")+name+".bin")).string()));
        simulation::NativeExecutionWatch::configure_thread(3,fifo_enabled()?19:0);watch->owner_info.capture();
    }
    signals.mark(folder/"plant-ready");
    bool pass=true,delayed=false;std::string error;std::uint64_t previous=now(),maximum_gap=0,fault_time=0,requested=now(),injection=0;
    std::vector<std::array<std::uint64_t,3>> timing;timing.reserve(40000+service_extra_ns()/100000);
    const bool response_enabled=std::getenv("STRATADRIVE_M6_RESPONSE")!=nullptr;
    const auto* floor_config=std::getenv("STRATADRIVE_M6_BRAKE_FLOOR");
    const auto* tolerance_config=std::getenv("STRATADRIVE_M6_TORQUE_TOLERANCE");
    check(!response_enabled || (floor_config && tolerance_config),"M6 response configuration missing");
    const double response_floor=response_enabled?std::stod(floor_config):100000;
    const double response_tolerance=response_enabled?std::stod(tolerance_config):1;
    struct ResponseRow {std::uint64_t before,after;simulation::m4_detail::PhysicalOwner::ResponseSample sample;simulation::OwnerActuation drive,brake;};
    std::vector<ResponseRow> response;response.reserve(1024);bool response_done=false;

    const bool service_physics=std::getenv("STRATADRIVE_DIAGNOSTIC_SERVICE")!=nullptr;
    struct ServicePhysical {std::uint64_t ns,wheel_source,drive_source,brake_source;double wheel,torque,pressure;};
    std::vector<ServicePhysical> service_physical;if(service_physics)service_physical.reserve(40000+service_extra_ns()/100000);
    bool diagnostic_normal=false;PhysicalPrerequisite prerequisite(folder);
    try {while(!signals.exists(folder/"stop-plant") && now()-start<18'000*kMs+service_extra_ns()) {
        check(!signals.failed(),"fixture signal IO failed");
        if(watch)simulation::runtime_support::sleep_until(requested);
        NativeIteration iteration(watch.get(),requested);
        if(!delayed && signals.exists(folder/"inject-model-delay")){delayed=true;events.push_back({now(),"model-delay-injected",8,gate.epoch(),0,0,61000000,0});simulation::runtime_support::sleep_until(now()+61*kMs);}
        for(unsigned i=0;i<5;++i)if(auto value=io.read_output(i);value && value->source_ns)outputs[i].publish(*value);
        if(auto release=io.read_release();release && *release){gate.release(*release);if(watch)watch->epoch(*release);}
        for(auto& observer:observers)if(const auto e=observer->poll(now()))override_signal.request(e);
        const auto before=now();maximum_gap=std::max(maximum_gap,before-previous);previous=before;
        physical.step();
        if(diagnostics_enabled() && !diagnostic_normal && !physical.trace.empty()) {
            const auto& sample=physical.trace.back();
            if(sample.torque_nm>1 && sample.pressure_pa<1){prerequisite.observe(sample.source_ns);diagnostic_normal=true;}
        }
        if(timing.size()<timing.capacity())timing.push_back({before,now(),physical.ok()?0ULL:1ULL});
        else {pass=false;fault_time=now();error="plant timing capacity";break;}
        if(!physical.ok()){pass=false;fault_time=now();break;}
        if(three_enabled() && !physical.trace.empty()) {
            const auto& sample=physical.trace.back();
            if(!injection && signals.exists(folder/"inject")){std::ifstream in(folder/"inject");in>>injection;}
            const auto actual=physical.response_sample();
            if(response_enabled && injection && before>=injection && !response_done) {
                if(response.size()==response.capacity()){pass=false;error="response observation capacity";fault_time=now();break;}
                response.push_back({before,now(),actual,outputs[2].read().value_or(simulation::OwnerActuation{}),outputs[1].read().value_or(simulation::OwnerActuation{})});
            }
            const bool complete=response_enabled?(actual.ns>=injection && std::abs(actual.torque_nm)<=response_tolerance && actual.pressure_pa>=response_floor):
                (sample.source_ns>=injection && std::abs(sample.torque_nm)<=1 && sample.pressure_pa>=100000);
            if(injection && complete && (!response_enabled || !response_done)){signals.mark(folder/"physical-protected");response_done=true;}
        }
        if(auto sample=sensors[0].read();sample && io.write_sensors(*sample)){
            if(service_physics && signals.exists(folder/"service-stop-ready") && sample->drive.wheel_speed && sample->torque && sample->pressure){
                check(service_physical.size()<service_physical.capacity(),"service physical acquisition capacity");
                service_physical.push_back({sample->source_ns,sample->drive.wheel_speed->identity.source_time_ns,sample->torque->source_time_ns,sample->pressure->source_time_ns,
                    sample->drive.wheel_speed->value,sample->torque->torque_nm,sample->pressure->pressure_pa});
            }
        }
        iteration.finish();
        if(watch)requested=simulation::M4ReleaseGrid{start,500000}.after(now());
        else std::this_thread::sleep_for(std::chrono::microseconds(500));
    }}catch(const std::exception& e){pass=false;fault_time=now();error=e.what();}
    if(prerequisite.failed()){pass=false;error="physical prerequisite observer failed";}
    signals.finish();if(signals.failed()){pass=false;error="fixture signal IO failed";}
    if(watch)watch->write((folder/"plant-1.native").string());
    std::ofstream log(folder/"physical.csv");log<<"ns,epoch,angle,pressure,torque,bus,model_epoch,model_sequence,speed_mps,distance_m,x_m,y_m,yaw_rad,vehicle_balance_j\n";
    for(const auto& r:physical.trace)log<<r.source_ns<<','<<r.epoch<<','<<r.angle_rad<<','<<r.pressure_pa<<','<<r.torque_nm<<','<<r.bus_v<<','<<r.model_epoch<<','<<r.model_sequence<<','<<r.speed_mps<<','<<r.distance_m<<','<<r.x_m<<','<<r.y_m<<','<<r.yaw_rad<<','<<r.vehicle_balance_j<<'\n';
    if(service_physics){std::ofstream samples(folder/"service-physical.csv");samples<<std::setprecision(17)<<"ns,wheel_source,drive_source,brake_source,wheel_rad_s,torque_nm,pressure_pa\n";
        for(const auto& row:service_physical)samples<<row.ns<<','<<row.wheel_source<<','<<row.drive_source<<','<<row.brake_source<<','<<row.wheel<<','<<row.torque<<','<<row.pressure<<'\n';}
    if(physical.vehicle()) {
        std::ofstream e(folder/"energy.csv");e<<std::setprecision(17)<<"begin_ns,end_ns,input_ns,epoch,model_epoch,sequence,torque_nm,pressure_pa,wheel_speed_rad_s,kinetic_j,motor_work_j,friction_j,road_j,electrical_mechanical_j,motor_loss_j,battery_draw_j,received_dc_j,auxiliary_j,ohmic_j,capacitor_delta_j,circuit_loss_j,soc,vehicle_balance_j,coupling_balance_j,combined_balance_j\n";
        for(const auto& row:physical.energy_trace){const auto& v=row.state;e<<v.begin_ns<<','<<v.end_ns<<','<<v.input_ns<<','<<row.epoch<<','<<v.model_epoch<<','<<v.sequence<<','<<v.torque_nm<<','<<v.pressure_pa<<','<<v.wheel_speed_rad_s<<','<<v.kinetic_j<<','<<v.motor_work_j<<','<<v.friction_j<<','<<v.road_j<<','<<v.electrical_mechanical_j<<','<<v.motor_loss_j<<','<<v.battery_draw_j<<','<<v.received_dc_j<<','<<v.auxiliary_j<<','<<v.ohmic_j<<','<<v.capacitor_delta_j<<','<<v.circuit_loss_j<<','<<v.soc<<','<<v.vehicle_balance_j<<','<<v.coupling_balance_j<<','<<v.combined_balance_j<<'\n';}
    }
    if(response_enabled) {
        std::ofstream r(folder/"physical-response.csv");r<<std::setprecision(17)<<"before_ns,after_ns,model_ns,torque_nm,pressure_pa,drive_source,drive_selected,drive_applied,drive_zero,brake_source,brake_selected,brake_applied,brake_protect,epoch\n";
        for(const auto& x:response)r<<x.before<<','<<x.after<<','<<x.sample.ns<<','<<x.sample.torque_nm<<','<<x.sample.pressure_pa<<','<<x.drive.source_ns<<','<<(x.drive.drive?x.drive.drive->issued_time_ns:0)<<','<<x.sample.applied[2]<<','<<(x.drive.drive && x.drive.drive->mode==drive::ActuationMode::Zero)<<','<<x.brake.source_ns<<','<<(x.brake.brake?x.brake.brake->issued_time_ns:0)<<','<<x.sample.applied[1]<<','<<(x.brake.brake && x.brake.brake->mode==brake::ActuationMode::Protect)<<','<<x.drive.epoch<<'\n';
        const auto d=vecu::DriveControllerConfig{}.response;const auto b=simulation::m4_detail::PhysicalOwner::brake_response_config();
        std::ofstream(folder/"response-model.json")<<"{\"minimum_torque_nm\":"<<d.minimum_nm<<",\"maximum_torque_nm\":"<<d.maximum_nm<<",\"zero_rate_nm_s\":"<<d.zero_rate_nm_s<<",\"normal_delay_ns\":"<<d.delay_ns<<",\"brake_initial_pa\":"<<b.initial_pa<<",\"brake_rise_pa_s\":"<<b.rise_rate_pa_s<<",\"brake_maximum_pa\":"<<b.maximum_pa<<"}\n";
    }
    std::ofstream steps(folder/"plant-timing.csv");steps<<"before,after,failed\n";for(const auto& r:timing)steps<<r[0]<<','<<r[1]<<','<<r[2]<<'\n';
    std::ofstream ev(folder/"plant-events.csv");ev<<"ns,event,owner,epoch,source,deadline,reference,code\n";
    for(const auto& e:events)ev<<e.time_ns<<','<<e.kind<<','<<e.owner<<','<<e.epoch<<','<<e.source_ns<<','<<e.deadline_ns<<','<<e.reference_ns<<','<<e.code<<'\n';
    const auto& f=physical.failure();std::ofstream diag(folder/"plant-failure.json");
    diag<<"{\"model\":\""<<f.model<<"\",\"site\":\""<<f.site<<"\",\"call_ns\":"<<f.call_ns<<",\"return_ns\":"<<f.return_ns<<",\"component_last_success_ns\":"<<f.component_last_success_ns<<",\"previous_call_ns\":"<<f.previous_call_ns<<",\"last_success_ns\":"<<f.last_success_ns<<",\"input_ns\":"<<f.input_ns<<",\"dt_ns\":"<<f.dt_ns<<",\"epoch\":"<<f.epoch<<",\"protection\":"<<f.protection<<",\"io_attempts\":"<<io.attempts<<",\"io_busy\":"<<io.busy<<",\"io_errors\":"<<io.errors<<",\"io_errno\":"<<io.last_errno<<",\"io_error_ns\":"<<io.last_error_ns<<",\"io_first_busy_ns\":"<<io.first_busy_ns<<",\"io_last_busy_ns\":"<<io.last_busy_ns<<",\"outputs\":[";
    for(unsigned i=0;i<5;++i){if(i)diag<<',';const auto& o=f.outputs[i];diag<<"{\"source\":"<<o.source_ns<<",\"epoch\":"<<o.epoch<<",\"steering_mode\":"<<(o.steering?static_cast<int>(o.steering->mode):-1)<<",\"brake_mode\":"<<(o.brake?static_cast<int>(o.brake->mode):-1)<<",\"drive_mode\":"<<(o.drive?static_cast<int>(o.drive->mode):-1)<<'}';}diag<<"]}\n";
    std::ofstream(folder/"plant.json")<<"{\"pass\":"<<(pass?"true":"false")<<",\"samples\":"<<physical.trace.size()<<",\"max_step_gap_ns\":"<<maximum_gap<<",\"fault_time_ns\":"<<fault_time<<",\"energy_fault\":"<<physical.fault_code()<<",\"error\":\""<<error<<"\"}\n";return pass?0:1;
}
} // namespace
int main(int argc,char** argv) {
    if(argc<3)return 2;
    const std::string role=argv[1];const fs::path folder=argv[2];
    if(role=="process-leaf" && argc==5)try{return someip::test::run_process_leaf(folder,argv[3],std::stoul(argv[4]));}
    catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
    if(role=="bootstrap-log-init" || role=="bootstrap")try {
        if(role=="bootstrap-log-init"){diagnostics::BootstrapJournal::initialize(boot_store(folder));return 0;}
        diagnostics::record_bootstrap(boot_store(folder),diagnostics::BootRole::Supervisor,diagnostics::BootOperation::EpochInitialize,
            [&]{session::EpochStore::initialize((folder/"epochs").string());});
        if(diagnostics_enabled())diagnostics::record_bootstrap(boot_store(folder),diagnostics::BootRole::Supervisor,diagnostics::BootOperation::JournalInitialize,
            [&]{someip::test::NativeDiagnosticRoutes::bootstrap(folder);});
        for(const auto* name:{"central","front","rear","plant"})if(three_enabled() || std::string(name)!="rear")simulation::NativeWatchChannel channel((folder/"sil-io"/(std::string("watch-")+name+".bin")).string(),true);
        return 0;
    } catch(const std::exception& e){std::cerr<<"bootstrap failed: "<<e.what()<<'\n';return 1;}
    const auto signal_tag=role+"-"+(argc==5?std::string(argv[4]):"1");
    someip::test::FixtureSignals signals(folder,signal_tag,[folder,signal_tag]{
            if(diagnostics_enabled() || native_enabled())simulation::NativeExecutionWatch::configure_thread(stratadrive::someip::test::auxiliary_io_cpu(),0);
            simulation::runtime_support::ThreadInfo actual;actual.capture();
            std::ofstream out(folder/(signal_tag+".signals.runtime.json"));actual.write_json(out);
            if(!out)throw std::runtime_error("fixture signal placement write failed");
        },
        [](const fs::path& path){
            if(const auto* delay=std::getenv("STRATADRIVE_SIGNAL_WRITE_DELAY_MS");delay && path.filename()=="armed")
                std::this_thread::sleep_for(std::chrono::milliseconds(std::stoul(delay)));
        },someip::test::fixture_observations(role));
    if(role=="plant"){try{return std::getenv("STRATADRIVE_CARLA_PLANT")?m12::run_carla_plant(folder,signals):plant(folder,signals);}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
    if(argc!=5)return 2;
    const Ecu ecu=role=="central"?Ecu::Central:role=="front"?Ecu::Front:Ecu::Rear;
    const bool remote=ecu!=Ecu::Central;const std::string test=argv[3],generation=argv[4],tag=role+"-"+generation;
    Transport net(ecu,three_enabled(),(folder/(tag+".sdk-api.csv")).string(),service_extra_ns()?service_trace_capacity():131072);
    std::unique_ptr<Owners> owners,retired_service_owner;
    std::future<std::uint32_t> service_epoch;
    std::unique_ptr<someip::test::NativeDiagnosticRoutes> diagnostic_routes;
    const bool service_profile=std::getenv("STRATADRIVE_DIAGNOSTIC_SERVICE")!=nullptr;
    std::unique_ptr<someip::test::NativeContinuityService> service;
    bool pass=false;std::string error;std::uint64_t begin=now(),ready_ns=0,closing=0;
    try {
        const bool fresh_central=!remote && test=="central-rejoin" && generation=="2";
        if(fresh_central){check(signals.exists(folder/"rejoin-request"),"explicit new Central startup request missing");net.begin_quiescent_transition();}
        if(diagnostics_enabled()) {
            check(three_enabled() && (test=="normal" || test=="command-loss" || test=="restart-live" || test=="central-rejoin"),"native diagnostics profile");
            diagnostics::record_bootstrap(boot_store(folder),remote?(ecu==Ecu::Front?diagnostics::BootRole::Front:diagnostics::BootRole::Rear):diagnostics::BootRole::Central,
                diagnostics::BootOperation::JournalOpen,[&]{
                    diagnostic_routes=std::make_unique<someip::test::NativeDiagnosticRoutes>(ecu,folder,tag);
                    diagnostic_routes->start(net);
                });
        } else net.start();
        if(service_profile){check(diagnostic_routes && !native_enabled(),"terminal service profile requires diagnostics without native watch");
            if(fresh_central)service=std::make_unique<someip::test::NativeContinuityService>(folder);}
        signals.mark(folder/(tag+".started"));
        owners=std::make_unique<Owners>(signals,ecu,net,folder,tag,diagnostic_routes.get());
        std::uint64_t probe_due=0;
        while(now()-begin<3000*kMs && net.ready!=net.ready_mask()) {
            owners->physical_io();if(now()>=probe_due){net.probe_peer();probe_due=now()+50*kMs;}
            std::this_thread::sleep_for(std::chrono::microseconds(200));
        }
        if(test=="ready-timeout" && !remote){check(net.ready!=net.ready_mask(),"unexpected ready");pass=true;}
        else {
            check(net.ready==net.ready_mask(),"bilateral readiness timeout");
            if(!remote && test=="central-rejoin" && generation=="2")check(signals.exists(folder/"rejoin-request"),"explicit new Central startup request missing");
            const auto issued_epoch=remote?0:owners->issue_epoch();
            if(owners->proof) {
                // The socket can calibrate before any CARLA physics. Start the
                // owner grid there and report service only after its first slot.
                signals.mark(folder/(tag+".ready"));
                const auto until=now()+600000*kMs;
                while(!signals.exists(folder/"carla-plant-connected")) {
                    check(now()<until && !signals.exists(folder/("stop-"+role)),"CARLA clock startup cancelled");
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
                }
                owners->start_watch();
                check(bool(owners->watch),"CARLA requires guarded owners");
                auto startup_wake=owners->watch->next_wake(now());
                bool watched=false;
                while(now()<until) {
                    simulation::runtime_support::sleep_until(startup_wake);
                    NativeIteration iteration(owners->watch.get(),startup_wake);
                    watched |= iteration.job.has_value();
                    check(!owners->watch->faulted(),"CARLA startup watchdog");
                    if(watched)owners->proof.publish(now(),0,false,false);
                    auto sensor=owners->io.read_sensors();
                    if(sensor && sensor->drive.hv && sensor->drive.wheel_speed) {
                        owners->init_phase=(sensor->drive.wheel_speed->identity.source_time_ns+5000000)%10000000;
                        break;
                    }
                    if(signals.exists(folder/("stop-"+role)))throw std::runtime_error("CARLA startup cancelled");
                    iteration.finish();
                    startup_wake=owners->watch->next_wake(now());
                }
                check(now()<until,"CARLA original sensor startup timeout");
            }
            ready_ns=now();if(!owners->watch)owners->start_watch();signals.mark(folder/(tag+".ready"));
            if(!remote && test=="invalid") {
                const auto t=now();auto p=remote::encode_owner_message({Role::CentralIngress,Role::FrontZone,kDomain,
                    session::Control{Role::FrontZone,session::Phase::Prepare,{999,t,t+2'000*kMs,0,0},t}});
                check(p.has_value(),"negative binding encode");
                net.inject_bad(0x21,1,1,*p);net.inject_bad(0x20,1,1,*p);net.inject_bad(0x40,0,1,*p);
                for(unsigned i=0;i<4;++i){remote::OwnerPacket b;b.size=4;std::copy(kProbe.begin(),kProbe.end(),b.bytes.begin());b.bytes[i]^=1;net.inject_bad(kReady,0,1,b);}
                remote::OwnerPacket b;b.size=3;std::copy(kProbe.begin(),kProbe.end(),b.bytes.begin());net.inject_bad(kReady,0,1,b);b.size=5;net.inject_bad(kReady,0,1,b);
                const auto count=net.probe_responses[0].load();net.probe_peer(true);const auto deadline=now()+1000*kMs;
                while(net.probe_responses[0]==count && now()<deadline)std::this_thread::sleep_for(std::chrono::microseconds(200));
                check(net.probe_responses[0]>count,"negative binding barrier");
            }
            if(fresh_central){net.end_quiescent_transition();owners->event("ingress-transition-end",7,issued_epoch);}
            if(!remote)owners->begin(issued_epoch);
            bool service_mode=false,diagnostic_frozen=false,freeze_marked=false,service_started=false,service_startup_requested=false;
            const bool sensor_loss=owners->proof && std::getenv("STRATADRIVE_M12_SENSOR_LOSS");
            bool injected=false,rejoined=false,invalid_sent=false,rejoin_requested=false;
            std::uint64_t injected_ns=0,paused_until=0,full_sent=0;bool overflow_probe=false;
            std::optional<transport::ZoneRequest> prior_request;
            std::uint64_t requested_wake=owners->watch?owners->watch->next_wake(now()):now();bool native_injected=false;
            while(!signals.exists(folder/("stop-"+role)) && now()-ready_ns<(owners->proof ? run_duration()+5000*kMs : (energy_enabled()?13000:9000)*kMs)+service_extra_ns()) {
                if(owners->watch)simulation::runtime_support::sleep_until(requested_wake);
                NativeIteration iteration(owners->watch.get(),requested_wake);
                const auto t=now();check(!signals.failed(),"fixture signal IO failed");
                if(!remote && sensor_loss && owners->armed_ns && owners->protected_ns && owners->proof.ended(owners->epoch)) {
                    check(!owners->gate.allows(owners->epoch) && !net.overflow &&
                          (!owners->watch || !owners->watch->faulted()),"protected End violated owner contract");
                    owners->event("protected-durable-plant-end",7,owners->pending.size());
                    pass=true;
                    break;
                }
                if(!remote && owners->stop_complete && owners->proof.ended(owners->epoch)) {
                    check(!owners->protected_ns && !net.overflow &&
                          (!owners->watch || !owners->watch->faulted()) && owners->core.decision().fault==central::CoordinatorFault::None,
                          "fault before durable Plant End");
                    owners->event("durable-plant-end",7,owners->pending.size());
                    pass=true;
                    break;
                }
                if(remote && owners->zi==fault_zone() && owners->watch && !native_injected && signals.exists(folder/"inject") && (test=="owner-pause" || test=="monitor-overrun")) {
                    native_injected=true;owners->event("native-injection",0,test=="owner-pause"?200*kMs:6*kMs);
                    if(test=="owner-pause")simulation::runtime_support::sleep_until(t+200*kMs);else owners->monitor_delay=6*kMs;
                }
                const bool fault_phase=signals.exists(folder/"inject");
                if(fault_phase && !injected && test=="service-withdraw" && role=="front" && owners->proof) {
                    owners->event("service-withdraw-begin",0);
                    net.withdraw_front_data_service();
                    owners->event("service-withdraw-return",0);
                }
                if(t>=probe_due){net.probe_peer();probe_due=t+50*kMs;}
                if(fault_phase && !injected){owners->event("injection",remote?0:7);injected=true;injected_ns=t;paused_until=(remote && test=="delay")?0:t+30*kMs;}
                if(remote && fault_phase && test=="delay" && !paused_until && net.queued(0)>0){paused_until=t+30*kMs;owners->event("consumer-paused",0,net.queued(0),paused_until);}
                const bool full_case=fault_phase && (test=="overflow" || test=="close-full");
                if(full_case && !remote){owners->freeze_normal=true;owners->full_fixture_quiesced=true;}
                const bool full=full_case && (!remote || signals.exists(folder/"full-pause-request"));
                if(remote && full)signals.mark(folder/"full-pause-ack");
                for(const unsigned lane:{1U,3U,0U,2U}) {
                    if(!remote)break; // Central drains after sensor IO and before its input snapshot.
                    if(lane>=net.channels())continue;
                    if(remote && lane==0 && (full || (fault_phase && test=="delay" && (!paused_until || t<paused_until))))continue;
                    for(unsigned i=0;i<8;++i){auto m=net.pop(lane);if(!m)break;owners->receive(*m);}
                }
                if(remote && test=="delay" && owners->remote_zone->expired>0)signals.mark(folder/"delay-drained");
                if(remote && full && net.queued(0)==8)signals.mark(folder/"queue-full");
                owners->step(fault_phase && test=="command-loss",fault_phase && test=="result-loss",fault_phase && test=="status-loss",fault_phase && test=="lease-loss",fault_phase && test=="socketcan-crc");
                if(owners->proof) {
                    if(remote)owners->proof.lease(owners->remote_zone->diagnostic_evidence().accepted);
                    else owners->capture_feedback();
                    owners->proof.publish(now(),owners->epoch,owners->epoch && owners->gate.allows(owners->epoch),owners->protected_ns || owners->process_failed);
                }
                if(!diagnostic_frozen)owners->sample_diagnostics();
                if(service_mode && !remote && service){
                    owners->port.service();const auto observed=now();const auto& plan=owners->coordinator.plan();
                    const diagnostics::Stamp clock{diagnostics::Domain::Monotonic,kDomain,observed,true,true};
                    const diagnostics::Stamp enable{diagnostics::Domain::Monotonic,kDomain,plan.enable_ns,true,true};
                    service->publish(diagnostics::capture_service_evidence({someip::test::diagnostic_run,64,diagnostics::Domain::Monotonic,kDomain,1},
                        {someip::test::diagnostic_run,owners->epoch},enable,owners->port.feedback(),clock,owners->freeze_normal && !owners->gate.allows(owners->epoch) && owners->stop_complete));
                }
                if(service_profile && owners->epoch==3){
                    bool closed=!owners->gate.allows(3);
                    if(remote){closed=closed && owners->zone[owners->zi]->protected_selected();for(unsigned i=0;i<5;++i)if(owners->leaf[i])closed=closed && !owners->leaf_gates[i].allows(3) && owners->leaf[i]->protection_selected_ns().has_value();}
                    const bool requested=remote?signals.exists(folder/"service-freeze"):signals.exists(folder/"service-collector-freeze");
                    if(requested && closed && diagnostic_routes->admitted(3) && !diagnostic_frozen){owners->event("service-capture-stop",remote?owners->zi:7,remote?(owners->zi?114:13):128);diagnostic_routes->quiesce();diagnostic_frozen=true;}
                    if(diagnostic_frozen && diagnostic_routes->finished() && !freeze_marked){check(diagnostic_routes->drained(),"terminal service diagnostic drain");signals.mark(folder/(role+".service-frozen"));freeze_marked=true;}
                    if(!remote && freeze_marked && !service_started){service->start();service_started=true;}
                    if(!remote && service_started && service->done()){check(service->passed(),"native service review/clear failed");pass=true;break;}
                }
                if(!remote && full && full_sent==0 && owners->pending.empty() && owners->port.commands_settled())
                    signals.mark(folder/"full-pause-request");
                if(!remote && full && owners->last_request && full_sent==0 && signals.exists(folder/"full-pause-ack")) {
                    check(owners->pending.empty() && owners->port.commands_settled() && !owners->protected_ns,"capacity injection before normal drain");
                    owners->event("full-fixture-normal-drained",7);
                    for(unsigned i=0;i<8;++i){auto r=*owners->last_request;r.epoch+=100;r.token=1000000000ULL+i;owners->diagnostic(r);}
                    full_sent=8;
                }
                if(!remote && full && test=="overflow" && signals.exists(folder/"front-protected") && !owners->protected_ns)
                    owners->fail("peer-full-queue-protection");
                if(!remote && test=="close-full" && signals.exists(folder/"queue-full") && !owners->protected_ns)owners->fail("full-queue-protection-request");
                if(!remote && test=="overflow" && full_sent==8 && signals.exists(folder/"queue-full") && !overflow_probe) {
                    // Test-only finite ninth arrival, not a larger normal pending window.
                    auto r=*owners->last_request;r.epoch+=100;r.token=1000000008ULL;
                    check(net.send({Role::CentralIngress,Role::FrontZone,kDomain,r}),"overflow test injection enqueue");
                    overflow_probe=true;owners->event("overflow-extra-send",0,r.token,r.deadline_ns);
                }
                if(!remote && test=="close-full" && full_sent==8 && owners->diagnostic_pending.empty() && now()-injected_ns<100*kMs) {
                    // Bounded uncooperative peer: one further window after the first is accounted.
                    for(unsigned i=0;i<8;++i){auto r=*owners->last_request;r.epoch+=100;r.token=1000000008ULL+i;owners->diagnostic(r);}
                    full_sent=16;
                }
                if(!remote && test=="invalid" && fault_phase && owners->last_request && !invalid_sent) {
                    auto r=*owners->last_request;owners->diagnostic(r);r.epoch+=100;owners->diagnostic(r);invalid_sent=true;
                }
                if(!remote && test=="restart-live" && fault_phase && !prior_request && owners->last_request) {
                    prior_request=owners->last_request;const auto p=remote::encode_owner_message({Role::CentralIngress,static_cast<Role>(fault_zone()),kDomain,*prior_request});
                    std::ofstream saved(folder/"previous-session.packet",std::ios::binary);saved.write(reinterpret_cast<const char*>(p->bytes.data()),p->size);
                }
                if(!remote && owners->protected_ns)signals.mark(folder/"central-protected");
                if(!remote && injected && owners->diagnostic_pending.empty() && (test!="delay" || t>=paused_until))signals.mark(folder/"diagnostics-settled");
                if(!remote && test=="restart-live" && signals.exists(folder/"rejoin-request") && !rejoined) {
                    if(!rejoin_requested){net.ready=0;net.probe_peer(true);rejoin_requested=true;}
                    else if(net.ready==net.ready_mask()) {
                        check(owners->protected_ns!=0 && !owners->gate.allows(owners->epoch),"rejoin before protection");
                        owners->event("ingress-transition-begin",7,owners->pending.size());
                        for(const auto& item:owners->pending)owners->event("retired-pending",7,item.first,item.second.deadline_ns);
                        net.begin_quiescent_transition();
                        const auto retired_epoch=owners->epoch;
                        iteration.finish();owners.reset(); // single owner stopped; all old mailbox users are gone
                        if(diagnostic_routes)diagnostic_routes->retired_central(retired_epoch);
                        owners=std::make_unique<Owners>(signals,Ecu::Central,net,folder,tag+"-rejoined",diagnostic_routes.get());
                        const auto issued_epoch=owners->issue_epoch();
                        owners->start_watch();net.end_quiescent_transition();owners->event("ingress-transition-end",7,issued_epoch);owners->begin(issued_epoch);rejoined=true;
                    }
                }
                if(!remote && rejoined && owners->armed_ns && prior_request && !invalid_sent) {
                    owners->diagnostic(*prior_request);invalid_sent=true;signals.mark(folder/"rejoined");
                }
                if(!remote && owners->port.completed_batches()>=10 && owners->pending.empty() && (!three_enabled() || owners->observed_normal_response()))signals.mark(folder/"control-established");
                if(!remote && test=="central-rejoin" && generation=="2" && owners->armed_ns && owners->release_acks==255 && owners->port.completed_batches()>=10 && !rejoined){signals.mark(folder/"central-2-rejoined");rejoined=true;}
                const bool healthy_case=test=="normal" || test=="late" || test=="invalid" || (test=="restart-live" && rejoined) || (test=="central-rejoin" && generation=="2");
                if(!remote && healthy_case && !(sensor_loss && owners->protected_ns) && !service_mode && !service_startup_requested && owners->armed_ns && now()-owners->armed_ns>=service_hold_ns() && (owners->proof ? owners->cruise_observed : (!owners->watch || now()-ready_ns>=run_duration())) && (!energy_enabled() || now()-owners->armed_ns>=5000*kMs) && owners->pending.empty()) {
                    check(owners->release_acks==255 && owners->port.completed_batches()>=10 && owners->accepted_results>=20 && owners->actual_count>=20,"normal real control coverage");
                    check(!owners->protected_ns && owners->core.decision().fault==central::CoordinatorFault::None,"normal control fault");
                    if(test=="invalid")check(invalid_sent && owners->diagnostic_rejected==2,"invalid replay evidence");
                    if(test=="restart-live")check(invalid_sent && owners->diagnostic_rejected==1,"prior session rejection missing");
                    if(!three_enabled()){pass=true;break;}
                    if(!owners->stop_requested){owners->stop_requested=true;owners->port.next_controller_release(0);owners->stop_started=now();owners->event("normal-stop-requested",7);
                        if(owners->epoch==3 && service_fault("stop-request-loss"))owners->event("service-stop-renewal-omitted",7);
                    }
                }
                if(!remote && three_enabled() && owners->stop_complete && owners->pending.empty()) {
                    if(service_profile && generation=="2"){
                        if(owners->epoch==2){signals.mark(folder/"service-epoch-ready");
                            if(signals.exists(folder/"service-epoch-request") && !service_startup_requested){
                                owners->event("service-new-startup-request",7);owners->freeze_normal=true;owners->fail("service-startup-protection");service_startup_requested=true;
                            }
                            if(service_startup_requested && owners->zones[0].protection.acknowledged(2) && owners->zones[1].protection.acknowledged(2) && !service_epoch.valid()){
                                owners->event("epoch-store-begin",7);const auto path=(folder/"epochs").string();
                                service_epoch=std::async(std::launch::async,[path,store=boot_store(folder)]{
                                    simulation::NativeExecutionWatch::configure_thread(stratadrive::someip::test::auxiliary_io_cpu(),0);
                                    return diagnostics::record_bootstrap(store,diagnostics::BootRole::Central,diagnostics::BootOperation::EpochIssue,[&]{return session::EpochStore(path).issue();});
                                });
                            }
                            if(service_epoch.valid() && service_epoch.wait_for(std::chrono::seconds(0))==std::future_status::ready){
                                const auto fresh_epoch=service_epoch.get();owners->event("epoch-store-return",7,fresh_epoch);check(fresh_epoch==3,"service explicit epoch3");
                                net.begin_quiescent_transition();iteration.finish();retired_service_owner=std::move(owners);
                                // No further capture/tick is permitted on the retired owner.
                                if(diagnostic_routes)diagnostic_routes->retired_central(retired_service_owner->epoch);
                                owners=std::make_unique<Owners>(signals,Ecu::Central,net,folder,tag+"-service",diagnostic_routes.get());
                                net.end_quiescent_transition();owners->event("ingress-transition-end",7,fresh_epoch);owners->begin(fresh_epoch);service_startup_requested=false;
                            }
                        }else if(!service_mode){owners->freeze_normal=true;owners->fail("service-entry");service_mode=true;signals.mark(folder/"service-stop-ready");}
                    }else if(!owners->proof){pass=true;break;} // CARLA exits on same-epoch durable End above.
                }
                if(!remote && three_enabled() && owners->stop_started && !owners->stop_complete &&
                   now()-owners->stop_started > stop_observation_ns) {
                    throw std::runtime_error("normal stop completion missing");
                }
                if(!remote && owners->protected_ns && healthy_case && !sensor_loss && !service_mode && !service_startup_requested)throw std::runtime_error("normal owner selected protection");
                if(!remote && owners->coordinator.state()==session::State::Failed && !owners->armed_ns)throw std::runtime_error("session failed before arm");
                if(remote && owners->selected_ns)signals.mark(folder/(role+"-protected"));
                if(!remote && test=="close-full" && injected && t-injected_ns>=250*kMs){pass=owners->protected_ns && owners->diagnostic_pending.empty();break;}
                iteration.finish();
                if(owners->watch) {
                    const bool stationary_front = remote && owners->zi==0 && owners->proof.stationary(owners->epoch);
                    const auto window = stationary_front ? simulation::OwnerStartWindow::UntilDeadline
                                                         : simulation::OwnerStartWindow::Period;
                    requested_wake=owners->watch->next_wake(now(),window);
                }
                else net.wait_for_ingress(std::chrono::microseconds(1000));
            }
            if(remote)pass=signals.exists(folder/("stop-"+role));
            else if(test!="normal" && test!="late" && test!="invalid" && test!="restart-live" && test!="central-rejoin")pass=owners->armed_ns && owners->protected_ns;

            check(pass,"completion condition absent");
        }
    } catch(const std::exception& e){error=e.what();}
    const auto pre_shutdown_protection=owners?owners->protected_ns:0;
    std::uint64_t unprocessed=0,pending_cancelled=0,shutdown_late_rejected=0;
    std::uint64_t shutdown_drain_begin=0,shutdown_drain_end=0,shutdown_drain_deadline=0;
    if(owners){
        owners->fail("shutdown-protection");
        if(remote)while(auto m=net.pop(0)) {
            if(auto* r=std::get_if<transport::ZoneRequest>(&m->payload)) {
                ++unprocessed;owners->emit(remote::OwnerMessage{static_cast<Role>(owners->zi),Role::CentralIngress,kDomain,transport::TxResult{r->epoch,r->token,now(),transport::operation(r->work),false,0}});
                owners->event("shutdown-unprocessed-rejected",0,r->token,r->deadline_ns);
            }
        }
        const auto cleanup_begin=now(),until=cleanup_begin+20*kMs;
        const bool full_close=remote && test=="close-full";
        if(full_close){shutdown_drain_begin=cleanup_begin;shutdown_drain_deadline=until;owners->event("shutdown-drain-begin",0,unprocessed,until);}
        auto cleanup_wake=owners->watch?owners->watch->next_wake(now()):now();
        do {
            if(owners->watch)simulation::runtime_support::sleep_until(cleanup_wake);
            NativeIteration iteration(owners->watch.get(),cleanup_wake);
            for(unsigned lane=0;lane<net.channels();++lane)for(unsigned i=0;i<8;++i){
                auto m=net.pop(lane);if(!m)break;
                if(full_close)if(auto* r=std::get_if<transport::ZoneRequest>(&m->payload)) {
                    // Closed owner admission, but the endpoint remains available
                    // for the existing bounded cleanup interval. A second peer
                    // window is rejected, never dispatched or restamped.
                    ++shutdown_late_rejected;
                    owners->emit(remote::OwnerMessage{static_cast<Role>(owners->zi),Role::CentralIngress,kDomain,transport::TxResult{r->epoch,r->token,now(),transport::operation(r->work),false,0}});
                    owners->event("shutdown-late-rejected",0,r->token,r->deadline_ns);continue;
                }
                owners->receive(*m);
            }
            owners->step();owners->physical_io();
            if(!full_close && (remote?owners->zone[owners->zi]->protected_selected():(owners->zones[0].protection.acknowledged(owners->epoch) && (!three_enabled() || owners->zones[1].protection.acknowledged(owners->epoch)))))break;
            iteration.finish();
            if(owners->watch)cleanup_wake=owners->watch->next_wake(now());else std::this_thread::sleep_for(std::chrono::microseconds(200));
        }while(now()<until);
        if(full_close){shutdown_drain_end=now();owners->event("shutdown-drain-end",0,shutdown_late_rejected,until);}
        for(const auto& item:owners->pending){++pending_cancelled;owners->event("cancelled-on-protection",0,item.first,item.second.deadline_ns);}
        owners->pending.clear();
        if(owners->trace.overflow || owners->event_overflow || owners->energy_feedback_overflow ||
           std::any_of(owners->leaf.begin(),owners->leaf.end(),[](const auto& leaf){return leaf && leaf->input_event_capacity_exhausted();})){pass=false;error="trace capacity exceeded";}
    }
    // Controller work has selected protection and finished cleanup. Artifact IO
    // and SDK teardown are outside the guarded owner lifetime.
    if(owners && owners->watch)owners->watch->stop();
    if(owners && owners->processes)owners->processes->quiesce();
    if(owners && !remote && (pass || service_profile) && test!="ready-timeout" && (test=="normal" || test=="late" || test=="invalid" || test=="restart-live" || test=="central-rejoin")) {
        // Already protected/quiesced; retain the receive endpoint for the peer's
        // final evidence. This handshake never extends a live command deadline.
        if(!error.empty())signals.mark(folder/(tag+".failed"));
        signals.mark(folder/(tag+".quiesced"));const auto cleanup_deadline=now()+(service_profile && !pass?3000:1000)*kMs;
        while(!signals.exists(folder/"stop-central") && now()<cleanup_deadline) {
            for(unsigned lane=0;lane<net.channels();++lane)for(unsigned i=0;i<8;++i){auto m=net.pop(lane);if(!m)break;owners->receive(*m);}
            owners->step();std::this_thread::sleep_for(std::chrono::microseconds(200));
        }
        if(!signals.exists(folder/"stop-central")){pass=false;if(error.empty())error="peer shutdown handshake timeout";}
    }
    std::uint64_t shutdown_rx_retired=0;
    if(diagnostic_routes) {
        diagnostic_routes->quiesce();
        // Authority is already closed and protection cleanup finished. Continue
        // retiring late control ingress while non-RT durable ACKs drain; these
        // packets are neither fresh commands nor completed owner jobs.
        while(!diagnostic_routes->finished()) {
            for(unsigned lane=0;lane<net.channels();++lane)for(unsigned i=0;i<8;++i)if(net.pop(lane))++shutdown_rx_retired;
            std::this_thread::sleep_for(std::chrono::microseconds(200));
        }
        if(!diagnostic_routes->finish()){pass=false;if(error.empty())error="native diagnostic delivery failed";}
    }
    closing=now();net.stop();
    if(owners && owners->event_stream){
        const bool events_ok=owners->event_stream->finish();owners->event_file.flush();
        if(!events_ok || !owners->event_file || !owners->trace.drain()){pass=false;error="stream evidence drain";}
    }
    if(owners) {
        std::ofstream out(folder/(tag+".leaf-events.csv"));out<<"ns,event,owner,epoch,source,deadline,value,detail\n";
        for(const auto& leaf:owners->leaf)if(leaf)for(const auto& e:leaf->input_events())out<<e.time_ns<<','<<e.kind<<','<<e.owner<<','<<e.epoch<<','<<e.source_ns<<','<<e.deadline_ns<<','<<e.reference_ns<<','<<e.code<<'\n';
    }
    if(owners && owners->watch)owners->watch->write((folder/(tag+".native")).string());

    if(!net.trace_ok()){pass=false;if(error.empty())error="SDK timing trace incomplete";}
    signals.finish();if(signals.failed()){pass=false;if(error.empty())error="fixture signal IO failed";}
    std::ofstream summary(folder/(tag+".json"));
    summary<<"{\"pass\":"<<(pass?"true":"false")<<",\"orderly_stop\":true,\"stop_begin\":"<<closing<<",\"stop_return\":"<<net.stop_return_ns<<",\"join_return\":"<<net.join_return_ns
        <<",\"shutdown_late_rejected\":"<<shutdown_late_rejected<<",\"shutdown_drain_begin\":"<<shutdown_drain_begin<<",\"shutdown_drain_end\":"<<shutdown_drain_end<<",\"shutdown_drain_deadline\":"<<shutdown_drain_deadline
        <<",\"shutdown_rx_retired\":"<<shutdown_rx_retired<<",\"tx_overflow_ns\":"<<net.tx_overflow_ns<<",\"tx_overflow_lane\":"<<net.tx_overflow_lane<<",\"tx_overflow_method\":"<<net.tx_overflow_method
        <<",\"unavailable_rejected\":"<<net.unavailable_rejected<<",\"retired_run_credits\":"<<net.retired_run_credits
        <<",\"retired_received_credits\":"<<net.retired_received_credits
        <<",\"pending_cancelled\":"<<pending_cancelled<<",\"pending_expired\":"<<(owners?owners->pending_expired:0)<<",\"pre_shutdown_protection\":"<<pre_shutdown_protection<<",\"unprocessed_rejected\":"<<unprocessed<<",\"diagnostic_sent\":"<<(owners?owners->diagnostic_sent:0)<<",\"diagnostic_rejected\":"<<(owners?owners->diagnostic_rejected:0)<<",\"diagnostic_expired\":"<<(owners?owners->diagnostic_expired:0)<<",\"diagnostic_late\":"<<(owners?owners->diagnostic_late:0)<<",\"state_violations\":"<<(owners?owners->state_violations:0)<<",\"pre_init_rejected\":"<<(owners?owners->pre_init_rejected:0)<<",\"epoch\":"<<(owners?owners->epoch:0)<<",\"release_ack_mask\":"<<(owners?owners->release_acks:0)<<",\"armed_ns\":"<<(owners?owners->armed_ns:0)
        <<",\"protected_ns\":"<<(owners?owners->protected_ns:0)<<",\"selected_ns\":"<<(owners?owners->selected_ns:0)<<",\"last_lease_expiry\":"<<(owners?(remote?owners->remote_zone->last_lease_expiry:owners->last_lease_expiry):0)
        <<",\"batches\":"<<(owners?owners->port.completed_batches():0)<<",\"actual_count\":"<<(owners?owners->actual_count:0)<<",\"result_count\":"<<(owners?owners->result_count:0)
        <<",\"steering_applied\":"<<(owners && ecu==Ecu::Front?owners->leaf_commands(0):0)<<",\"brake_applied\":"<<(owners && ecu==Ecu::Front?owners->leaf_commands(1):0)
        <<",\"drive_applied\":"<<(owners && ecu==Ecu::Rear?owners->leaf_commands(2):0)
        <<",\"max_validated_wheel_speed\":"<<(owners?owners->max_validated_wheel_speed:0)<<",\"wheel_speed_samples\":"<<(owners?owners->wheel_speed_samples:0)
        <<",\"normal_stop_started\":"<<(owners?owners->stop_started:0)<<",\"normal_stop_complete\":"<<(owners?owners->stop_complete:0)
        <<",\"expired_rejected\":"<<(owners && remote?owners->remote_zone->expired:0)<<",\"rx_highwater\":"<<std::max(net.highwater[0].load(),net.highwater[2].load())<<",\"authority_highwater\":"<<std::max(net.highwater[1].load(),net.highwater[3].load())<<",\"max_owner_poll_gap_ns\":"<<(owners?owners->max_poll_gap:0)<<",\"stale_authority_rejected\":"<<net.stale_authority_rejected<<",\"binding_rejected\":"<<net.rejected<<",\"send_returned\":"<<net.send_returned
        <<",\"authority_rejected\":"<<net.rx_rejected[1]<<",\"transition_discarded\":["<<net.transition_discarded[0]<<','<<net.transition_discarded[1]<<','<<net.transition_discarded[2]<<','<<net.transition_discarded[3]<<']'<<",\"rx_rejected\":"<<net.rx_rejected[0]<<",\"rx_overflow_ns\":"<<net.rx_overflow_ns<<",\"rx_overflow_token\":"<<net.rx_overflow_token<<",\"fifo_preserved\":"<<(net.fifo_preserved?"true":"false")<<",\"overflow_drained\":"<<net.drained_count<<",\"io_attempts\":"<<(owners?owners->io.attempts:0)<<",\"io_busy\":"<<(owners?owners->io.busy:0)<<",\"sdk_evidence_highwater\":"<<net.evidence_highwater()<<",\"io_errors\":"<<(owners?owners->io.errors:0)<<",\"overflow\":"<<(net.overflow?"true":"false")<<",\"error\":\""<<error<<"\"}\n";
    return pass?0:1;
}
