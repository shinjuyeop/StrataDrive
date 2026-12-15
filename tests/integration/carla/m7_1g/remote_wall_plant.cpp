// Host response/EV owner, including independent terminal contactor control.
#include "plant_proof_wire.hpp"
#include "applied_batch.hpp"
#include "actuator_electrical.hpp"
#include "wall_journal.hpp"
#include "publication_capture.hpp"
#include <atomic>
#include <charconv>
#include <cstdio>
#include <fcntl.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <poll.h>
#include <string_view>
#include <sys/mman.h>
#include <sys/stat.h>
#include <thread>

using namespace stratadrive;
using namespace m12;
namespace {
// Local SOCK_SEQPACKET only. Keep the raw wheel bits and the two distinct
// clocks of the settled receipt. No file access or queue wait on the owner.
class PoseFeed {
    struct Packet {
        std::array<uint8_t,36> run;
        uint32_t version;
        uint64_t session, actor, frame, model_end, acquired_end, published;
        double omega[4];
    };
    static_assert(sizeof(Packet)==120);
    int fd_=-1;
    bool failed_=false;
public:
    PoseFeed() {
        const auto* value=std::getenv("STRATADRIVE_M13_POSE_FD");
        if (!value) return;
        const auto* end=value+std::strlen(value);
        const auto parsed=std::from_chars(value,end,fd_);
        int type=0;
        socklen_t size=sizeof(type);
        demand(parsed.ec==std::errc{} && parsed.ptr==end && fd_>2 &&
               !getsockopt(fd_,SOL_SOCKET,SO_TYPE,&type,&size) && type==SOCK_SEQPACKET,
               "invalid local pose channel");
    }
    void publish(const Header& h,const m7_native::SharedReceipt& r) {
        if (fd_<0) return;
        const Packet row{h.run,1,h.session,h.actor,r.frame,r.end,r.acquired_end,now(),
                         {r.omega[0],r.omega[1],r.omega[2],r.omega[3]}};
        if (send(fd_,&row,sizeof(row),MSG_DONTWAIT|MSG_NOSIGNAL)!=sizeof(row)) {
            // Never skip ahead over a lost frame. Leave the independent
            // physical owner running and reject this run at shutdown.
            failed_=true;
            shutdown(fd_,SHUT_WR);
            close(fd_);
            fd_=-1;
        }
    }
    bool failed() const { return failed_; }
};

// Reserve ext4 blocks on the already opened output without adding artificial wire records.
class HostWireReservation {
    std::unique_ptr<FILE, decltype(&std::fclose)> file_{nullptr, &std::fclose};
public:
    void prepare(const std::string& prefix, Time frames) {
        constexpr off_t bytes_per_frame = 80 * 1024;
        demand(frames <= static_cast<Time>(std::numeric_limits<off_t>::max()/bytes_per_frame), "wire reservation size");
        decltype(file_) opened(std::fopen((prefix+"-wire.bin").c_str(), "r+b"), &std::fclose);
        demand(bool(opened), "open new wire file for reservation");
        const int fd=fileno(opened.get());
        struct stat status{};
        demand(fstat(fd,&status)==0 && S_ISREG(status.st_mode) && status.st_size==0, "expected empty wire file");
        const off_t bytes=static_cast<off_t>(frames)*bytes_per_frame;
        const auto begin=now();
        demand(fallocate(fd,FALLOC_FL_KEEP_SIZE,0,bytes)==0, "reserve Host wire blocks");
        file_=std::move(opened);
        const auto end=now();
        demand(fstat(fd,&status)==0 && status.st_size==0 && status.st_blocks*512>=bytes, "verify wire allocation");
        std::ofstream report(prefix+"-wire-reservation.json");
        report<<"{\"requested_bytes\":"<<bytes<<",\"allocated_bytes\":"<<status.st_blocks*512
              <<",\"logical_bytes\":"<<status.st_size<<",\"begin_ns\":"<<begin<<",\"end_ns\":"<<end<<"}\n";
        report.close();
        demand(bool(report),"write wire allocation evidence");
    }
    bool release() {
        if(!file_)return true;
        struct stat status{};
        const int fd=fileno(file_.get());
        // Both producer and writer have finished. Keep every byte at the logical EOF.
        bool ok=fstat(fd,&status)==0 && ftruncate(fd,status.st_size)==0;
        file_.reset();
        return ok;
    }
    ~HostWireReservation() { release(); }
};

struct SourceHistory {
    struct Sample {
        Time stamp = 0;
        Time mapped = 0;
        double value = 0;
    };
    using Cohort = std::array<Sample, 4>; // steering, brake, drive torque, rear wheel
    std::array<Cohort, 128> sent{};
    size_t cursor = 0;
    template<class Map> void remember(const simulation::OwnerSensors &s, Map map) {
        Cohort sample{};
        if (s.angle)
            sample[0] = {s.angle->source_time_ns, map(s.angle->source_time_ns), s.angle->angle_rad};
        if (s.pressure)
            sample[1] = {s.pressure->source_time_ns, map(s.pressure->source_time_ns), s.pressure->pressure_pa};
        if (s.torque)
            sample[2] = {s.torque->source_time_ns, map(s.torque->source_time_ns), s.torque->torque_nm};
        if (s.drive.wheel_speed)
            sample[3] = {s.drive.wheel_speed->identity.source_time_ns, map(s.drive.wheel_speed->identity.source_time_ns), s.drive.wheel_speed->value};
        sent[cursor++ % sent.size()] = sample;
    }
    template <class Frame> static std::optional<Frame> actual(const m7_native::SharedPacket &packet) {
        const auto msg = remote::decode_owner_message(packet.bytes, packet.size);
        const auto *feedback = msg ? std::get_if<transport::Feedback>(&msg->payload) : nullptr;
        const auto *value = feedback ? std::get_if<Frame>(feedback) : nullptr;
        return value ? std::optional<Frame>(*value) : std::nullopt;
    }
    std::optional<Time> original(const m7_native::SharedProof &p, int64_t lower, int64_t upper,
                                 Time admitted, const clock_bridge::History* clock) const {
        const auto sf = actual<can::SteeringFrame>(p.actual[0]);
        const auto bf = actual<can::BrakeFrame>(p.actual[1]);
        const auto df = actual<can::DriveFrame>(p.actual[2]);
        const auto s = sf ? can::decode_steering_frame(*sf) : std::nullopt;
        const auto b = bf ? can::decode_brake_frame(*bf) : std::nullopt;
        const auto d = df ? can::decode_drive_frame(*df) : std::nullopt;
        if (!s || !s->angle_rad || !b || !b->pressure_pa || !d || !d->torque_nm || !d->wheel_speed)
            return {};
        const Cohort nx{{{s->source_time_ns, 0, *s->angle_rad},
                         {b->source_time_ns, 0, *b->pressure_pa},
                         {d->source_time_ns, 0, *d->torque_nm},
                         {d->wheel_speed->source_time_ns, 0, d->wheel_speed->value_rad_s}}};
        constexpr std::array<double, 4> quantum{.0001, 1000., .1, .01};
        Time oldest = UINT64_MAX;
        for (unsigned i = 0; i < nx.size(); ++i) {
            const auto match=std::find_if(sent.begin(),sent.end(),[&](const Cohort& row) {
                return row[i].stamp && row[i].mapped==nx[i].stamp &&
                       std::abs(row[i].value-nx[i].value)<=.50000001*quantum[i];
            });
            if(match==sent.end()) return {};
            oldest=std::min(oldest,(*match)[i].stamp);
        }
        const auto nx_oldest=std::min({nx[0].stamp,nx[1].stamp,nx[2].stamp,nx[3].stamp});
        if((clock ? clock->first_host(nx_oldest,clock->snapshot()) :
                    project(project(oldest,lower),-upper))!=admitted) return {};
        return oldest;
    }
};

struct Link {
    const bool echo_applied = active_receipts();
    uint64_t applied_observed = 0;
    Stream stream;
    Header scope;
    uint64_t sent = 0, received = 0, ping_at = 0, last_frame = 0;
    bool ping_pending = false;
    Time end_count = 0, end_sent = 0, end_ack = 0, last_actual_frame = 0;
    int64_t lower = INT64_MIN, upper = INT64_MAX;
    Time at = 0;
    unsigned samples = 0;
    clock_bridge::Filter filter;
    clock_bridge::History* clock=nullptr;
    Time source(Time t) const {
        const auto mapped=clock ? clock->source(t,clock->snapshot()) : project(t,lower);
        demand(!t || mapped,"missing clock source generation");
        return mapped;
    }
    m7_native::SharedProof motion_state{};
    OutputsArray outputs;
    Time outputs_at = 0, received_observed = 0, motion_sequence = 0;
    bool discard_outputs = false;
    SourceHistory history;
    std::ofstream clock_log;
    using ClockRow = std::array<Time, 4>;
    std::unique_ptr<runtime::AsyncEvidence<ClockRow>> clock_evidence;
    // Bounded in-memory records; write the originals after leaving FIFO service.
    WireLog evidence;
    Link(int fd, Header h, const std::string &prefix)
        : stream(fd), scope(h), clock_log(prefix + "-clock.csv"), evidence(prefix + "-wire.bin") {
        clock_log << "a1,b2,b3,a4\n";
        const auto* operating = std::getenv("STRATADRIVE_M13_OPERATING");
        if (operating && std::string_view(operating) == "1")
            clock_evidence = std::make_unique<runtime::AsyncEvidence<ClockRow>>(
                [this](const ClockRow& exchange) { write_clock(exchange); });
    }
    void write_clock(const ClockRow& row) {
        clock_log << row[0] << ',' << row[1] << ',' << row[2] << ',' << row[3] << '\n';
        demand(bool(clock_log), "Host clock evidence write");
    }
    void finish_clock() {
        if (clock_evidence) demand(clock_evidence->finish(), "Host clock evidence drain");
        clock_log.close();
        demand(bool(clock_log), "Host clock evidence close");
    }
    Encoder begin(Time kind) {
        auto h = scope;
        h.sequence = ++sent;
        h.kind = kind;
        Encoder e;
        header(e, h);
        return e;
    }
    void ping() {
        auto e = begin(Ping);
        ping_at = now();
        ping_pending = true;
        e.integer(ping_at);
        stream.send_record(e);
    }
    void poll(bool startup) {
        for (unsigned i = 0; i < 32; ++i) {
            auto b = stream.receive();
            if (!b)
                break;
            auto t = now();
            Decoder d{*b};
            Header h;
            header(d, h);
            demand(same_scope(scope, h) && h.sequence == ++received, "NX output session/order");
            if (h.kind == Pong) {
                Time a, b2, b3;
                d.integer(a);
                d.integer(b2);
                d.integer(b3);
                d.finish();
                demand(ping_pending && a && a == ping_at && a <= t && b2 <= b3 && b3 - b2 <= t - a,
                       "NX clock echo");
                ping_pending = false;
                const auto lo = int64_t(b3) - int64_t(t), hi = int64_t(b2) - int64_t(a);
                if (clock_evidence) demand(clock_evidence->append({a, b2, b3, t}), "Host clock evidence queue full");
                else write_clock({a, b2, b3, t});
                if(clock) {
                    auto x=begin(ClockObservation);
                    x.integer(a); x.integer(b2); x.integer(b3); x.integer(t);
                    stream.send_record(x);
                    auto update=filter.observe({a,b2,b3,t});
                    demand(update==clock_bridge::Update::waiting || update==clock_bridge::Update::published,
                           "clock exchange violates live certificate");
                    ++samples;
                    if(update==clock_bridge::Update::published) {
                        demand(clock->append(filter.published),"clock publication capacity or order");
                        at=t;
                    }
                    continue;
                }
                if (startup) {
                    lower = std::max(lower, lo);
                    upper = std::min(upper, hi);
                    ++samples;
                } else {
                    demand(lo <= upper && lower <= hi, "inconsistent NX clock exchange");
                    if (lo < lower || hi > upper)
                        // A slow exchange cannot renew the fixed bound.
                        continue;
                }
                at = t;
            } else if (h.kind == EndAck) {
                Time frame, durable, count;
                d.integer(frame);
                d.integer(durable);
                d.integer(count);
                d.finish();
                demand(end_sent && !end_ack && frame == last_frame && durable == frame && count == end_count,
                       "NX terminal receipt mismatch");
                end_ack = t;
                return;
            } else {
                demand(h.kind == Outputs, "NX response type");
                m7_native::SharedProof p{};
                OutputsArray o;
                motion(d, p);
                transfer(d, o);
                d.finish();
                demand(p.observed >= received_observed && p.service <= 255 && p.credit_mask <= 255 &&
                           p.release_mask <= 255 && p.normal <= 1,
                       "NX proof metadata");
                received_observed = p.observed;
                evidence.add(*b);
                if (!discard_outputs) {
                    motion_state = p;
                    outputs = o;
                    outputs_at = t;
                    motion_sequence = h.sequence;
                }
            }
        }
    }
    void calibrate() {
        const auto until = now() + 1500000000;
        while ((clock ? !at : samples < 8) || motion_state.service != 255) {
            demand(now() < until, "eight live ECU services and clock bridge required");
            if (!ping_pending && (clock ? !at : samples < 8))
                ping();
            poll(true);
            std::this_thread::sleep_for(std::chrono::microseconds(80));
        }
        if(clock) return;
        demand(lower <= upper && upper - lower <= 2000000, "clock intersection");
        lower -= 1000000;
        upper += 1000000;
    }
    void actual(uint64_t frame, simulation::OwnerSensors s, const m7_native::PhysicalRoutePose *pose) {
        history.remember(s,[&](Time t){return source(t);});
        if(clock) {
            clock_bridge::Range r;
            demand(clock->bounds(s.source_ns,clock->snapshot(),r),"sensor clock expired");
            lower=std::int64_t(r.low)-std::int64_t(s.source_ns);
            upper=std::int64_t(r.high)-std::int64_t(s.source_ns);
        }
        auto e = begin(Actual);
        auto lo = std::bit_cast<uint64_t>(lower), hi = std::bit_cast<uint64_t>(upper);
        e.integer(frame);
        e.integer(lo);
        e.integer(hi);
        e.integer(at);
        transfer(e, s);
        if(pose) {
            if (echo_applied) e.integer(applied_observed);
            auto p=*pose;
            e.integer(p.frame);e.integer(p.source_ns);
            transfer(e,p.x_m);transfer(e,p.y_m);transfer(e,p.yaw_rad);
        }
        evidence.add(e.bytes);
        stream.send_record(e);
        last_actual_frame = frame;
    }
};
m7_external::CarlaWork work(const m7_native::SharedReceipt &r) {
    m7_external::CarlaWork c;
    auto &w = c.work;
    w.frame = r.frame;
    w.begin = w.oldest = r.begin;
    w.end = r.end;
    w.torque = r.torque;
    w.dt = r.dt;
    w.sleeping = r.sleeping;
    w.wheel = {r.wheel_begin, {7, static_cast<uint32_t>(r.frame - 1), r.begin}, r.begin};
    std::copy_n(r.means, 320, w.rear_mean.begin());
    c.applied = r.applied;
    c.acquired_begin = r.acquired_begin;
    c.acquired_end = r.acquired_end;
    c.oldest = r.oldest;
    c.coil_source = r.coil_source;
    c.coils = {{bool(r.coils & 1), bool(r.coils & 2), bool(r.coils & 4)}, bool(r.coils & 8)};
    demand(r.coils <= 15 && r.sleeping <= 1, "CARLA receipt flags");
    return c;
}
void energy(m7_native::SharedProof &p, const m7_external::ElectricalAudit &a) {
    p.energy_end = a.end;
    p.total_mechanical = a.total_mechanical_j;
    p.balance = a.balance_j;
    p.soc = a.soc;
    p.chemical = a.chemical_j;
    p.motor_loss = a.motor_loss_j;
    p.auxiliary = a.auxiliary_j;
    p.ohmic = a.ohmic_j;
    p.capacitor = a.capacitor_delta_j;
    p.circuit = a.circuit_loss_j;
}
} // namespace
int main(int argc, char **argv) try {
    const auto* profile_name=std::getenv("STRATADRIVE_M12_HV_PROFILE");
    const bool hv50=profile_name && std::string(profile_name)=="m12-wall10-hv50-v1";
    demand(!profile_name || hv50 || std::string(profile_name)=="reference","unknown HV profile");
    demand(argc==6 && std::string(argv[4])=="10" && std::string(argv[5])==(hv50?"50":"30"),
           "remote wall HV profile mismatch");
    const char *path = std::getenv("STRATADRIVE_REMOTE_PLANT_SOCKET");
    demand(path, "Plant SSH forwarding path");
    Header h;
    Time model;
    std::string start, run, line;
    demand(bool(std::cin >> start >> h.actor >> model >> h.session >> h.generation >> run) && start == "START" &&
               run.size() == 36 && model && h.actor && h.session && h.generation,
           "CARLA binding");
    std::getline(std::cin, line);
    h.application = 1; // newly created persistent epoch store, exact ACK match required
    auto addr = address(path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    demand(fd >= 0 && !connect(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)), "connect NX Plant");
    const std::string prefix = argv[2];
    PoseFeed pose_feed;
    std::copy(run.begin(), run.end(), h.run.begin());
    pollfd incoming{fd, POLLIN, 0};
    const auto duration_ms=std::getenv("STRATADRIVE_NATIVE_DURATION_MS");
    const Time expected_frames=duration_ms?std::stoull(duration_ms)/10:800;
    demand(expected_frames>0,"empty remote physical horizon");
    HostWireReservation reservation; // destroyed after Link has joined and flushed its wire writer
    Link link(fd, h, prefix);
    const auto reserve=std::getenv("STRATADRIVE_M12_WIRE_RESERVE");
    if(reserve && std::strcmp(reserve,"1")==0)reservation.prepare(prefix,expected_frames);
    const int plant_socket = fd;
    const char *injection_env = std::getenv("STRATADRIVE_WALL_FAULT");
    const std::string injection = injection_env ? injection_env : "";
    const auto* loss_env=std::getenv("STRATADRIVE_M12_SENSOR_LOSS");
    const bool coil_loss=loss_env && std::string(loss_env)=="coil";
    const auto* feedback_fault=std::getenv("STRATADRIVE_M12_TERMINAL_FEEDBACK_LOSS");
    const bool withhold_feedback=feedback_fault && std::string(feedback_fault)=="1";
    demand(!feedback_fault || (withhold_feedback && loss_env && std::string(loss_env)=="wheel"),
           "terminal readback loss requires the wheel loss fixture");
    Time withheld_receipts=0;
    std::optional<std::pair<unsigned,Time>> held_coils;
    demand(injection.empty() || injection=="actuation" || injection=="actual" || injection=="link",
           "unknown private Plant fault");
    Time injected_at=0, injected_frame=0, detected_at=0;
    bool discard_actual=false;
    using namespace m7_native;
    const bool route=std::getenv("STRATADRIVE_M12_ROUTE")!=nullptr;
    const auto profile=std::getenv("STRATADRIVE_BOUNDED_CLOCK");
    const bool bounded=profile && std::string(profile)=="1";
    const auto size = bounded?sizeof(ClockWallBridge):route?sizeof(RouteWallBridge):sizeof(RemoteWallBridge);
    fd = open(argv[1], O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    demand(fd >= 0 && !ftruncate(fd, size), "create remote CARLA bridge");
    void *map = mmap(nullptr, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    demand(map != MAP_FAILED, "map CARLA bridge");
    auto* clock_bridge=bounded?new(map) ClockWallBridge{}:nullptr;
    if(clock_bridge) link.clock=&clock_bridge->history;
    auto *route_bridge=route?(bounded?&clock_bridge->route:new(map) RouteWallBridge{}):nullptr;
    auto &remote = bounded?clock_bridge->route.original:route_bridge?route_bridge->original:*new(map) RemoteWallBridge{};
    SharedReader<PhysicalRoutePose> pose_reader;
    PhysicalRoutePose physical_pose;
    auto &ext = remote.local;
    auto &b = ext.original;
    b.actor = h.actor;
    b.session = h.session;
    b.generation = h.generation;
    b.model_initial = model;
    std::memcpy(b.run, run.c_str(), 37);
    const auto wal_file=std::getenv("STRATADRIVE_M12_WAL_FILE");
    WallJournal journal(wal_file?std::string(wal_file):prefix+"-ev.sqlite", b);
    if(wal_file)demand(!symlink(wal_file,(prefix+"-ev.sqlite").c_str()),"link to durable trial WAL");
    link.calibrate();
    if(!bounded) {
    remote.lower = link.lower;
    remote.upper = link.upper;
    remote.calibrated_at = link.at;
    }
    const auto initial = now() + 5000000;
    b.signal = {wall_signal_magic, initial, h.application, 0};
    m7_external::ActuatorElectrical plant(initial, h.application, m7_external::PlantExecution::CarlaObservedWork,
                                          model);
    SharedWriter<SharedProof> publisher;
    SharedWriter<WallBrakeSample> brake_writer;
    SharedReader<SharedReceipt> reader;
    SharedReader<WallApplied> applied_reader;
    std::optional<m7_external::Wheel> wheel;
    std::atomic<bool> done{false}, trip{false};
    const auto* operating = std::getenv("STRATADRIVE_M13_END_AT_HOLD");
    const bool close_after_hold = operating && std::string_view(operating) == "1";
    std::atomic<uint64_t> frames{0}, terminal_end{0};
    std::this_thread::sleep_until(std::chrono::steady_clock::time_point(std::chrono::nanoseconds(initial)));
    std::cout << "{\"initial\":" << initial << ",\"bridge_bytes\":" << size
              << ",\"model_step_ns\":10000000,\"hv_dependency_ns\":" << (hv50?50000000:30000000) << ",\"service_period_ns\":500000}"
              << std::endl;
    const bool streaming=runtime::carla_streaming_enabled();
    const auto recording=std::getenv("STRATADRIVE_M12_RECORDING");
    PublicationCapture publications(prefix, recording ? recording : "audit", streaming);
    std::thread input([&] {
        while (!done) {
            pollfd p{STDIN_FILENO, POLLIN, 0};
            if (::poll(&p, 1, 20) <= 0)
                continue;
            if (!std::getline(std::cin, line) || line == "STOP")
                break;
            if (line == "PROTECT") {
                trip = true;
                std::cout << "{\"requested\":true}" << std::endl;
            } else if (line == "GET")
                std::cout << "{\"owner\":\"OrinNX\",\"completed_physics\":" << frames.load()
                          << ",\"terminal_end_frame\":" << terminal_end.load() << "}" << std::endl;
            else {
                trip = true;
                break;
            }
        }
        done = true;
    });
    std::ofstream provenance(prefix + "-ev-sources.csv");
    provenance << "frame,admitted_lower,matched_original,begin_wheel,coil,ev_dependency\n";
    std::vector<std::array<Time, 6>> ev_sources;
    ev_sources.reserve(4096);
    std::vector<WallBrakeSample> brake_samples;
    brake_samples.reserve(20000);
    const auto horizon=streaming?(std::stoull(std::getenv("STRATADRIVE_NATIVE_DURATION_MS"))+10000)*1000000:19000000000ULL;
    std::unique_ptr<runtime::AsyncEvidence<std::array<Time,6>>> ev_stream;
    std::unique_ptr<runtime::AsyncEvidence<WallBrakeSample>> brake_stream;
    std::ofstream brake_log(prefix+"-brake.csv");
    brake_log<<"source,selected,application,coils,coil_source,angle,pressure\n"<<std::setprecision(17);
    auto write_brake=[&](const WallBrakeSample& sample){
        brake_log<<sample.source<<','<<sample.selected<<','<<sample.application<<','<<sample.coils<<','<<sample.coil_source<<','<<sample.angle<<','<<sample.pressure<<'\n';
    };
    auto write_ev=[&](const std::array<Time,6>& row){provenance<<row[0]<<','<<row[1]<<','<<row[2]<<','<<row[3]<<','<<row[4]<<','<<row[5]<<'\n';};
    if(streaming) {
        ev_stream=std::make_unique<runtime::AsyncEvidence<std::array<Time,6>>>(write_ev);
        brake_stream=std::make_unique<runtime::AsyncEvidence<WallBrakeSample>>(write_brake);
    }
    Time last_published_sequence=0;
    Time last_brake_source=0;
    // Match UE's protection receipt to the exact independent Host output readback.
    std::array<WallBrakeSample,128> recent_brakes{};
    auto brake_slot=[&](Time source)->WallBrakeSample& {
        return recent_brakes[((source-initial)/1000000)%recent_brakes.size()];
    };
    struct TerminalDecision {
        Time tick,frame,source,dependency;
        vecu::PowerPhase phase;
        bool blocked;
        std::optional<double> current,bus;
        int contacts;
    };
    std::vector<TerminalDecision> decisions;
    decisions.reserve(expected_frames*2+100);
    const char* timing_env=std::getenv("STRATADRIVE_M12_SUPPLY_TIMING");
    const bool trace_supply=timing_env && std::string(timing_env)=="1";
    struct ReceiptTiming { Time frame, read, settle_begin, settle_end; };
    std::vector<ReceiptTiming> receipt_times;
    if(trace_supply)receipt_times.reserve(expected_frames);
    // Keep the most recent slow owner turns even after the optional
    // full socket trace reaches its recording horizon.
    struct SlowTurn {
        Time begin, after_input, after_physics, before_wait, due, resumed;
        Time after_actual, after_proof, after_journal, after_publish;
    };
    std::array<SlowTurn, 256> slow_turns{};
    std::size_t slow_count = 0;
    const char* first_boundary=nullptr;
    Time boundary_frame=0, boundary_at=0;
    std::string error;
    try {
        Time wake = initial, last_sensor = 0;
        bool authorized_once = false, connected = true;
        Time protection_time = 0;
        auto disconnect = [&](const std::exception& failure) {
            if (!detected_at) detected_at=now();
            connected = false;
            trip = true;
            std::cerr << "terminal link loss: " << failure.what() << '\n';
        };
        // STOP may arrive as soon as GET observes the final physical settlement.
        // The next real actuator acquisition can still be due on the 1 ms grid.
        auto pending_final_actual = [&] {
            return connected && !discard_actual && frames.load() == expected_frames &&
                   link.last_actual_frame != link.last_frame;
        };
        const auto held_end_frame = [&] {
            const auto marker = __atomic_load_n(&b.stop, __ATOMIC_ACQUIRE);
            return close_after_hold && marker > 1 ? marker : 0;
        };
        const auto terminal_ready = [&] {
            const auto terminal = held_end_frame();
            return terminal && terminal == link.last_frame && terminal == link.last_actual_frame &&
                   terminal == journal.durable_frame();
        };
        while (!done || pending_final_actual()) {
            const Time begin = trace_supply ? now() : 0;
            link.stream.owner_entered();
            auto previous_outputs = link.outputs;
            const auto previous_at = link.outputs_at;
            if (connected) try { link.poll(false); } catch (const std::exception& e) { disconnect(e); }
            SharedReceipt r;
            WallApplied applied;
            const bool pending = reader.read(b.receipt, r) && r.frame != link.last_frame;
            auto t = now();
            demand(t - initial < horizon, "remote Plant trial horizon");
            // A rejected exchange leaves the calibration age untouched. Retry at
            // most once per physical period, independently of the expiry check.
            if (connected && !link.ping_pending && t - link.at > (bounded?50000000U:500000000U) && t - link.ping_at >= 10000000)
                try { link.ping(); } catch (const std::exception& e) { disconnect(e); }
            if(!bounded) __atomic_store_n(&remote.calibrated_at, link.at, __ATOMIC_RELEASE);
            auto proof = link.motion_state;
            const bool live = proof.release_mask == 255 && proof.credit_mask == 255 && proof.service == 255;
            clock_bridge::Range current_clock;
            // Keep the original short-circuit order. Retain the deciding predicate
            // once, before this owner latches the shared signal itself.
            const char* boundary=nullptr;
            if (authorized_once && !live) boundary="NX_authority";
            else if (trip) boundary="Plant_trip";
            else if (wall_fault(&b.signal)) boundary="wall_signal";
            else if (__atomic_load_n(&b.server_trip, __ATOMIC_ACQUIRE)) boundary="CARLA_server_trip";
            else if (!(bounded?link.clock->bounds(t,link.clock->snapshot(),current_clock):remote.valid(t)))
                boundary="clock_certificate";
            const bool protect=boundary!=nullptr;
            if (protect) {
                if (!protection_time) {
                    first_boundary=boundary;
                    boundary_frame=link.last_frame;
                    boundary_at=t;
                    protection_time=t;
                    demand(plant.begin_protected_power(t),"terminal Power owner binding");
                }
                if (!detected_at) detected_at=t;
                wall_trip(&b.signal);
            }
            authorized_once |= live;
            const auto released = live && !protect ? h.application : 0;
            auto outputs = link.outputs;
            auto inverse=[&](Time stamp) {
                return bounded ? link.clock->first_host(stamp,link.clock->snapshot()) : project(stamp,-remote.upper);
            };
            map_outputs(outputs,inverse);
            map_outputs(previous_outputs,inverse);
            if(bounded) {
                for(auto* cohort:{&outputs,&previous_outputs})
                    for(auto& item:*cohort)
                        if(item && (!item->source_ns || (item->steering && !item->steering->issued_time_ns) ||
                           (item->brake && !item->brake->issued_time_ns) || (item->drive && !item->drive->issued_time_ns)))
                            item.reset();
            }
            const auto grid = initial + (t - initial) / 1000000 * 1000000;
            while (plant.last_success() < grid) {
                const auto end = plant.last_success() + 1000000;
                const OutputsArray empty{};
                const auto &selected = !released                ? empty
                                       : link.outputs_at <= end ? outputs
                                       : previous_at <= end     ? previous_outputs
                                                                : empty;
                if (!plant.advance_actuators(end, wheel, selected, released, protect && end >= protection_time))
                    throw std::runtime_error(plant.error());
                if(plant.terminal_tick()==end) {
                    const auto& sample=plant.terminal_observation();
                    const auto& decision=*plant.terminal_power();
                    const auto contacts=sample?sample->contactors:std::nullopt;
                    demand(decisions.size()<decisions.capacity(),"terminal decision evidence full");
                    decisions.push_back({end,sample?sample->identity.sequence:0,sample?sample->identity.source_time_ns:0,
                        sample?sample->input_time_ns:0,decision.phase,decision.shutdown_blocked,
                        sample?sample->pack_current_a:std::nullopt,sample?sample->bus_voltage_v:std::nullopt,
                        contacts?int(contacts->positive)+2*int(contacts->negative)+4*int(contacts->precharge):-1});
                }
            }
            const bool acquired = pending && r.acquired_end <= grid;
            if (acquired) {
                const Time settle_begin=trace_supply?now():0;
                demand(applied_reader.read(ext.applied, applied) && applied.frame == r.frame &&
                           applied.application == h.application,
                       "CARLA applied physical identity");
                demand(!link.last_frame || r.frame == link.last_frame + 1, "CARLA frame gap");
                if(route_bridge)
                    demand(pose_reader.read(route_bridge->pose,physical_pose) && physical_pose.frame==r.frame &&
                           physical_pose.source_ns==r.acquired_begin,"CARLA rear axle frame/source mismatch");
                auto c = work(r);
                const auto original = link.history.original(applied.proof, link.lower, link.upper, r.oldest, link.clock);
                demand(!bounded || !applied.proof.normal || original.has_value(),"normal EV source lost clock identity");
                if (original)
                    c.oldest = *original;
                // The interval-begin solver omega is held from the preceding
                // completed CARLA frame, including during zero-effort INIT.
                if (wheel)
                    c.oldest = std::min(c.oldest, wheel->identity.source_time_ns);
                const std::array<Time,6> ev_source{r.frame, r.oldest, original.value_or(0),
                                      wheel ? wheel->identity.source_time_ns : 0, c.coil_source,
                                      std::min(c.oldest, c.coil_source ? c.coil_source : c.applied)};
                if(ev_stream)demand(ev_stream->append(ev_source),"EV provenance writer full");
                else{demand(ev_sources.size()<ev_sources.capacity(),"EV source capture capacity");ev_sources.push_back(ev_source);}
                const auto& witness=brake_slot(r.oldest);
                const bool terminal_receipt=protection_time && witness.source==r.oldest &&
                    applied.proof.observed==witness.source && applied.proof.protection_since==protection_time &&
                    witness.selected==protection_time && witness.application==applied.application &&
                    witness.coils==r.coils && witness.coil_source==r.coil_source;
                if(terminal_receipt && withhold_feedback)++withheld_receipts;
                if (!plant.settle_carla_frame(c,terminal_receipt && !withhold_feedback?witness.source:0))
                    throw std::runtime_error(plant.error());
                pose_feed.publish(h,r);
                if(trace_supply) {
                    demand(receipt_times.size()<expected_frames,"receipt timing exceeds physical horizon");
                    receipt_times.push_back({r.frame,t,settle_begin,now()});
                }
                wheel = m7_external::Wheel{(r.omega[2] + r.omega[3]) * .5,
                                           {7, static_cast<uint32_t>(r.frame), r.acquired_begin},
                                           r.acquired_begin};
                // Echo only the proof selected by the settled physical frame.
                // A newer proof received by the socket cannot acknowledge it.
                link.applied_observed = applied.proof.normal ? applied.proof.observed : 0;
                link.last_frame = r.frame;
                ++frames;
                if ((!injection.empty() || coil_loss) && !injected_at && applied.proof.normal && r.torque>10 && wheel->value>0.5) {
                    injected_at=now();
                    injected_frame=r.frame;
                    if (injection=="actuation") link.discard_outputs=true;
                    else if (injection=="actual") discard_actual=true;
                    else if (!coil_loss) demand(!shutdown(plant_socket, SHUT_RDWR),"disconnect private Plant stream");
                }
            }
            const Time after_physics = trace_supply ? now() : 0;
            if (plant.sensors() && wheel && plant.sensors()->source_ns > last_sensor) {
                auto sensors = *plant.sensors();
                sensors.drive.wheel_speed = wheel;
                if (connected && !discard_actual) try { link.actual(link.last_frame, sensors, route_bridge?&physical_pose:nullptr); } catch (const std::exception& e) { disconnect(e); }
                last_sensor = sensors.source_ns;
            }
            const Time after_actual = trace_supply ? now() : 0;
            energy(proof, plant.audit());
            auto coils = plant.applied_coils();
            proof.coils = coils.close.positive + 2 * coils.close.negative + 4 * coils.close.precharge +
                          8 * coils.discharge_bus;
            proof.coil_source = plant.applied_coil_source();
            if(coil_loss && injected_at && !protect) {
                if(!held_coils)held_coils.emplace(proof.coils,proof.coil_source);
                proof.coils=held_coils->first;
                proof.coil_source=held_coils->second;
            }
            if (protect && plant.sensors()) {
                const auto& s = *plant.sensors();
                if (s.angle && s.pressure && s.angle->source_time_ns == s.pressure->source_time_ns &&
                    s.angle->source_time_ns > protection_time &&
                    s.angle->source_time_ns > last_brake_source) {
                    WallBrakeSample sample{s.angle->source_time_ns, protection_time, h.application, proof.coils,
                                             proof.coil_source, s.angle->angle_rad, s.pressure->pressure_pa};
                    last_brake_source=sample.source;
                    if(brake_stream)demand(brake_stream->append(sample),"brake evidence writer full");
                    else{demand(brake_samples.size()<brake_samples.capacity(),"local brake capture capacity");brake_samples.push_back(sample);}
                    brake_slot(sample.source)=sample;
                    brake_writer.publish(remote.brake,sample);
                }
            }
            const Time after_proof = trace_supply ? now() : 0;
            journal.observe(acquired ? &r : nullptr, acquired ? &applied : nullptr, proof);
            __atomic_store_n(&ext.durable_frame, journal.durable_frame(), __ATOMIC_RELEASE);
            const Time after_journal = trace_supply ? now() : 0;
            const bool record_publication=streaming && last_published_sequence!=link.motion_sequence;
            const bool capture_timing=record_publication && publications.timing();
            const Time publish_begin=capture_timing?now():0;
            publisher.publish(b.proof, proof);
            if(record_publication) {
                publications.observe({link.motion_sequence,proof.observed,link.outputs_at,publish_begin,capture_timing?now():0});
                last_published_sequence=link.motion_sequence;
            }
            const Time after_publish = trace_supply ? now() : 0;
            if(connected && (terminal_ready() || (frames.load()==expected_frames && !pending_final_actual() &&
               journal.durable_frame()==link.last_frame)))break;
            // Publish an arriving proof immediately even between actuator releases.
            // The timeout still services the absolute model grid during link silence.
            const auto before_wait = now();
            wake = initial + ((before_wait - initial) / 500000 + 1) * 500000;
            const timespec timeout{0, static_cast<long>(wake - before_wait)};
            const int ready = ppoll(&incoming, connected ? 1 : 0, &timeout, nullptr);
            demand(ready >= 0 || errno == EINTR, "Plant input poll");
            if (trace_supply) {
                const Time resumed = now();
                if (before_wait - begin >= 2'000'000 || resumed > wake + 2'000'000)
                    slow_turns[slow_count++ % slow_turns.size()] = {
                        begin, t, after_physics, before_wait, wake, resumed,
                        after_actual, after_proof, after_journal, after_publish};
            }
            if (link.stream.timing_enabled())
                link.stream.owner_wait(before_wait, wake, now(), ready);
        }
        demand(connected, "Host finished physics after link loss");
        const auto until = now() + 500000000;
        while (journal.durable_frame() != link.last_frame && now() < until)
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        link.end_count = frames.load();
        demand((close_after_hold ? terminal_ready() && link.end_count <= expected_frames : link.end_count == expected_frames) &&
               journal.durable_frame()==link.last_frame,
               "incomplete physical horizon or final settlement");
        // End seals the NX input stream. A Pong read after End would leave
        // its ClockObservation in the Host log alone. Finish the outstanding
        // exchange in FIFO order within the existing terminal deadline.
        link.discard_outputs = true; // Preserve wire evidence without publishing post-hold motion.
        while (bounded && link.ping_pending && now() < until) {
            link.stream.flush();
            link.poll(false);
            if (link.ping_pending) std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
        demand(!bounded || (!link.ping_pending && now() < until), "terminal clock exchange timeout");
        demand(link.last_actual_frame == link.last_frame, "missing final physical Actual before End");
        auto end = link.begin(End);
        end.integer(link.last_frame);
        auto durable = journal.durable_frame();
        end.integer(durable);
        end.integer(link.end_count);
        link.end_sent = now();
        link.stream.send_record(end);
        while (!link.end_ack && now() < until) {
            link.stream.flush();
            link.poll(false);
            if (!link.end_ack) std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
        demand(link.end_ack, "NX terminal acknowledgement timeout");
        if(close_after_hold) terminal_end.store(link.last_frame);
        std::ofstream closing(prefix + "-end.csv");
        closing << "frame,durable,count,sent_ns,ack_ns\n" << link.last_frame << ',' << journal.durable_frame()
                << ',' << link.end_count << ',' << link.end_sent << ',' << link.end_ack << '\n';
        closing.close();
        demand(bool(closing), "terminal receipt evidence");
        // The UE reader may still be acknowledging the final published energy
        // or exporting its status. The completed handshake is independent of GET.
        const auto reader_deadline=now()+3000000000ULL;
        while(!done && now()<reader_deadline)std::this_thread::sleep_for(std::chrono::milliseconds(1));
        demand(done,"terminal observer did not close");
    } catch (const std::exception &e) {
        error = e.what();
        std::cerr << "Plant service stopped: " << error << '\n';
    }
    wall_trip(&b.signal);
    __atomic_store_n(&b.stop, 1ULL, __ATOMIC_RELEASE);
    done = true;
    input.join();
    publications.finish(prefix);
    journal.finish();
    __atomic_store_n(&ext.durable_frame, journal.durable_frame(), __ATOMIC_RELEASE);
    link.finish_clock();
    link.evidence.finish();
    link.stream.write_timing(prefix+"-socket-timing.csv");
    demand(reservation.release(),"release unused wire blocks");
    if(trace_supply) {
        std::ofstream turns(prefix + "-slow-turns.csv");
        turns << "begin_ns,after_input_ns,after_physics_ns,before_wait_ns,due_ns,resumed_ns,"
                 "after_actual_ns,after_proof_ns,after_journal_ns,after_publish_ns\n";
        for (auto i = slow_count - std::min(slow_count, slow_turns.size()); i < slow_count; ++i) {
            const auto& turn = slow_turns[i % slow_turns.size()];
            turns << turn.begin << ',' << turn.after_input << ',' << turn.after_physics << ','
                  << turn.before_wait << ',' << turn.due << ',' << turn.resumed << ','
                  << turn.after_actual << ',' << turn.after_proof << ',' << turn.after_journal << ','
                  << turn.after_publish << '\n';
        }
        turns.close();
        demand(bool(turns), "Host slow Plant turns evidence");
        std::ofstream log(prefix+"-receipt-timing.csv");
        log<<"frame,read_ns,settle_begin_ns,settle_end_ns\n";
        for(const auto& v:receipt_times)
            log<<v.frame<<','<<v.read<<','<<v.settle_begin<<','<<v.settle_end<<'\n';
        log.close();
        demand(bool(log),"receipt timing evidence write");
        if(first_boundary) {
            std::ofstream fault(prefix+"-first-boundary.csv");
            fault<<"at_ns,last_frame,predicate\n"<<boundary_at<<','<<boundary_frame<<','<<first_boundary<<'\n';
            fault.close();
            demand(bool(fault),"first protection evidence write");
        }
    }
    if(withhold_feedback) {
        std::ofstream log(prefix+"-terminal-feedback-loss.txt");
        log<<withheld_receipts<<'\n';
        log.close();
        demand(bool(log),"terminal feedback injection evidence write");
    }
    if(!decisions.empty()) {
        std::ofstream log(prefix+"-terminal-power.csv");
        log<<"tick,frame,source,dependency,phase,blocked,current_a,bus_v,contact_bits\n"<<std::setprecision(17);
        for(const auto& d:decisions) {
            log<<d.tick<<','<<d.frame<<','<<d.source<<','<<d.dependency<<','<<int(d.phase)<<','<<d.blocked<<',';
            if(d.current)log<<*d.current;
            log<<',';
            if(d.bus)log<<*d.bus;
            log<<','<<d.contacts<<'\n';
        }
        log.close();
        demand(bool(log),"terminal power evidence write");
    }
    if (detected_at) {
        std::ofstream detection(prefix+"-detection.csv");
        detection<<"detected_host_ns\n"<<detected_at<<'\n';
        detection.close();
        demand(bool(detection),"Host detection evidence");
    }
    if (!injection.empty() || coil_loss) {
        std::ofstream fault(prefix+"-injection.csv");
        fault<<"fault,frame,injected_ns,detected_ns\n"<<(coil_loss?"coil":injection)<<','<<injected_frame<<','<<injected_at<<','<<detected_at<<'\n';
        fault.close();
        demand(bool(fault),"loss injection evidence");
    }
    if(brake_stream)demand(brake_stream->finish(),"local brake stream drain");
    if(ev_stream)demand(ev_stream->finish(),"EV source stream drain");
    for(const auto& sample:brake_samples)write_brake(sample);
    brake_log.close();
    demand(bool(brake_log),"local brake capture write");
    for(const auto& row:ev_sources)write_ev(row);
    provenance.close();
    demand(bool(provenance), "EV source capture write");
    munmap(map, size);
    demand(!pose_feed.failed(),"local pose channel interrupted");
    if (!error.empty())
        throw std::runtime_error(error);
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
