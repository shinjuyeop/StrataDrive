#include "fixture_signals.hpp"
#include "planning_tap.hpp"
#include "plant_io.hpp"
#include "native_execution_watch.hpp"
#include "plant_proof_wire.hpp"
#include "role_proof.hpp"
#include <fstream>
#include <thread>
#include <sys/stat.h>

namespace stratadrive::m12 {
namespace fs = std::filesystem;
int run_carla_plant(const fs::path &folder, someip::test::FixtureSignals &signals) {
    simulation::PlantIO io((folder / "sil-io/plant.bin").string(), true);
    ProofMap roles(folder, true);
    const auto control_gap_limit = simulation::native_control_continuity_limit();
    const auto service_age_limit = control_gap_limit > simulation::control_continuity_ns ? control_gap_limit : 4000000;
    const auto* operating = std::getenv("STRATADRIVE_M13_OPERATING");
    const bool use_certified_clock_horizon = operating && std::string_view(operating) == "1";
    PlanningTap planning(folder);
    const char* loss_env=std::getenv("STRATADRIVE_M12_SENSOR_LOSS");
    const std::string loss=loss_env?loss_env:"";
    std::optional<simulation::OwnerSensors> frozen;
    Time freeze_ns=0,freeze_frame=0;
    std::array<RoleProof, 8> state{};
    std::array<Packet, 7> common_credit{};
    std::array<Packet, 7> latest_credit{};
    std::array<m7_native::SharedReader<RoleProof>, 8> readers{};
    const auto addr = address((folder / "plant.sock").string());
    int server = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    demand(server >= 0 && !bind(server, reinterpret_cast<const sockaddr *>(&addr), sizeof(addr)) &&
               !listen(server, 1),
           "CARLA Plant listen");
    // The SSH forward runs as the fixture owner outside the vCAN namespace.
    struct stat owner {};
    demand(!stat(folder.c_str(), &owner) && !chown(addr.sun_path, owner.st_uid, owner.st_gid) &&
               !chmod(addr.sun_path, 0600),
           "private forwarded socket ownership");
    signals.mark(folder / "plant-ready");
    int client = -1;
    while (!signals.exists(folder / "stop-plant") && client < 0) {
        client = accept4(server, nullptr, nullptr, SOCK_CLOEXEC);
        if (client < 0) {
            demand(errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR, "CARLA accept");
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
    }
    close(server);
    demand(client >= 0, "CARLA stopped before connection");
    Stream stream(client);
    WireLog wire((folder / "carla-wire.bin").string());
    const bool route=std::getenv("STRATADRIVE_M12_ROUTE")!=nullptr;
    m7_native::SharedWriter<m7_native::PhysicalRoutePose> pose_writer;
    const bool echo_applied = route && active_receipts();
    AppliedHistory history;
    m7_native::SharedWriter<AppliedBatch> applied_writer;
    uint64_t last_echo = 0;
    Header scope;
    clock_bridge::Filter clock_filter;
    Time nx_clock_expiry = 0;
    std::unique_ptr<clock_bridge::History> clock;
    clock_bridge::Exchange echo;
    bool fixed_actual=false;
    std::ofstream clock_evidence;
    if(const auto profile=std::getenv("STRATADRIVE_BOUNDED_CLOCK"); profile && std::string(profile)=="1") {
        clock=std::make_unique<clock_bridge::History>();
        clock_evidence.exceptions(std::ios::failbit|std::ios::badbit);
        clock_evidence.open(folder/"carla-clock.csv");
        clock_evidence<<"a1,b2,b3,a4\n";
    }
    uint64_t received = 0, sent = 0, next = 0, frames = 0, last_frame = 0, last_sensor = 0;
    const char* eager_setting=std::getenv("STRATADRIVE_M12_EAGER_OUTPUTS");
    const bool eager_outputs=eager_setting && std::strcmp(eager_setting,"1")==0;
    std::optional<std::uint32_t> last_batch;
    std::optional<simulation::OwnerSensors> latest;
    std::ofstream audit(folder / "carla-sensors.csv");
    audit << "received_ns,frame,host_source,nx_source,host_dependency,nx_dependency,lower_bits,upper_bits,torque_nm,pressure_pa,bus_v\n";
    auto record = [&](Kind kind) {
        Encoder e;
        auto h = scope;
        h.kind = kind;
        h.sequence = ++sent;
        header(e, h);
        return e;
    };
    std::vector<std::unique_ptr<simulation::NativeMonitorObserver>> observers;
    if(simulation::streaming_watch())
        for(const auto name:{"central","front","rear","plant"})observers.emplace_back(new simulation::NativeMonitorObserver(
            (folder/"sil-io"/(std::string("watch-")+name+".bin")).string()));
    const auto origin = now();
    std::atomic<bool> overrun{false};
    simulation::NativeExecutionWatch watch((folder / "sil-io/watch-plant.bin").string(), 8, origin, simulation::streaming_watch()?(std::stoull(std::getenv("STRATADRIVE_NATIVE_DURATION_MS"))+6000)*1000000:18000000000ULL,
                                           true, [&](std::uint32_t) { overrun.store(true); });
    watch.epoch(1);
    simulation::NativeExecutionWatch::configure_thread(3, 19);
    watch.owner_info.capture();
    auto wake = origin;
    bool ended = false, in_motion = false;
    const bool fault_trial = std::getenv("STRATADRIVE_CARLA_COMPONENT_FAULT") != nullptr;
    Time durable = 0, end_received = 0;
    while (!signals.exists(folder / "stop-plant") && !ended) {
        stream.owner_entered();
        const auto cpu = watch.m4_cpu();
        auto job = watch.begin(wake);
        for(const auto& peer:observers)if(peer->poll(now()))overrun=true;
        if (overrun.load() || watch.faulted()) {
            watch.finish(job, cpu);
            watch.write((folder / "plant-1.native").string());
            throw std::runtime_error("NX Plant watchdog");
        }
        for (unsigned n = 0; n < 16; ++n) {
            auto raw = stream.receive();
            if (!raw)
                break;
            Decoder d{*raw};
            Header h;
            header(d, h);
            demand(h.sequence == ++received && h.magic == protocol && h.session && h.actor && h.generation &&
                       h.application == 1,
                   "CARLA input identity");
            if (!scope.session) {
                demand(h.kind == Ping, "CARLA handshake");
                scope = h;
                signals.mark(folder / "carla-plant-connected");
            }
            demand(same_scope(scope, h), "CARLA scope changed");
            if (h.kind == Ping) {
                uint64_t a;
                d.integer(a);
                d.finish();
                auto b = now();
                auto e = record(Pong);
                e.integer(a);
                e.integer(b);
                auto c = now();
                e.integer(c);
                echo={a,b,c,0};
                stream.send_record(e);
            } else if (h.kind == ClockObservation) {
                clock_bridge::Exchange x;
                d.integer(x.a); d.integer(x.b); d.integer(x.c); d.integer(x.d); d.finish();
                demand(!fixed_actual && echo.a && x.a==echo.a && x.b==echo.b && x.c==echo.c,
                       "clock update differs from original NX echo");
                echo={};
                demand(bool(clock),"clock profile mismatch");
                clock_evidence<<x.a<<','<<x.b<<','<<x.c<<','<<x.d<<'\n';
                auto update=clock_filter.observe(x);
                demand(update==clock_bridge::Update::waiting || update==clock_bridge::Update::published,
                       "NX inconsistent clock generation");
                if (update == clock_bridge::Update::published) {
                    demand(clock->append(clock_filter.published),"NX clock publication");
                    if (use_certified_clock_horizon)
                        nx_clock_expiry = clock_filter.published.conservative_peer_deadline();
                }
            } else if (h.kind == Actual) {
                wire.add(*raw);
                uint64_t frame, lo, hi, at;
                d.integer(frame);
                d.integer(lo);
                d.integer(hi);
                d.integer(at);
                simulation::OwnerSensors s;
                transfer(d, s);
                m7_native::PhysicalRoutePose pose;
                uint64_t echo = 0;
                if(route) {
                    if (echo_applied) d.integer(echo);
                    d.integer(pose.frame);d.integer(pose.source_ns);
                    transfer(d,pose.x_m);transfer(d,pose.y_m);transfer(d,pose.yaw_rad);
                    demand(s.drive.wheel_speed && pose.frame==frame && pose.source_ns==s.drive.wheel_speed->identity.source_time_ns,
                           "route pose and physical wheel acquisition disagree");
                }
                d.finish();
                auto lower = std::bit_cast<int64_t>(lo), upper = std::bit_cast<int64_t>(hi);
                const auto t = now();
                const auto n=clock?clock->snapshot():0;
                auto map=[&](Time stamp) {
                    const auto value=clock?clock->source(stamp,n):project(stamp,lower);
                    demand(!stamp || (value && value<=t),"uncertified or future sensor source");
                    return value;
                };
                if(clock) {
                    clock_bridge::Range r;
                    demand(n && at==clock->entries[n-1].at && clock->bounds(s.source_ns,n,r) &&
                           r.low==project(s.source_ns,lower) && r.high==project(s.source_ns,upper),
                           "Host/NX clock snapshot mismatch");
                    // Even for the slowest NX clock the Host lease cannot
                    // still be valid past this conservative NX deadline.
                    const auto expires = use_certified_clock_horizon
                        ? nx_clock_expiry : clock->source(at + clock_bridge::second - 1, n);
                    demand(expires && t<expires,"NX clock freshness");
                } else {
                    fixed_actual=true;
                    demand(lower<=upper && project(at,lower)<=t && t-project(at,lower)<1000000000,
                           "CARLA fixed clock age");
                }
                demand(s.source_ns>last_sensor && frame>=last_frame,"CARLA sensor order");
                last_sensor=s.source_ns;
                const auto dep=s.drive.hv ? s.drive.hv->input_time_ns : 0;
                map_sensors(s,map);
                const auto mapped_dep=s.drive.hv ? s.drive.hv->input_time_ns : 0;
                s.nx_validated_ns = now();
                if(loss=="wheel" || loss=="hv") {
                    if(!frozen && s.drive.wheel_speed && s.drive.hv && s.torque &&
                       s.drive.wheel_speed->value>0.5 && s.torque->torque_nm>10) {
                        frozen=s;
                        freeze_ns=t;
                        freeze_frame=frame;
                    }
                    if(frozen) {
                        if(loss=="wheel")s.drive.wheel_speed=frozen->drive.wheel_speed;
                        else s.drive.hv=frozen->drive.hv;
                    }
                }
                if(frame != last_frame && route) {
                    pose.source_ns=map(pose.source_ns);
                    if (echo_applied) {
                        demand(echo <= t, "future physical selection");
                        last_echo = echo;
                        applied_writer.publish(roles.applied_channel(), history.lookup(frame, echo));
                    }
                    pose_writer.publish(roles.pose_channel(),pose);
                } else if (echo_applied) {
                    demand(echo == last_echo, "physical selection changed inside a frame");
                }
                latest = s;
                if (io.write_sensors(*latest))
                    latest.reset();
                if (fault_trial && !in_motion && s.torque && s.torque->torque_nm>10 &&
                    s.drive.wheel_speed && s.drive.wheel_speed->value>0.5) {
                    in_motion=true;
                    signals.mark(folder/"carla-in-motion");
                }
                if (fault_trial && in_motion && s.pressure && s.pressure->pressure_pa>=1000000 &&
                    s.torque && std::abs(s.torque->torque_nm)<=1)
                    signals.mark(folder/"physical-protected");
                if (frame != last_frame) {
                    if(route)
                        planning.frame(h.run,h.session,h.application,h.actor,frame,pose.source_ns);
                    ++frames;
                    audit << t << ',' << frame << ',' << last_sensor << ',' << s.source_ns << ',' << dep << ','
                          << mapped_dep << ',' << lo << ',' << hi << ',';
                    if (s.torque) audit << s.torque->torque_nm;
                    audit << ',';
                    if (s.pressure) audit << s.pressure->pressure_pa;
                    audit << ',';
                    if (s.power && s.power->bus_voltage_v) audit << *s.power->bus_voltage_v;
                    audit << '\n';
                }
                last_frame = frame;
            } else if (h.kind == End) {
                Time frame, count;
                d.integer(frame);
                d.integer(durable);
                d.integer(count);
                d.finish();
                demand(frame && frame == last_frame && durable == frame && count == frames,
                       "Host final durable frame/count mismatch");
                if(const auto* mode = std::getenv("STRATADRIVE_M13_END_AT_HOLD"); mode && std::string_view(mode)=="1")
                    demand(roles.stationary_epoch().load(std::memory_order_acquire)==scope.application,
                           "operating End requires original stationary and HV-off confirmation");
                end_received = now();
                auto ack = record(EndAck);
                ack.integer(frame);
                ack.integer(durable);
                ack.integer(count);
                stream.send_record(ack);
                ended = true;
                break;
            } else
                throw std::runtime_error("unexpected CARLA record");
        }
        if (latest && io.write_sensors(*latest))
            latest.reset();
        const auto t = now();
        const bool heartbeat=t>=next;
        bool early=false;
        if(eager_outputs && scope.session && !ended && !heartbeat && readers[7].read(roles[7],state[7])) {
            // Central publishes these identities only after its canonical receivers accept the Actuals.
            // A complete new allocation can use this existing owner turn instead of waiting for a heartbeat.
            const auto& c=state[7];
            early=c.armed && !c.closed && std::all_of(c.normal.begin(),c.normal.end(),[](bool normal){return normal;})
                && c.causal[0]==c.causal[1] && c.causal[1]==c.causal[2] && last_batch!=c.causal[0];
        }
        if (scope.session && !ended && (heartbeat || early)) {
            m7_native::SharedProof p;
            for (unsigned i = 0; i < (early ? 7U : 8U); ++i)
                readers[i].read(roles[i], state[i]);
            p.observed = now();
            for (unsigned i = 0; i < 8; ++i)
                if (state[i].serviced) {
                    const auto &s = state[i];
                    if (s.serviced <= p.observed && p.observed - s.serviced < service_age_limit && !s.closed)
                        p.service |= 1U << i;
                    if (s.epoch == scope.application && s.allowed)
                        p.credit_mask |= 1U << i;
                    if (i < 7)
                        latest_credit[i] = s.lease;
                }
            // A newly issued lease reaches seven endpoints at different times.
            // Keep the last mutually accepted generation until all switch. The
            // admission still checks the original expiry and each live gate.
            bool same_lease = true;
            std::optional<remote::RunLease> cohort;
            for (const auto &packet : latest_credit) {
                auto m = remote::decode_owner_message(packet.bytes, packet.size);
                auto lease = m ? std::get_if<remote::RunLease>(&m->payload) : nullptr;
                if (!lease || (cohort && (lease->sequence != cohort->sequence ||
                                          lease->source_time_ns != cohort->source_time_ns ||
                                          lease->expires_at_ns != cohort->expires_at_ns ||
                                          !session::same_plan(cohort->plan, lease->plan)))) {
                    same_lease = false;
                    break;
                }
                cohort = *lease;
            }
            if (same_lease)
                common_credit = latest_credit;
            std::copy(common_credit.begin(), common_credit.end(), p.credit);
            const auto &c = state[7];
            p.enable = c.enable;
            p.normal = c.armed;
            for (unsigned i = 0; i < 8; ++i) {
                p.release[i] = c.releases[i];
                if (p.release[i].size)
                    p.release_mask |= 1U << i;
            }
            for (unsigned i = 0; i < 3; ++i) {
                p.actual[i] = c.actual[i];
                p.normal = p.normal && c.normal[i] && p.actual[i].size;
                const auto &leaf=state[i+2];
                // During arming this is only a scheduling hint. A NormalPath
                // Actual always selects its own P05 causal sequence.
                const auto seq=c.armed && !c.normal[i]?leaf.latest_command:c.causal[i];
                const auto &cmd=leaf.commands[seq%leaf.commands.size()];
                if(cmd.sequence==seq)
                    p.commands[i] = cmd.raw;
            }
            if(!p.normal && state[2].stationary_selection.size && state[3].stationary_selection.size &&
               state[4].stationary_selection.size) {
                for(unsigned i=0;i<3;++i)p.commands[i]=state[i+2].stationary_selection;
            }
            p.permission = state[4].permission;
            OutputsArray out;
            for (unsigned i = 0; i < 5; ++i)
                if (auto v = io.read_output(i); v && v->source_ns)
                    out[i] = *v;
            const bool complete=p.normal && p.service==255 && p.credit_mask==255 && p.release_mask==255 &&
                p.permission.size && std::all_of(std::begin(p.commands),std::end(p.commands),
                                                  [](const auto& cmd){return cmd.size!=0;}) &&
                c.causal[0]==c.causal[1] && c.causal[1]==c.causal[2];
            // Only advance a complete normal cohort. The periodic path must still publish
            // partial transitions, protection and lease loss at their original cadence.
            if(heartbeat || complete) {
                auto e = record(Outputs);
                motion(e, p);
                transfer(e, out);
                wire.add(e.bytes);
                stream.send_record(e);
                if (echo_applied && p.normal) history.sent(p.observed, c.causal);
                if(eager_outputs && complete)last_batch=c.causal[0];
            }
            if(heartbeat)next = t + 500000;
        }
        if (ended) {
            const auto until = now() + 4000000;
            while (!stream.flushed() && now() < until) stream.flush();
        }
        watch.finish(job, cpu);
        if (ended) break;
        wake = watch.next_wake(now());
        const Time wait_begin = stream.timing_enabled() ? now() : 0;
        simulation::runtime_support::sleep_until(wake);
        if (stream.timing_enabled())
            stream.owner_wait(wait_begin, wake, now());
    }
    // EndAck is the last Plant job, including any pending writes. Quiesce
    // before another release and keep a genuine terminal overrun visible.
    watch.stop();
    const bool terminal_ack_flushed = ended && stream.flushed();
    const bool terminal_watchdog_fault = ended && watch.faulted();
    if (terminal_ack_flushed && !terminal_watchdog_fault) {
        roles.ended_epoch().store(scope.application, std::memory_order_release);
        signals.mark(folder / "carla-plant-ended", end_received);
    }
    watch.write((folder / "plant-1.native").string());
    stream.write_timing((folder / "carla-socket-timing.csv").string());
    if (ended) {
        demand(terminal_ack_flushed, "terminal acknowledgement send deadline");
        demand(!terminal_watchdog_fault, "NX Plant watchdog at EndAck");
    }
    if(frozen) {
        std::ofstream output(folder/"sensor-loss.csv");
        output<<"fault,frame,injected_nx_ns,original_source_ns,original_dependency_ns\n"
              <<loss<<','<<freeze_frame<<','<<freeze_ns<<',';
        if(loss=="wheel")output<<frozen->drive.wheel_speed->identity.source_time_ns<<','<<frozen->drive.wheel_speed->input_time_ns;
        else output<<frozen->drive.hv->identity.source_time_ns<<','<<frozen->drive.hv->input_time_ns;
        output<<'\n';
        demand(bool(output),"sensor loss evidence");
    }
    wire.finish();
    audit.close();
    demand(bool(audit), "CARLA acquisition evidence");
    std::ofstream(folder / "plant.json") << "{\"model\":\"HostCARLA\",\"sensor_frames\":" << frames
                                         << ",\"end_received_ns\":" << end_received << ",\"last_frame\":" << last_frame
                                         << ",\"durable_frame\":" << durable << ",\"pass\":" << (frames && ended ? "true" : "false") << "}\n";
    return frames && ended ? 0 : 1;
}
} // namespace stratadrive::m12
