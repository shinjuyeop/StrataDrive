// Real native owner and independent blocking adapter IO. No CARLA calls here.
#include "wall_rig.hpp"
#ifdef STRATADRIVE_M12_JOURNAL
#include "wall_journal.hpp"
#include "wall_observation.hpp"
#endif
#include "wall_mailbox.hpp"
#include "wall_execution_watch.hpp"
#include "native_admission.hpp"
#include "wall_bridge.hpp"
#include "wall_rejoin.hpp"
#include "state_path_profile.hpp"
#include "latest_snapshot.hpp"
#include "perception_2k_ipc.hpp"
#include "wall_startup_trace.hpp"
#include "wall_drive_fault_trace.hpp"
#include "wall_service_options.hpp"
#include "native_wake_trace.hpp"
#include "render_box_trace.hpp"
#include <atomic>
#include <charconv>
#include <cstdlib>
#include <fcntl.h>
#include <poll.h>
#include <sys/mman.h>
#include <unistd.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string_view>
#include <thread>
#include <limits>
using namespace stratadrive;
using namespace m7_functional;
namespace {
std::optional<WallStopReleasePhases> stop_release_phases() {
    const auto* controller=std::getenv("STRATADRIVE_M10_STOP_CONTROLLER_PHASE_MS");
    const auto* management=std::getenv("STRATADRIVE_M10_STOP_MANAGEMENT_PHASE_MS");
    const auto* power=std::getenv("STRATADRIVE_M10_STOP_POWER_PHASE_MS");
    const auto* poll=std::getenv("STRATADRIVE_M10_STOP_POLL_ON_CONTROLLER_GRID");
    const auto* wait=std::getenv("STRATADRIVE_M10_STOP_WHEEL_RENEWAL_WAIT");
    if(!controller && !management && !power && !poll && !wait)return std::nullopt;
    if(poll && std::string_view(poll)!="1")throw std::runtime_error("Host stop polling phase");
    if(wait && std::string_view(wait)!="1")throw std::runtime_error("Host stop wheel renewal wait");
    const auto parse=[](const char* value,Time period) {
        if(!value)throw std::runtime_error("Host stop phase missing");
        const std::string_view input(value);
        Time phase=0;
        const auto last=input.data()+input.size();
        const auto result=std::from_chars(input.data(),last,phase);
        if(result.ec!=std::errc{} || result.ptr!=last || phase>=period)
            throw std::runtime_error("Host stop phase out of range");
        return phase*ms;
    };
    return WallStopReleasePhases{parse(controller,20),parse(management,10),
        power ? std::optional<Time>(parse(power,10)) : std::nullopt, bool(poll),bool(wait)};
}
void perception_view(std::ostream& out,const central::PerceptionIpcView& v) {
    out<<"{\"initialized\":"<<v.initialized<<",\"available\":"<<v.available
       <<",\"disconnected\":"<<v.disconnected<<",\"state_fault\":"<<v.state_fault
       <<",\"reason\":"<<static_cast<unsigned>(v.reason)<<",\"transport_fault\":"<<static_cast<unsigned>(v.transport_fault)
       <<",\"received\":"<<v.received<<",\"rejected\":"<<v.rejected<<",\"accepted_results\":"<<v.accepted_results
       <<",\"polls\":"<<v.polls<<",\"unavailable\":"<<v.unavailable<<",\"budget_hits\":"<<v.budget_hits
       <<",\"sequence\":"<<v.sequence<<",\"observed_wall_ns\":"<<v.observed_wall_ns<<",\"state_frame\":"<<v.state_frame
       <<",\"state_source_ns\":"<<v.state_source_ns<<",\"state_received_wall_ns\":"<<v.state_received_wall_ns
       <<",\"source_enable_ns\":"<<v.source_enable_ns<<",\"wall_enable_ns\":"<<v.wall_enable_ns
       <<",\"frame\":"<<v.frame<<",\"source_ns\":"<<v.source_ns<<",\"expires_ns\":"<<v.expires_ns
       <<",\"received_wall_ns\":"<<v.received_wall_ns<<",\"wall_expires_ns\":"<<v.wall_expires_ns
       <<",\"count\":"<<v.count<<",\"tracks\":"<<v.tracks<<'}';
}
struct Telemetry {Report native;std::optional<central::PerceptionIpcView> perception;};
void packet(const m7_native::Packet& p) {
    if(!p){std::cout<<"null";return;}
    std::cout<<'"'<<std::hex<<std::setfill('0');
    for(std::size_t i=0;i<p->size;++i)std::cout<<std::setw(2)<<unsigned(p->bytes[i]);
    std::cout<<std::dec<<'"';
}
template<std::size_t N> void packets(const std::array<m7_native::Packet,N>& p) {
    std::cout<<'[';for(unsigned i=0;i<N;++i){if(i)std::cout<<',';packet(p[i]);}std::cout<<']';
}
m7_native::Input proof(const Report& r) {
    m7_native::Input in;
    if(r.native_export) {
        const auto& e=*r.native_export;in.observed=e.observed;in.enable=e.enable;in.normal=e.normal;
        in.protection_since=e.protection_since;in.protection_selected_mask=e.protection_selected_mask;
        in.stop_requests=e.stop_requests;in.stop_results=e.stop_results;
        in.actual=e.actual;in.commands=e.commands;in.release=e.release;in.credit=e.credit;in.permission=e.permission;
    }
    in.service_mask=r.service_mask;in.credit_mask=r.credit_mask;in.release_mask=r.release_mask;return in;
}
void emit(const Report& r,bool ready,const m7_native::Output& out,const std::string& why,
          const std::optional<central::PerceptionIpcView>& perception={}) {
    const auto p=proof(r);
    std::cout<<std::setprecision(17)<<"{\"ready\":"<<ready<<",\"eligibility_error\":\""<<why<<"\",\"now_ns\":"<<r.now<<",\"armed\":"<<r.armed
      <<",\"protection_ns\":"<<p.protection_since<<",\"energy_end\":"<<(r.electrical?r.electrical->end:0)
      <<",\"energy_acquired\":"<<r.electrical_acquired<<",\"coil_source\":"<<r.coil_source
      <<",\"coils\":["<<r.coils.close.positive<<','<<r.coils.close.negative<<','<<r.coils.close.precharge<<','<<r.coils.discharge_bus<<']'
      <<",\"settlement\":{\"mechanical_j\":"<<(r.electrical?r.electrical->total_mechanical_j:0)
      <<",\"balance_j\":"<<(r.electrical?r.electrical->balance_j:0)<<"},\"admission\":{\"empty\":"<<out.empty
      <<",\"torque\":"<<out.torque<<",\"pressure\":"<<out.pressure<<",\"oldest\":"<<out.oldest_actuator
      <<",\"expiry\":"<<out.exclusive_expiry<<"},\"native\":{\"observed\":\""<<p.observed<<"\",\"enable\":\""<<p.enable
      <<"\",\"normal\":"<<(p.normal?"true":"false")<<",\"protection_since\":\""<<p.protection_since
      <<"\",\"protection_selected_mask\":"<<p.protection_selected_mask<<",\"service_mask\":"<<p.service_mask
      <<",\"credit_mask\":"<<p.credit_mask<<",\"release_mask\":"<<p.release_mask<<",\"actual\":";
    packets(p.actual);std::cout<<",\"commands\":";packets(p.commands);std::cout<<",\"release\":";packets(p.release);
    std::cout<<",\"credit\":";packets(p.credit);std::cout<<",\"permission\":";packet(p.permission);std::cout<<'}';
    if(perception){std::cout<<",\"perception\":";perception_view(std::cout,*perception);}
    std::cout<<'}'<<std::endl;
}
}
int main(int argc,char** argv) {
    try {
        const char* source_fd = nullptr;
        const bool continuous = argc >= 3 && std::string(argv[argc-2]) == "--continuous-stop-fd";
        const bool rejoin = continuous || (argc >= 3 && std::string(argv[argc-2]) == "--pedestrian-rejoin-fd");
        const bool accept_pedestrian = rejoin || (argc >= 3 && std::string(argv[argc-2]) == "--pedestrian-stop-fd");
        const bool protect_source = accept_pedestrian || (argc >= 3 && std::string(argv[argc-2]) == "--protect-source-fd");
        const bool visual_source = protect_source || (argc >= 3 && std::string(argv[argc-2]) == "--visual-source-fd");
        if (argc >= 3 && (visual_source || std::string(argv[argc-2]) == "--physical-source-fd")) {
            source_fd = argv[argc-1];
            argc -= 2;
        }
        const char* render_fd = nullptr;
        if (argc >= 3 && std::string(argv[argc-2]) == "--render-box-trace-fd") {
            render_fd = argv[argc-1];
            argc -= 2;
        }
        if(argc<4 || argc==7 || argc==9)throw std::runtime_error("carla_wall_owner signal-file trace-prefix scenario [5|10] [30|50 HV dependency ms] [--perception-shadow fd:source-clock:wall-clock]");
        const Time model_step=argc>=5?std::stoull(argv[4])*ms:10*ms;
        const Time hv_dependency=argc>=6?std::stoull(argv[5])*ms:30*ms;
        if(model_step!=5*ms && model_step!=10*ms)throw std::runtime_error("wall model step");
        if(hv_dependency!=30*ms && !(model_step==5*ms && hv_dependency==50*ms))throw std::runtime_error("wall HV policy");
        std::unique_ptr<central::PerceptionIpcShadow> perception,next_perception_session;
        unsigned endurance=0;
        if(argc>=10) {
            if(std::string(argv[8])!="--endurance-seconds")throw std::runtime_error("explicit endurance option");
            const std::string duration(argv[9]);
            if(duration!="30" && duration!="300")throw std::runtime_error("declared endurance duration");
            endurance=duration=="30"?30:300;
            if((endurance!=30 && endurance!=300) || model_step!=5*ms)throw std::runtime_error("endurance profile");
        }
        if (render_fd && endurance != 30) throw std::runtime_error("render box trace requires 30s paired Host");
        RenderBoxTrace rendered_boxes(render_fd, source_fd, visual_source, continuous);
        const Time perception_period = (source_fd ? 5 : 20) * ms;
        const Time diagnostic_horizon=(endurance?endurance+5:19)*1000*ms;
        const auto service=wall_service_options(argc,argv,endurance,continuous);
        const bool profile_path=service.profile_path;
        const Time service_period=service.period_ns;
        const auto perception_capacity=static_cast<std::size_t>(endurance?(endurance+5)*1000*ms/perception_period+1:1000);
        if(argc>=8) {
            if(std::string(argv[6])!="--perception-shadow")throw std::runtime_error("shadow-only perception option");
            std::string value=argv[7];std::array<std::uint64_t,3> parts{};std::size_t begin=0;
            for(unsigned i=0;i<3;++i) {
                const auto end=value.find(':',begin);const auto token=value.substr(begin,end==std::string::npos?end:end-begin);
                if(token.empty() || token.find_first_not_of("0123456789")!=std::string::npos || (i<2)==(end==std::string::npos))throw std::runtime_error("shadow IPC identity syntax");
                parts[i]=std::stoull(token);begin=end+1;
            }
            if(parts[0]>static_cast<std::uint64_t>(std::numeric_limits<int>::max()))throw std::runtime_error("shadow IPC descriptor range");
            if(rejoin)next_perception_session=std::make_unique<central::PerceptionIpcShadow>(dup(static_cast<int>(parts[0])),43,parts[1],parts[2]);
            perception=std::make_unique<central::PerceptionIpcShadow>(static_cast<int>(parts[0]),42,parts[1],parts[2]);
        }
        std::ifstream profile(argv[3]);std::vector<RequestPhase> phases;std::string line;
        while(std::getline(profile,line)) {
            if(line.empty() || line[0]=='#')continue;
            RequestPhase p{};unsigned hold=0;std::istringstream in(line);
            if(!(in>>p.end_ms>>p.acceleration>>p.curvature>>p.braking>>hold) || hold>1)throw std::runtime_error("scenario");
            p.hold=hold;phases.push_back(p);
        }
        if(phases.empty())throw std::runtime_error("empty scenario");
        std::uint32_t actor;Time model,session,generation;std::string start,run;
        if(!(std::cin>>start>>actor>>model>>session>>generation>>run) || start!="START" || !session || !generation ||
           run.size()!=36 || run.find_first_not_of("0123456789abcdefABCDEF-")!=std::string::npos)throw std::runtime_error("start protocol");
        std::getline(std::cin,line);
        const int fd=open(argv[1],O_RDWR|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
        if(fd<0)throw std::runtime_error("bridge create");
#ifdef STRATADRIVE_M12_JOURNAL
        if(continuous || rejoin)throw std::runtime_error("separate M12 wall profile");
        const auto bridge_bytes=sizeof(m7_native::WallRuntimeBridge);
#else
        const auto bridge_bytes=continuous ? sizeof(m7_native::WallStopBridge) : rejoin ? sizeof(m7_native::WallRejoinBridge) : sizeof(m7_native::WallBridge);
#endif
        if(ftruncate(fd,bridge_bytes)) {close(fd);throw std::runtime_error("bridge resize");}
        void* memory=mmap(nullptr,bridge_bytes,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);close(fd);
        if(memory==MAP_FAILED)throw std::runtime_error("bridge map");
        auto* stop_bridge=continuous ? new(memory) m7_native::WallStopBridge{} : nullptr;
        auto* handover=stop_bridge ? &stop_bridge->recovery : rejoin ? new(memory) m7_native::WallRejoinBridge{} : nullptr;
#ifdef STRATADRIVE_M12_JOURNAL
        auto* extended=new(memory) m7_native::WallRuntimeBridge{};
        auto* bridge=&extended->original;
        m7_native::SharedReader<m7_native::WallApplied> applied_reader;
        m7_native::WallApplied applied;
#else
        auto* bridge=handover ? &handover->original : new(memory) m7_native::WallBridge;
#endif
        auto* epoch_signal=&bridge->signal;
        Time rejoined_ns=0;
        const auto initial=WallExecutionWatch::now()+(endurance?1000:50)*ms;
        bridge->signal={m7_native::wall_signal_magic,initial,42,0};bridge->actor=actor;bridge->model_initial=model;
        if(handover)handover->next={m7_native::wall_signal_magic,initial,43,0};
        bridge->model_step=model_step;
        bridge->session=session;bridge->generation=generation;std::memcpy(bridge->run,run.c_str(),37);
#ifdef STRATADRIVE_M12_JOURNAL
        m12::WallObservation observation(*bridge);
        m12::WallJournal journal(std::string(argv[2])+"-ev.sqlite",*bridge);
#endif
        WallRig rig({1,42,7},actor,initial,model,model_step,hv_dependency,endurance);rig.request_profile(std::move(phases));
        const auto stop_phases=continuous ? stop_release_phases() : std::nullopt;
        if(continuous) rig.enable_continuous_stop(stop_phases);
        const bool align_poll=stop_phases && stop_phases->poll_on_controller_grid;
        Time poll_origin=initial;
        if(align_poll)poll_origin+=(stop_phases->controller%perception_period+perception_period-initial%perception_period)%perception_period;
        runtime::LatestSnapshot<Telemetry> latest;
        std::atomic<bool> done{false},trip{false};
        WallExecutionWatch watch(initial+ms,diagnostic_horizon,profile_path);rig.execution_watch(&watch);
        m7_native::SharedReader<m7_native::SharedReceipt> reader;
        m7_native::SharedWriter<m7_native::SharedProof> writer;
        m7_native::SharedWriter<m7_native::SharedStopProof> stop_writer;
        struct Row {Time now,energy,source,protect;bool armed;Time hv_source,hv_dependency;unsigned stop_state,stop_fault;bool power_off;};
        std::vector<Row> rows;rows.reserve(static_cast<std::size_t>(diagnostic_horizon/service_period)+1);std::string failure;
        std::vector<m7_native::NativePath> path_rows;
        if(profile_path)path_rows.reserve(static_cast<std::size_t>(diagnostic_horizon/service_period)+1);
        struct PerceptionRow {central::PerceptionIpcView view;Time native_observed,enable,ipc_service_ns;bool armed,failed;std::array<m7_native::Packet,3> actual;};
        std::vector<PerceptionRow> perception_rows;if(perception)perception_rows.reserve(perception_capacity);
        const bool wake_profile = profile_path && endurance;
        NativeWakeTrace wake_trace(wake_profile);
        std::array<int,4> page_errors{};
        if (wake_profile) page_errors = {populate_trace(rows), populate_trace(path_rows),
                                          populate_trace(perception_rows), wake_trace.populate()};
        std::optional<central::PerceptionIpcView> perception_latest;
        std::size_t controller_releases=0;
        Time next_perception=align_poll ? poll_origin : 0;bool perception_root_error=false;
        struct ObservedOwner {Time observed,enable;bool armed,failed;std::array<m7_native::Packet,3> actual;};
        ObservedOwner preceding{};
        auto poll_perception=[&](Time observed,Time enable,bool armed,bool failed,const std::array<m7_native::Packet,3>& actual) {
            if(enable && (!rejoined_ns || enable>=rejoined_ns) && !perception->observe_native_init(rejoined_ns?43:42,enable))perception_root_error=true;
            const auto poll_begin=WallExecutionWatch::now();
            perception_latest=perception->poll(poll_begin);
            rendered_boxes.observe(*perception_latest, [] { return WallExecutionWatch::now(); });
            const auto poll_elapsed=WallExecutionWatch::now()-poll_begin;
            if(perception_rows.size()<perception_capacity)perception_rows.push_back({*perception_latest,observed,enable,poll_elapsed,armed,failed,actual});
            else throw std::runtime_error("bounded native perception trace");
            next_perception=poll_origin+((WallExecutionWatch::now()-poll_origin)/perception_period+1)*perception_period;
        };
        simulation::runtime_support::ThreadInfo owner_info,io_info;owner_info.capture();
        simulation::runtime_support::sleep_until(initial);
        std::cout<<"{\"initial\":"<<initial<<",\"bridge_bytes\":"<<bridge_bytes<<",\"model_step_ns\":"<<model_step<<",\"hv_dependency_ns\":"<<hv_dependency<<",\"service_period_ns\":"<<service_period<<"}"<<std::endl;
        std::thread io([&] {
            io_info.capture();
            try {
                while(!done.load()) {
                    pollfd input{STDIN_FILENO,POLLIN,0};if(::poll(&input,1,20)<=0)continue;
                    if(!std::getline(std::cin,line))break;
                    if(line=="STOP")break;
                    if(line=="PROTECT"){trip.store(true);std::cout<<"{\"requested\":true}"<<std::endl;continue;}
                    if(line!="GET")throw std::runtime_error("control operation");
                    auto r=latest.read();if(r)emit(r->native,false,{},"",r->perception);else std::cout<<"{\"ready\":false}"<<std::endl;
                }
            }catch(const std::exception& e){std::cerr<<"IO "<<e.what()<<'\n';trip.store(true);}
            __atomic_store_n(&bridge->stop,1ULL,__ATOMIC_RELEASE);done.store(true);
        });
        Time source_protection_service=0;
        Time consumed=0;auto wake=initial+service_period;
        try {
            while(!done.load() && wake<initial+diagnostic_horizon) {
                NativeWakeSample sleep;
                if (wake_profile) {
                    sleep.due = wake;
                    if (!path_rows.empty()) {
                        sleep.previous_publish = path_rows.back().published;
                        sleep.previous_cpu = path_rows.back().cpu_end;
                    }
                    sleep.before = WatchThreadStamp::capture();
                    sleep.before_sleep = WallExecutionWatch::now();
                }
                simulation::runtime_support::sleep_until(wake);auto now=WallExecutionWatch::now();
                if (wake_profile) {
                    sleep.after_sleep = now;
                    sleep.after = WatchThreadStamp::capture();
                }
                if(__atomic_load_n(&bridge->server_trip,__ATOMIC_ACQUIRE))rig.protect("physics completed after authority expiry");
#ifdef STRATADRIVE_M12_JOURNAL
                if(observation.expired(now))rig.protect("Host original wheel return expired");
#endif
                if(trip.load())rig.protect("trusted adapter safety request");
                std::optional<WallReceipt> receipt;m7_native::SharedReceipt value;
                m7_native::NativePath path;
                if(profile_path){const auto t=m7_native::path_stamp();path.wake=wake;path.read_begin=t.wall;path.cpu_begin=t.cpu;}
                if (wake_profile) {
                    sleep.read_begin = path.read_begin;
                    wake_trace.observe(sleep, service_period);
                }
                if(reader.read(bridge->receipt,value) && value.frame!=consumed) {
                    if(profile_path){path.frame=value.frame;path.acquired_begin=value.acquired_begin;}
                    m7_external::CarlaWork c;auto& w=c.work;
                    w.frame=value.frame;w.begin=value.begin;w.end=value.end;w.oldest=w.begin;w.torque=value.torque;w.dt=value.dt;w.sleeping=value.sleeping;
                    w.wheel={value.wheel_begin,{7,static_cast<std::uint32_t>(w.frame-1),w.begin},w.begin};
                    std::copy(std::begin(value.means),std::end(value.means),w.rear_mean.begin());
                    c.applied=value.applied;c.acquired_begin=value.acquired_begin;c.acquired_end=value.acquired_end;c.oldest=value.oldest;c.coil_source=value.coil_source;
                    c.coils={{bool(value.coils&1),bool(value.coils&2),bool(value.coils&4)},bool(value.coils&8)};
                    if(value.coils>15 || value.sleeping>1)rig.protect("shared receipt encoding");
                    receipt=WallReceipt{{actor,w.frame,c.acquired_begin,{value.omega[0],value.omega[1],value.omega[2],value.omega[3]}},w,wall_domain,c};
                    consumed=w.frame;
                }
                if(profile_path)path.read_end=WallExecutionWatch::now();
                now=WallExecutionWatch::now();
                if (protect_source && !source_protection_service && rendered_boxes.source_fault_ns()) {
                    source_protection_service=now;
                    rig.protect("physical scene source transport lost");
                }
                if(handover && !rejoined_ns && !__atomic_load_n(&bridge->server_trip,__ATOMIC_ACQUIRE) &&
                   !trip.load() && !rendered_boxes.source_fault_ns() && rig.ready_for_rejoin(now)) {
                    const auto barrier=__atomic_load_n(&handover->barrier_ns,__ATOMIC_ACQUIRE);
                    if(barrier && barrier<=now) {
                        rig.reinitialize(43,now);
                        perception.swap(next_perception_session);
                        perception_latest.reset();
                        rendered_boxes.rejoin(43);
                        epoch_signal=&handover->next;
                        rejoined_ns=now;
                    } else if(!handover->request_ns)
                        __atomic_store_n(&handover->request_ns,now,__ATOMIC_RELEASE);
                }
                const bool did_rejoin=handover && rejoined_ns==now;
                const bool perception_due=accept_pedestrian && !did_rejoin && perception && now>=next_perception;
                if(perception_due) {
                    poll_perception(preceding.observed,preceding.enable,preceding.armed,preceding.failed,preceding.actual);
                }
                const auto service_now=accept_pedestrian && !did_rejoin && (perception_due || !align_poll)
                    ? WallExecutionWatch::now() : now;
                auto candidate=accept_pedestrian && perception_latest ? rendered_boxes.pedestrian(*perception_latest,service_now) : std::nullopt;
                if(continuous && (rendered_boxes.closed() || (perception_latest &&
                   (perception_latest->disconnected || perception_latest->state_fault))))
                    rig.protect("continuous stop input transport fault");
                const auto current_state=perception_latest && perception_latest->initialized &&
                    !perception_latest->state_fault && !perception_latest->disconnected
                    ? perception_latest->state_received_wall_ns : 0;
                auto r=rig.service(service_now,receipt,candidate,current_state);
                now=service_now;
                if(profile_path){path.service_begin=now;path.service_end=WallExecutionWatch::now();}
                if(r.failed){m7_native::wall_trip(epoch_signal);if(failure.empty())failure=r.reason;}
                const auto& n=r.native;const auto in=proof(n);
                if (visual_source && n.controller_releases != controller_releases) {
                    rendered_boxes.release(n.controller_releases,now,WallExecutionWatch::now(),n.armed,
                                           perception_latest ? &*perception_latest : nullptr);
                    controller_releases=n.controller_releases;
                }
                if(!accept_pedestrian && perception && now>=next_perception)
                    poll_perception(in.observed,in.enable,n.armed,r.failed,in.actual);
                if(accept_pedestrian)preceding={in.observed,in.enable,n.armed,r.failed,in.actual};
                m7_native::SharedProof shared;
                shared.observed=in.observed;shared.enable=in.enable;shared.protection_since=in.protection_since;shared.normal=in.normal;
                shared.selected=in.protection_selected_mask;shared.service=in.service_mask;shared.credit_mask=in.credit_mask;shared.release_mask=in.release_mask;
                for(unsigned i=0;i<3;++i){shared.actual[i]=m7_native::shared_packet(in.actual[i]);shared.commands[i]=m7_native::shared_packet(in.commands[i]);}
                for(unsigned i=0;i<8;++i)shared.release[i]=m7_native::shared_packet(in.release[i]);
                for(unsigned i=0;i<7;++i)shared.credit[i]=m7_native::shared_packet(in.credit[i]);
                shared.permission=m7_native::shared_packet(in.permission);
                shared.coil_source=n.coil_source;shared.coils=unsigned(n.coils.close.positive)|unsigned(n.coils.close.negative)*2|unsigned(n.coils.close.precharge)*4|unsigned(n.coils.discharge_bus)*8;
                if(n.electrical){shared.energy_end=n.electrical->end;shared.total_mechanical=n.electrical->total_mechanical_j;shared.balance=n.electrical->balance_j;
                    const auto& e=*n.electrical;shared.soc=e.soc;shared.chemical=e.chemical_j;shared.motor_loss=e.motor_loss_j;
                    shared.auxiliary=e.auxiliary_j;shared.ohmic=e.ohmic_j;shared.capacitor=e.capacitor_delta_j;shared.circuit=e.circuit_loss_j;}
#ifdef STRATADRIVE_M12_JOURNAL
                if(receipt){
                    if(!applied_reader.read(extended->applied,applied) || applied.frame!=value.frame)
                        throw std::runtime_error("wall applied proof and receipt differ");
                    observation.publish(value);
                }
                journal.observe(receipt ? &value : nullptr,receipt ? &applied : nullptr,shared);
                __atomic_store_n(&extended->durable_frame,journal.durable_frame(),__ATOMIC_RELEASE);
#endif
                if(stop_bridge) {
                    m7_native::SharedStopProof selection{};
                    selection.motion=shared;
                    for(unsigned i=0;i<3;++i) {
                        selection.requests[i]=m7_native::shared_packet(in.stop_requests[i]);
                        selection.results[i]=m7_native::shared_packet(in.stop_results[i]);
                    }
                    stop_writer.publish(stop_bridge->proof,selection);
                } else writer.publish(bridge->proof,shared);
                if(did_rejoin)__atomic_store_n(&handover->committed_ns,now,__ATOMIC_RELEASE);
                latest.publish({n,perception_latest});
                if(profile_path) {
                    const auto t=m7_native::path_stamp();path.published=t.wall;path.cpu_end=t.cpu;
                    if(path_rows.size()==path_rows.capacity())throw std::runtime_error("bounded state path trace");
                    path_rows.push_back(path);
                }
                rows.push_back({now,shared.energy_end,n.sensor_wheel?n.sensor_wheel->source:0,r.protected_at,n.armed,n.hv_source,n.hv_dependency,unsigned(n.stop_state),unsigned(n.stop_fault),n.power_off});
                wake=next_wall_service(initial,WallExecutionWatch::now(),service_period);
            }
        }catch(const std::exception& e){failure=std::string("owner exception: ")+e.what();}
        __atomic_store_n(&bridge->stop,1ULL,__ATOMIC_RELEASE);m7_native::wall_trip(epoch_signal);done.store(true);io.join();
#ifdef STRATADRIVE_M12_JOURNAL
        journal.finish();
        __atomic_store_n(&extended->durable_frame,journal.durable_frame(),__ATOMIC_RELEASE);
#endif
        if(handover) {
            std::ofstream out(std::string(argv[2])+"-rejoin.json");
            out<<"{\"actor\":"<<actor<<",\"generation\":"<<generation<<",\"request_ns\":"<<handover->request_ns
               <<",\"barrier_ns\":"<<handover->barrier_ns<<",\"committed_ns\":"<<rejoined_ns
               <<",\"retired_signal_fault\":"<<bridge->signal.fault<<"}\n";
        }
        if (accept_pedestrian) for(unsigned epoch=42;epoch<=(rejoin?43U:42U);++epoch) {
            std::ofstream out(std::string(argv[2])+(epoch==42?"-pedestrian-stop.json":"-rejoined-stop.json"));
            if(const auto admission=rig.stop_admission(epoch)) {
                const auto& p=admission->input;
                out<<"{\"epoch\":"<<p.epoch<<",\"physical_frame\":"<<p.physical_frame
                   <<",\"renderer_frame\":"<<p.renderer_frame<<",\"source_ns\":"<<p.source_ns
                   <<",\"acquired_ns\":"<<p.acquired_ns<<",\"callback_ns\":"<<p.callback_ns
                   <<",\"state_received_ns\":"<<p.state_received_ns<<",\"expires_ns\":"<<p.deadline()
                   <<",\"release\":"<<admission->release<<",\"accepted_ns\":"<<admission->service_ns
                   <<",\"checked_ns\":"<<admission->checked_ns<<",\"sequence\":"<<admission->sequence<<"}\n";
            } else out<<"null\n";
            out.close();
            if(!out)throw std::runtime_error("pedestrian stop trace write");
        }
        if(continuous) {
            std::ofstream out(std::string(argv[2])+"-stop-requests.csv");
            out<<"epoch,release,sequence,service_ns,checked_ns,request_expiry_ns,physical_frame,renderer_frame,source_ns,acquired_ns,scene_deadline_ns,person,received_ns,source_witness_ns,visual_witness_ns,current_state_ns,scheduled_ns\n";
            for(const auto& event:rig.stop_requests()) {
                const auto& p=event.input;
                out<<p.epoch<<','<<event.release<<','<<event.sequence<<','<<event.service_ns<<','<<event.checked_ns
                   <<','<<event.request_expiry_ns<<','<<p.physical_frame<<','<<p.renderer_frame<<','<<p.source_ns
                   <<','<<p.acquired_ns<<','<<p.deadline()<<','<<p.person<<','<<p.received_ns<<','<<p.source_witness_ns<<','
                   <<p.visual_witness_ns<<','<<event.current_state_ns<<','<<event.scheduled_ns<<'\n';
            }
            std::ofstream states(std::string(argv[2])+"-stop-states.csv");
            states<<"now,state,fault,power_off,protection\n";
            for(const auto& r:rows)
                states<<r.now<<','<<r.stop_state<<','<<r.stop_fault<<','<<r.power_off<<','<<r.protect<<'\n';
            states.close();
            if(!states)throw std::runtime_error("continuous stop state trace write");
            out.close();
            if(!out)throw std::runtime_error("continuous stop trace write");
        }
        watch.write(std::string(argv[2])+"-wall.csv");
        watch.write_profile(std::string(argv[2])+"-monitor");
        std::ofstream trace(std::string(argv[2])+".csv");trace<<"now,energy_end,wheel_source,protection,armed,hv_source,hv_dependency\n";
        for(const auto& r:rows)trace<<r.now<<','<<r.energy<<','<<r.source<<','<<r.protect<<','<<r.armed<<','<<r.hv_source<<','<<r.hv_dependency<<'\n';
        if(profile_path) {
            std::ofstream path(std::string(argv[2])+"-state-path.csv");
            path<<"wake_ns,read_begin_ns,read_end_ns,frame,acquired_begin_ns,service_begin_ns,service_end_ns,proof_publish_ns,cpu_begin_ns,cpu_end_ns\n";
            for(const auto& r:path_rows)path<<r.wake<<','<<r.read_begin<<','<<r.read_end<<','<<r.frame<<','<<r.acquired_begin<<','<<r.service_begin<<','<<r.service_end<<','<<r.published<<','<<r.cpu_begin<<','<<r.cpu_end<<'\n';
            if(!path)throw std::runtime_error("state path trace write");
        }
        rendered_boxes.write(argv[2]);
        if (protect_source) {
            std::ofstream out(std::string(argv[2])+"-source-protection.json");
            out << "{\"source_fault_ns\":" << rendered_boxes.source_fault_ns()
                << ",\"protection_service_ns\":" << source_protection_service << "}\n";
            out.close();
            if (!out) throw std::runtime_error("source loss trace write");
        }
        if (wake_profile) wake_trace.write(argv[2], page_errors);
        std::ofstream meta(std::string(argv[2])+".json");meta<<"{\"first_fault\":\""<<failure<<"\",\"initial\":"<<initial<<",\"diagnostic_horizon_ns\":"<<diagnostic_horizon<<",\"hv_dependency_ns\":"<<hv_dependency<<",\"service_period_ns\":"<<service_period<<",\"owner\":";
        owner_info.write_json(meta);meta<<",\"io\":";io_info.write_json(meta);meta<<"}\n";
        std::ofstream drive_fault(std::string(argv[2])+"-drive-fault.json");
        write_drive_fault(drive_fault,rig.drive_fault_observation());
        if(!drive_fault)throw std::runtime_error("drive fault trace write");
        if(perception) {
            std::ofstream startup(std::string(argv[2])+"-startup.json");write_startup_observations(startup,rig.startup_observations());
            if(!startup)throw std::runtime_error("startup trace write");
            std::ofstream trace(std::string(argv[2])+"-perception.jsonl");trace<<std::setprecision(17);
            for(const auto& row:perception_rows) {
                trace<<"{\"native_observed_ns\":"<<row.native_observed<<",\"native_enable_ns\":"<<row.enable
                     <<",\"ipc_service_ns\":"<<row.ipc_service_ns<<",\"native_armed\":"<<row.armed<<",\"native_failed\":"<<row.failed<<",\"root_error\":"<<perception_root_error
                     <<",\"perception\":";perception_view(trace,row.view);
                trace<<",\"actual\":[";
                for(std::size_t i=0;i<3;++i) {
                    if(i)trace<<',';
                    const auto& p=row.actual[i];
                    if(!p){trace<<"null";continue;}
                    trace<<'"'<<std::hex<<std::setfill('0');
                    for(std::size_t j=0;j<p->size;++j)trace<<std::setw(2)<<unsigned(p->bytes[j]);
                    trace<<std::dec<<'"';
                }
                trace<<"]}\n";
            }
            if(!trace)throw std::runtime_error("shadow trace write");
        }
        if(continuous) {
            std::ofstream transport(std::string(argv[2])+"-stop-transport.csv");
            const auto overflow_mask=rig.write_stop_transport(transport);
            transport.close();
            std::ofstream status(std::string(argv[2])+"-stop-transport-status.json");
            status<<"{\"overflow_mask\":"<<overflow_mask<<",\"write_ok\":"<<(transport?"true":"false")<<"}\n";
        }
        munmap(bridge,bridge_bytes);return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
