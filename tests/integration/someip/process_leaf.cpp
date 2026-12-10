#include "process_leaf.hpp"
#include "fixture_placement.hpp"
#include "../carla/m7_1g/wall_drive_fault_trace.hpp"
#include "role_proof.hpp"
#include "../runtime/leaf_can_bus.hpp"
#include "m4_owner_network.hpp"
#include "native_execution_watch.hpp"
#include "owner_trace_file.hpp"
#include "plant_io.hpp"
#include "remote_leaf_endpoint.hpp"
#include "someip/owner_message_binding.hpp"
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstring>
#include <fstream>
#include <future>
#include <grp.h>
#include <linux/can.h>
#include <linux/capability.h>
#include <spawn.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <utility>

extern char **environ;
namespace stratadrive::someip::test {
namespace {
using Role = session::Role;
using namespace simulation;
namespace fs = std::filesystem;
constexpr int kChannel = 3, kShared = 4;
constexpr remote::ClockAgreement agreement{kDomain, kDomain, 0, 0, true};
constexpr const char *names[] = {"steering", "brake", "drive", "bms", "power"};
Role role(unsigned i) { return static_cast<Role>(i + 2); }
Role zone(unsigned i) { return i < 2 ? Role::FrontZone : Role::RearZone; }
bool fifo() { return std::getenv("STRATADRIVE_NATIVE_FIFO") != nullptr; }
void require(bool ok, const char *message) {
    if (!ok)
        throw std::runtime_error(message);
}

struct PhysicalInput {uint64_t release,source,battery,hv,oldest,wheel,coil;int fault;};

// One owner and one file writer. A slow disk fails the trial at the original
// release, while normal formatting and file IO never run on the FIFO owner.
class PhysicalInputLog {
    std::array<PhysicalInput,256> rows_{};
    std::atomic<uint64_t> produced_{0}, consumed_{0};
    std::atomic<bool> stopping_{false}, failed_{false};
    std::thread writer_;
public:
    explicit PhysicalInputLog(const std::string& path) : writer_([this,path] {
        try {
            NativeExecutionWatch::configure_thread(0,0);
            std::ofstream file(path);
            file.exceptions(std::ios::failbit | std::ios::badbit);
            file<<"release_ns,source,battery,hv,dependency,wheel,coil,fault\n";
            uint64_t read=0;
            for (;;) {
                const bool closing=stopping_.load();
                const auto available=produced_.load(std::memory_order_acquire);
                while(read<available) {
                    const auto& r=rows_[read % rows_.size()];
                    file<<r.release<<','<<r.source<<','<<r.battery<<','<<r.hv<<','<<r.oldest<<','<<r.wheel<<','<<r.coil<<','<<r.fault<<'\n';
                    consumed_.store(++read,std::memory_order_release);
                }
                if(closing)break;
                std::this_thread::sleep_for(std::chrono::milliseconds(3));
            }
            file.close();
        } catch(...) {failed_=true;}
    }) {}
    void append(PhysicalInput row) {
        auto write=produced_.load(std::memory_order_relaxed);
        require(!failed_ && write-consumed_.load(std::memory_order_acquire)<rows_.size(),"CARLA Leaf evidence writer failed or full");
        rows_[write % rows_.size()]=row;
        produced_.store(write+1,std::memory_order_release);
    }
    void drain() {
        stopping_=true;
        writer_.join();
        require(!failed_ && consumed_==produced_.load(),"CARLA Leaf evidence drain");
    }
    ~PhysicalInputLog() {stopping_=true;if(writer_.joinable())writer_.join();}
};

struct Common {
    BmsGateChannel bms;
    std::array<transport::Protection, 5> protection;
    std::array<std::atomic<std::uint64_t>, 5> commands{};
    std::array<std::atomic<bool>, 5> ready{};
    std::array<std::atomic<std::uint64_t>, 5> fault{};
};
static_assert(std::atomic<std::uint64_t>::is_always_lock_free &&
              std::atomic<std::uint32_t>::is_always_lock_free);
struct Mapping {
    int fd;
    Common *data;
    explicit Mapping(bool create)
        : fd(create ? memfd_create("m12-zone", MFD_CLOEXEC) : kShared), data(nullptr) {
        if (fd < 0)
            throw std::runtime_error("Leaf mapping");
        if (create && ftruncate(fd, sizeof(Common))) {
            close(fd);
            throw std::runtime_error("Leaf mapping size");
        }
        auto address = mmap(nullptr, sizeof(Common), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (address == MAP_FAILED) {
            close(fd);
            throw std::runtime_error("Leaf mmap");
        }
        data = static_cast<Common *>(address);
        if (create)
            new (data) Common{};
    }
    ~Mapping() {
        munmap(data, sizeof(Common));
        close(fd);
    }
};
transport::Feedback *frame(remote::OwnerMessage &m) {
    if (auto r = std::get_if<transport::LeafRequest>(&m.payload))
        return r->operation == transport::LeafOperation::Frame ? &r->frame : nullptr;
    if (auto r = std::get_if<transport::LeafReport>(&m.payload))
        return std::get_if<transport::Feedback>(r);
    return nullptr;
}
// The authenticated local descriptor carries the original typed context. The
// frame consumed by the actor is reconstructed from the independent CAN RX.
class Channel {
    int fd_;
    socketcan::Endpoint can_;
    std::optional<remote::OwnerMessage> pending_;
    std::uint64_t descriptor_at_ = 0;

  public:
    std::uint64_t rx = 0, tx = 0;
    Channel(int fd, unsigned i)
        : fd_(fd), can_("sdleaf" + std::to_string(i), std::nullopt, {std::nullopt, true}) {}
    ~Channel() {
        if (fd_ >= 0)
            close(fd_);
    }
    void send(remote::OwnerMessage m, bool corrupt = false) {
        if (auto f = frame(m)) {
            auto raw = transport_test::LeafCanBus::wire(*f);
            if (corrupt) {
                raw.payload[can::kSteeringE2eOffsetBits / 8] ^= 1;
                *f = transport_test::LeafCanBus::message(f->index(), raw);
            }
            if (auto r = std::get_if<transport::LeafRequest>(&m.payload))
                require(can_.send_before(raw, r->deadline_ns), "CAN TX expiry");
            else
                can_.send(raw);
            ++tx;
        }
        auto packet = remote::encode_owner_message(m);
        require(packet.has_value(), "Leaf descriptor encoding");
        require(::send(fd_, packet->bytes.data(), packet->size, MSG_DONTWAIT | MSG_NOSIGNAL) ==
                    static_cast<ssize_t>(packet->size),
                "Leaf descriptor TX");
    }
    std::optional<remote::OwnerMessage> receive() {
        if (!pending_) {
            remote::OwnerPacket p;
            const auto n = recv(fd_, p.bytes.data(), p.bytes.size(), MSG_DONTWAIT | MSG_TRUNC);
            if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
                return {};
            require(n > 0 && static_cast<std::size_t>(n) <= p.bytes.size(),
                    "Leaf channel closed or truncated");
            descriptor_at_ = runtime_support::now_ns();
            pending_ = remote::decode_owner_message(p.bytes.data(), n);
            require(pending_.has_value(), "Leaf descriptor invalid");
        }
        if (auto f = frame(*pending_)) {
            const auto raw = can_.receive();
            if (!raw) {
                const auto now = runtime_support::now_ns();
                auto request = std::get_if<transport::LeafRequest>(&pending_->payload);
                require(now - descriptor_at_ < transport::kResultBudgetNs &&
                            (!request || now < request->deadline_ns),
                        "CAN descriptor expired awaiting frame");
                return {};
            }
            const auto expected = transport_test::LeafCanBus::wire(*f);
            require(!raw->dropped_frames && expected.can_id == raw->frame.can_id &&
                        expected.is_fd == raw->frame.is_fd &&
                        (expected.fd_flags & ~CANFD_FDF) == (raw->frame.fd_flags & ~CANFD_FDF) &&
                        expected.payload_length == raw->frame.payload_length,
                    "Leaf CAN envelope mismatch");
            // Binding compares all bytes so late/missing frames cannot be
            // associated with another descriptor's command authority.
            require(std::equal(expected.payload.begin(), expected.payload.begin() + expected.payload_length,
                               raw->frame.payload.begin()),
                    "Leaf CAN bytes differ from descriptor");
            *f = transport_test::LeafCanBus::message(f->index(), raw->frame);
            ++rx;
        }
        return std::exchange(pending_, std::nullopt);
    }
};
struct Child {
    pid_t pid = -1;
    std::unique_ptr<Channel> channel;
    std::unique_ptr<NativeMonitorObserver> observer;
    std::chrono::steady_clock::time_point drain_deadline{};
    ~Child() {
        channel.reset();
        if (pid > 0) {
            const auto deadline = drain_deadline == std::chrono::steady_clock::time_point{}
                ? std::chrono::steady_clock::now() + std::chrono::seconds(1) : drain_deadline;
            for (;;) {
                auto r = waitpid(pid, nullptr, WNOHANG);
                if (r == pid || (r < 0 && errno == ECHILD))
                    return;
                if (std::chrono::steady_clock::now() >= deadline)
                    break;
                std::this_thread::sleep_for(std::chrono::milliseconds(10));
            }
            kill(pid, SIGKILL);
            while (waitpid(pid, nullptr, 0) < 0 && errno == EINTR) {
            }
        }
    }
};
} // namespace
struct ProcessLeaves::Impl {
    transport::TransportTrace &trace;
    Mapping common{true};
    unsigned first, last;
    const fs::path plant_end;
    bool injected = false;
    std::array<Child, 5> children;
    std::future<void> replacement;
    unsigned unavailable_mask = 0;
    unsigned replacing = 5;
    ~Impl() {
        if (replacement.valid())
            replacement.wait();
        // EndAck certifies the final settled physical frame. The remaining
        // work is closing the Leaf channels and exporting their original logs.
        // A single deadline bounds draining the entire group of children.
        std::error_code error;
        const bool sealed = fs::exists(plant_end, error);
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(10);
        for (auto &child : children)
            child.channel.reset();
        if (sealed)
            for (auto &child : children)
                child.drain_deadline = deadline;
    }
    void spawn(const fs::path &folder, const std::string &tag, unsigned i) {
        int ends[2];
        require(socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, ends) == 0,
                "Leaf socketpair");
        auto &child = children[i];
        try {
            child.channel = std::make_unique<Channel>(ends[0], i);
        } catch (...) {
            close(ends[0]);
            close(ends[1]);
            throw;
        }
        const auto id = std::to_string(i);
        const char *args[] = {"m12-leaf",  "process-leaf", folder.c_str(),
                              tag.c_str(), id.c_str(),     nullptr};
        const int inherited = fcntl(common.fd, F_DUPFD_CLOEXEC, 5);
        if (inherited < 0) {
            close(ends[1]);
            throw std::runtime_error("Leaf shared descriptor");
        }
        posix_spawn_file_actions_t actions;
        int rc = posix_spawn_file_actions_init(&actions);
        const bool initialized = !rc;
        pid_t launched = -1;
        if (!rc)
            rc = posix_spawn_file_actions_adddup2(&actions, ends[1], kChannel);
        if (!rc)
            rc = posix_spawn_file_actions_adddup2(&actions, inherited, kShared);
        if (!rc)
            rc = posix_spawn_file_actions_addclosefrom_np(&actions, 5);
        if (!rc)
            rc = posix_spawn(&launched, "/proc/self/exe", &actions, nullptr, const_cast<char **>(args),
                             environ);
        if (initialized)
            posix_spawn_file_actions_destroy(&actions);
        close(inherited);
        close(ends[1]);
        if (rc)
            throw std::system_error(rc, std::generic_category(), "Leaf spawn");
        child.pid = launched;
    }
    Impl(const fs::path &folder, const std::string &tag, unsigned z, transport::TransportTrace &sink)
        : trace(sink), first(z ? 2 : 0), last(z ? 5 : 2), plant_end(folder / "carla-plant-ended") {
        for (unsigned i = first; i < last; ++i)
            spawn(folder,tag,i);
        const auto until = runtime_support::now_ns() + 1000000000;
        for (unsigned i = first; i < last; ++i)
            while (!common.data->ready[i].load()) {
                require(runtime_support::now_ns() < until, "Leaf startup timeout");
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        if (std::getenv("STRATADRIVE_NATIVE_WATCH"))
            for (unsigned i = first; i < last; ++i)
                children[i].observer = std::make_unique<NativeMonitorObserver>(
                    (folder / "sil-io" / (tag + "-" + names[i] + ".watch")).string());
    }
};
ProcessLeaves::ProcessLeaves(const fs::path &f, const std::string &t, unsigned z,
                             transport::TransportTrace &trace)
    : impl_(std::make_unique<Impl>(f, t, z, trace)) {}
ProcessLeaves::~ProcessLeaves() = default;
void ProcessLeaves::replace_dead(const fs::path &folder, const std::string &tag, const std::string &name) {
    const unsigned i = std::find(names + impl_->first, names + impl_->last, name) - names;
    require(i < impl_->last && impl_->unavailable_mask == (1U << i) && !impl_->replacement.valid(),
            "unowned or pending Leaf replacement");
    impl_->replacing = i;
    impl_->replacement = std::async(std::launch::async, [this, folder, tag, i] {
        sched_param ordinary{};
        require(!sched_setscheduler(0, SCHED_OTHER, &ordinary), "Leaf replacement worker scheduling");
        auto &child = impl_->children[i];
        int status;
        const auto old = child.pid;
        require(old > 0 && waitpid(old, &status, WNOHANG) == old && WIFSIGNALED(status),
                "previous Leaf writer has not exited");
        child.pid = -1;
        child.channel.reset();
        child.observer.reset();
        impl_->common.data->ready[i] = false;
        impl_->spawn(folder, tag, i);
        auto until = runtime_support::now_ns() + 1000000000;
        while (!impl_->common.data->ready[i].load()) {
            require(runtime_support::now_ns() < until, "replacement Leaf readiness timeout");
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        if (std::getenv("STRATADRIVE_NATIVE_WATCH"))
            child.observer = std::make_unique<NativeMonitorObserver>(
                (folder / "sil-io" / (tag + "-" + names[i] + ".watch")).string());
    });
}
bool ProcessLeaves::replacement_ready() {
    auto &work = impl_->replacement;
    if (!work.valid() || work.wait_for(std::chrono::seconds(0)) != std::future_status::ready)
        return false;
    work.get();
    return true;
}
void ProcessLeaves::resume_replacement() {
    require(impl_->replacing < 5 && impl_->unavailable_mask == (1U << impl_->replacing),
            "additional Leaf lost during replacement");
    impl_->unavailable_mask = 0;
    impl_->replacing = 5;
}
void ProcessLeaves::receive(const remote::OwnerMessage &m) {
    auto i = static_cast<unsigned>(m.to) - 2;
    require(i >= impl_->first && i < impl_->last, "wrong Leaf destination");
    if (impl_->unavailable_mask & (1U << i)) {
        transport::TransportTraceRow row;
        row.stage = "retired-leaf-ingress";
        row.time_ns = runtime_support::now_ns();
        row.peer = i + 2;
        if (const auto *control = std::get_if<session::Control>(&m.payload)) {
            row.epoch = control->plan.epoch;
            row.operation = static_cast<int>(control->phase);
        }
        impl_->trace.record(row);
        return;
    }
    try {
        impl_->children[i].channel->send(m);
    } catch (...) {
        impl_->unavailable_mask |= 1U << i;
        throw;
    }
}
void ProcessLeaves::quiesce() {
    if (impl_->replacement.valid())
        impl_->replacement.wait();
    for (auto &child : impl_->children)
        child.channel.reset();
}
void ProcessLeaves::protect(std::uint32_t epoch) {
    for (unsigned i = impl_->first; i < impl_->last; ++i)
        impl_->common.data->protection[i].request(epoch);
}
std::uint64_t ProcessLeaves::commands(unsigned i) const { return impl_->common.data->commands.at(i).load(); }
std::uint64_t ProcessLeaves::fault(unsigned i) const { return impl_->common.data->fault.at(i).load(); }
void ProcessLeaves::observe_protection(std::array<transport::LeafLink, 5> &links) {
    for (unsigned i = impl_->first; i < impl_->last; ++i) {
        auto &protection = impl_->common.data->protection[i];
        protection.request(links[i].protection.requested.load());
        links[i].protection.selected.store(protection.selected.load());
    }
}
void ProcessLeaves::service(std::array<transport::LeafLink, 5> &links, const Emit &emit, bool corrupt) {
    for (unsigned i = impl_->first; i < impl_->last; ++i) {
        auto &link = links[i];
        if (impl_->unavailable_mask & (1U << i)) {
            for(unsigned j=0;j<transport::kBudget;++j) {
                auto retired=link.work.pop();
                if(!retired)break;
                transport::trace(&impl_->trace,"retired-leaf-request",runtime_support::now_ns(),i+2,*retired);
            }
            continue;
        }
        try {
            auto &ch = *impl_->children[i].channel;
            auto &protection = impl_->common.data->protection[i];
            if (auto &observer = impl_->children[i].observer)
                protection.request(observer->poll(runtime_support::now_ns()));
            for (unsigned j = 0; j < transport::kBudget; ++j) {
                auto r = link.work.pop();
                if (!r)
                    break;
                const bool inject = corrupt && !impl_->injected && i == 0 && r->command.has_value();
                if (inject)
                    transport::trace(&impl_->trace, "socketcan-crc-injected", runtime_support::now_ns(), i + 2,
                                     *r);
                const auto sent = runtime_support::now_ns();
                ch.send({zone(i), role(i), kDomain, *r}, inject);
                if (r->operation == transport::LeafOperation::Frame)
                    transport::trace(&impl_->trace, "socketcan-command-sent", sent, i + 2, *r);
                impl_->injected |= inject;
            }
            for (unsigned j = 0; j < transport::kBudget; ++j) {
                auto m = ch.receive();
                if (!m)
                    break;
                require(m->from == role(i) && m->clock_domain == kDomain, "wrong Leaf source");
                if (auto report = std::get_if<transport::LeafReport>(&m->payload))
                    require(m->to == zone(i) && link.reports.push(*report), "Leaf report queue");
                else
                    emit(*m);
            }
        } catch(...) {impl_->unavailable_mask |= 1U<<i; throw;}
    }
}
int run_process_leaf(const fs::path &folder, const std::string &tag, unsigned i) {
    require(i < 5, "Leaf index");
    // The trace, watchdog spools and event writers inherit the creating
    // thread's CPU mask. Keep their file work on the fixture's existing IO CPU.
    const bool separate_io = streaming_watch() && std::getenv("STRATADRIVE_AUX_IO_CPU");
    if (separate_io) NativeExecutionWatch::configure_thread(auxiliary_io_cpu(), 0);
    const auto prefix = (folder / (tag + "-" + names[i])).string();
    Mapping shared(false);
    auto &state = *shared.data;
    Channel channel(kChannel, i);
    m4_detail::Clock clock(true);
    transport::RunGate gate;
    transport::LeafLink link;
    runtime::LatestSnapshot<OwnerSensors> sensors;
    runtime::LatestSnapshot<OwnerActuation> output;
    LeafOwnerConfig config;
    PlantIO io((folder / "sil-io" / "plant.bin").string());
    config.power_rejoin_open_command = i == static_cast<unsigned>(transport::Leaf::Power);
    m12::RoleWriter proof(folder,i+2);
    if(proof && i<3)config.motion_release=std::getenv("STRATADRIVE_CARLA_ACTUATOR_2MS")?
        MotionRelease::Wall2ms:MotionRelease::Wall5ms;
    if(proof && i==4)config.power_between_remote_releases=true;
    if(proof && i<3)config.service_new_motion_command=true;
    if(proof && i==2) {
        config.drive_sensor_ingress=DriveSensorIngress::BeforeIo;
        config.read_drive_sensors=[&io] { return io.read_sensors(); };
        const auto* profile=std::getenv("STRATADRIVE_M12_HV_PROFILE");
        if(profile && std::string(profile)!="reference") {
            require(std::string(profile)=="m12-wall10-hv50-v1" && std::getenv("STRATADRIVE_CARLA_PLANT") &&
                    std::getenv("STRATADRIVE_TARGET_MPS") && std::string(std::getenv("STRATADRIVE_TARGET_MPS"))=="0.5",
                    "Drive HV comparison scope");
            config.hv_dependency_age_ns=50000000;
        }
        std::ofstream(folder/"drive-hv-dependency-ns")<<config.hv_dependency_age_ns.value_or(30000000)<<'\n';
    }
    std::array<std::optional<remote::OwnerMessage>,32> recent_requests;
    AsyncLeafOwner actor(static_cast<transport::Leaf>(i), clock, gate, link, sensors, output, state.bms,
                         config);
    Trace trace(prefix + ".transport.csv", 65536);
    actor.transport_trace(&trace);
    RemoteLeafEndpoint endpoint(role(i), actor, gate, link, agreement);
    struct stat owner {};
    require(stat(folder.c_str(), &owner) == 0, "fixture directory ownership");
    if (getuid() == 0 && owner.st_uid != 0) {
        require(prctl(PR_SET_KEEPCAPS, 1, 0, 0, 0) == 0 && setgroups(0, nullptr) == 0 &&
                    setresgid(owner.st_gid, owner.st_gid, owner.st_gid) == 0 &&
                    setresuid(owner.st_uid, owner.st_uid, owner.st_uid) == 0,
                "Leaf fixture identity");
    }
    // The network fixture already created the private interface and descriptors.
    // Owner and watchdog threads need only the requested real-time scheduling capability.
    __user_cap_header_struct header{_LINUX_CAPABILITY_VERSION_3, 0};
    __user_cap_data_struct capabilities[2]{};
    capabilities[0].effective = capabilities[0].permitted = fifo() ? (1U << CAP_SYS_NICE) : 0;
    require(prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == 0 && syscall(SYS_capset, &header, capabilities) == 0,
            "Leaf capability restriction");

    constexpr std::array<int, 5> cpus{4, 5, 4, 5, 6};
    // A replacement shares the physical CPU with a surviving Leaf. Allocate
    // its watchdog and evidence storage at ordinary priority before entering
    // the owner's FIFO schedule and announcing readiness.
    if (!separate_io) NativeExecutionWatch::configure_thread(cpus[i], 0);
    auto origin = clock.now_ns();
    auto wake = origin;
    std::uint64_t published = 0, closed = 0;
    std::unique_ptr<NativeExecutionWatch> watch;
    if (std::getenv("STRATADRIVE_NATIVE_WATCH")) {
        const auto path = (folder / "sil-io" / (tag + "-" + names[i] + ".watch")).string();
        NativeWatchChannel initialize(path, true);
        watch = std::make_unique<NativeExecutionWatch>(path, i + 2, origin, streaming_watch()?(std::stoull(std::getenv("STRATADRIVE_NATIVE_DURATION_MS"))+6000)*1000000:16000000000ULL, fifo(),
                                                       [&](std::uint32_t e) {
                                                           gate.close();
                                                           link.protection.request(e);
                                                       });
    }
    std::unique_ptr<PhysicalInputLog> physical;
    if(proof)physical=std::make_unique<PhysicalInputLog>(prefix+".carla-input.csv");
    std::ofstream live_events;
    std::unique_ptr<runtime::AsyncEvidence<M4Event>> event_sink;
    auto format_event=[](std::ostream& out,const M4Event& e){
        out<<e.time_ns<<','<<e.kind<<','<<e.owner<<','<<e.epoch<<','<<e.source_ns<<','<<e.deadline_ns<<','<<e.reference_ns<<','<<e.code<<'\n';
    };
    if(streaming_watch()){
        live_events.open(prefix+".leaf-events.csv");live_events<<"ns,event,owner,epoch,source,deadline,value,detail\n";
        event_sink=std::make_unique<runtime::AsyncEvidence<M4Event>>([&](const auto& e){format_event(live_events,e);});
    }
    uint64_t last_body=0;
    bool already_safe = false, watched = false;
    std::string error;
    NativeExecutionWatch::configure_thread(cpus[i], fifo() ? 17 : 0);
    simulation::runtime_support::ThreadInfo placement;
    placement.capture();
    {
        std::ofstream f(prefix + ".pid.json");
        f << "{\"pid\":" << getpid() << ",\"parent\":" << getppid()
          << ",\"fixture_uid_matches\":" << (geteuid() == owner.st_uid ? "true" : "false")
          << ",\"no_new_privs\":" << prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) << ",\"runtime\":";
        placement.write_json(f);
        f << "}";
        require(static_cast<bool>(f), "Leaf process evidence");
    }
    if (watch) watch->owner_info=placement;
    state.ready[i] = true;
    while (!closed || (!already_safe && clock.now_ns() - closed < 500000000)) {
        const auto cpu = watch ? watch->m4_cpu() : 0;
        const auto job = watch ? watch->begin(wake) : std::nullopt;
        watched |= job.has_value();
        if (watch) {
            watch->epoch(actor.epoch());
            if (watch->faulted())
                link.protection.request(actor.epoch());
        }
        if (auto s = io.read_sensors()) sensors.publish(*s);
        link.protection.request(state.protection[i].requested.load());
        try {
            if (!closed)
                for (unsigned j = 0; j < transport::kBudget; ++j) {
                    auto m = channel.receive();
                    if (!m)
                        break;
                    if (auto r = std::get_if<transport::LeafRequest>(&m->payload);
                        r && r->operation == transport::LeafOperation::Frame)
                        transport::trace(&trace, "socketcan-command-received", clock.now_ns(), i + 2, *r);
                    if(proof)if(auto q=std::get_if<transport::LeafRequest>(&m->payload))
                        recent_requests[q->token%recent_requests.size()]=*m;
                    if (auto reply = endpoint.receive(*m))
                        channel.send(*reply);
                }
            auto ack = endpoint.poll();
            if (ack && !closed)
                channel.send(*ack);
            for (unsigned j = 0; j < transport::kBudget; ++j) {
                auto report = endpoint.take_report();
                if (!report)
                    break;
                if(proof) {
                    const auto& payload=std::get<transport::LeafReport>(report->payload);
                    if(auto result=std::get_if<transport::LeafResult>(&payload);result && result->accepted) {
                        const auto& original=recent_requests[result->token%recent_requests.size()];
                        require(bool(original),"Plant accepted request missing");
                        const auto& q=std::get<transport::LeafRequest>(original->payload);
                        require(q.token==result->token && q.epoch==result->epoch,"Plant accepted request scope");
                        if(i<3 && q.operation==transport::LeafOperation::Stop) {
                            require(q.lease && result->operation==q.operation &&
                                    m7_native::pack_remote_stop(m12::packet(*original),m12::packet(*report),
                                                               proof.state.stationary_selection),
                                    "Plant original stationary selection");
                        }
                        if(q.command) {
                            const auto m=m12::metadata(q.frame);
                            require(bool(m),"Plant accepted command metadata");
                            auto& commands = proof.state.commands;
                            commands[m->sequence % commands.size()] = {m->sequence, m12::packet(*original)};
                            proof.state.latest_command = m->sequence;
                        }
                        if(i==2)if(auto f=std::get_if<can::BmsFrame>(&q.frame)) {
                            auto m=can::decode_bms_frame(*f);
                            if(m && m->kind==can::BmsFrameKind::DrivePermission)proof.state.permission=m12::packet(*original);
                        }
                    }
                }
                if (!closed)
                    channel.send(*report);
            }
        } catch (const std::exception &e) {
            if (!closed) {
                already_safe = actor.epoch() && link.protection.acknowledged(actor.epoch());
                closed = clock.now_ns();
                error = e.what();
                endpoint.continuity_lost();
                link.protection.request(actor.epoch());
            }
        }
        if (auto o = output.read(); o && o->source_ns != published && io.write_output(i, *o))
            published = o->source_ns;
        state.protection[i].selected.store(link.protection.selected.load());
        if(proof) {
            if(last_body!=actor.last_body_ns()) {
                last_body=actor.last_body_ns();
                auto s=sensors.read().value_or(OwnerSensors{});
                auto o=output.read().value_or(OwnerActuation{});
                physical->append({last_body,s.source_ns,s.battery.batch.source_time_ns,
                    s.drive.hv?s.drive.hv->identity.source_time_ns:0,s.drive.hv?s.drive.hv->input_time_ns:0,
                    s.drive.wheel_speed?s.drive.wheel_speed->identity.source_time_ns:0,o.coils?o.source_ns:0,actor.fault_code()});
            }
            proof.lease(endpoint.diagnostic_evidence().accepted);
            if(watched)proof.publish(clock.now_ns(),actor.epoch(),gate.allows(actor.epoch()) && actor.epoch(),closed || actor.faulted());
        }
        if(event_sink){
            require(!actor.input_event_capacity_exhausted(),"Leaf event batch capacity");
            for(const auto& e:actor.input_events())require(event_sink->append(e),"Leaf event stream full");
            actor.clear_captured_input_events();
        }
        state.commands[i] = actor.received_commands();
        state.fault[i] = (std::uint64_t(actor.epoch()) << 32) | actor.fault_code();
        if (watch)
            watch->finish(job, cpu);
        wake = watch ? watch->next_wake(clock.now_ns()) : M4ReleaseGrid{origin, 200000}.after(clock.now_ns());
        runtime_support::sleep_until(wake);
    }
    if (watch)
        watch->stop();
    // A retired Leaf must not monopolize its FIFO CPU while formatting evidence
    // for several thousand slots. Neighbouring owners can still have live jobs.
    NativeExecutionWatch::configure_thread(cpus[i], 0);
    if(proof) {
        if(auto drive=actor.drive_controller()) {
            std::ofstream first(prefix+".carla-drive-fault.json");
            m7_functional::write_drive_fault(first,drive->first_fault_observation());
            std::ofstream(prefix+".nx-sensor-handoffs")<<drive->nx_sensor_handoffs()<<'\n';
        }
        physical->drain();
    }
    if (watch)
        watch->write(prefix);
    if(event_sink){
        require(event_sink->finish(),"Leaf event drain");live_events.close();
        require(bool(live_events) && trace.drain(),"Leaf trace write");
    }else{
        std::ofstream events(prefix+".leaf-events.csv");events<<"ns,event,owner,epoch,source,deadline,value,detail\n";
        for(const auto& e:actor.input_events())format_event(events,e);
    }
    require(!trace.overflow && !actor.input_event_capacity_exhausted(), "Leaf event capacity");

    std::ofstream f(prefix + ".end.json");
    f << "{\"commands\":" << actor.received_commands() << ",\"can_tx\":" << channel.tx
      << ",\"can_rx\":" << channel.rx << ",\"epoch\":" << actor.epoch() << ",\"closed_ns\":" << closed
      << ",\"error\":\"" << error << "\"}";
    return 0;
}
} // namespace stratadrive::someip::test
