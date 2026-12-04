#include "actuator_electrical.hpp"
#include <algorithm>
#include <bit>
#include <charconv>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <filesystem>
#include <fcntl.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <poll.h>
#include <span>
#include <sstream>
#include <stdexcept>
#include <sys/file.h>
#include <sys/socket.h>
#include <tuple>
#include <type_traits>
#include <unistd.h>
#include <utility>
#include <vector>

namespace stratadrive::m7_external {
namespace {
namespace fs=std::filesystem;
using Clock = std::chrono::steady_clock;
using Outputs = PlantPort::Outputs;
constexpr std::uint64_t protocol = 0x4d3132504c414e31ULL;
constexpr std::size_t capacity = 8192;
enum class Operation : std::uint8_t { Init=1, Begin, Step, Finish, Commit, Abort, BeginStep };

class RpcTrace {
public:
    explicit RpcTrace(const char* variable):path_(std::getenv(variable)) {
        if(path_)rows_.reserve(65536);
    }
    ~RpcTrace() {
        if(!path_)return;
        try {
            std::ofstream out(path_);
            out.exceptions(std::ios::failbit|std::ios::badbit);
            out<<"seq,op,active_ns,total_ns\n";
            for(const auto& row:rows_)
                out<<row.sequence<<','<<unsigned(row.op)<<','<<row.active<<','<<row.total<<'\n';
            if(dropped_)std::cerr<<"plant RPC trace dropped "<<dropped_<<" rows\n";
        } catch(const std::exception& e) {
            std::cerr<<"plant RPC trace: "<<e.what()<<'\n';
        }
    }
    Clock::time_point stamp() const {return path_?Clock::now():Clock::time_point{};}
    void record(std::uint64_t seq,Operation op,Clock::time_point start,Clock::time_point active) {
        if(!path_)return;
        if(rows_.size()==rows_.capacity()){++dropped_;return;}
        using Ns=std::chrono::nanoseconds;
        rows_.push_back({seq,op,std::chrono::duration_cast<Ns>(active-start).count(),
            std::chrono::duration_cast<Ns>(Clock::now()-start).count()});
    }
private:
    struct Row {std::uint64_t sequence;Operation op;std::int64_t active,total;};
    const char* path_;
    std::vector<Row> rows_;
    std::size_t dropped_=0;
};

auto fields(battery::ModelIdentity& x) { return std::tie(x.epoch,x.sequence,x.source_time_ns); }
auto fields(battery::ElectricalPair& x) { return std::tie(x.voltage_v,x.current_a); }
auto fields(battery::CellExtrema& x) { return std::tie(x.minimum,x.maximum); }
template<class T> auto fields(battery::ModelMeasurement<T>& x) { return std::tie(x.value,x.identity,x.input_time_ns); }
auto fields(battery::SensorSnapshot& x) {
    return std::tie(x.batch,x.available,x.soc,x.electrical,x.temperature,x.cell_voltage,x.cell_temperature);
}
auto fields(power::ContactorPositions& x) { return std::tie(x.positive,x.negative,x.precharge); }
auto fields(power::CoilCommand& x) { return std::tie(x.close,x.discharge_bus); }
auto fields(power::Conditions& x) {
    return std::tie(x.lv_available,x.interlock_closed,x.isolation_ok,x.charger_connected,x.power_fault);
}
auto fields(power::SensorSnapshot& x) {
    return std::tie(x.identity,x.input_time_ns,x.pack_voltage_v,x.bus_voltage_v,x.pack_current_a,x.contactors,x.conditions);
}
auto fields(drive::HvFeedback& x) { return std::tie(x.bus_voltage_v,x.inverter_ready,x.local_fault); }
auto fields(drive::LocalSensors& x) { return std::tie(x.wheel_speed,x.hv); }
auto fields(steering::AngleMeasurement& x) { return std::tie(x.model_epoch,x.sequence,x.source_time_ns,x.angle_rad); }
auto fields(brake::PressureMeasurement& x) { return std::tie(x.model_epoch,x.sequence,x.source_time_ns,x.pressure_pa); }
auto fields(drive::TorqueMeasurement& x) { return std::tie(x.model_epoch,x.sequence,x.source_time_ns,x.torque_nm); }
auto fields(drive::TorqueEnvelope& x) { return std::tie(x.minimum_nm,x.maximum_nm); }
auto fields(steering::Actuation& x) { return std::tie(x.mode,x.target_rad,x.issued_time_ns); }
auto fields(brake::Actuation& x) { return std::tie(x.mode,x.target_pa,x.issued_time_ns); }
auto fields(drive::Actuation& x) { return std::tie(x.mode,x.target_nm,x.envelope,x.issued_time_ns); }
auto fields(simulation::OwnerActuation& x) { return std::tie(x.epoch,x.source_ns,x.steering,x.brake,x.drive,x.coils); }
auto fields(simulation::OwnerSensors& x) { return std::tie(x.source_ns,x.angle,x.pressure,x.torque,x.drive,x.power,x.battery); }
auto fields(SolverWork& x) { return std::tie(x.frame,x.begin,x.end,x.oldest,x.torque,x.dt,x.sleeping,x.wheel,x.rear_mean); }
auto fields(ElectricalAudit& x) {
    return std::tie(x.begin,x.end,x.wheel_source,x.wheel_oldest,x.wheel_rad_s,x.torque_nm,x.mechanical_j,
        x.total_mechanical_j,x.soc,x.balance_j,x.motor_loss_j,x.auxiliary_j,x.ohmic_j,
        x.capacitor_delta_j,x.circuit_loss_j,x.chemical_j);
}
struct State {
    bool ok=false;
    Time last=0,electrical=0,acquisition=0,coil_source=0;
    power::CoilCommand coils{};
    ElectricalAudit audit{};
    std::optional<simulation::OwnerSensors> sensors;
};
auto fields(State& x) { return std::tie(x.ok,x.last,x.electrical,x.acquisition,x.coil_source,x.coils,x.audit,x.sensors); }

template<class T> constexpr unsigned enum_bound() {
    if constexpr (std::is_same_v<T,Operation>) return unsigned(Operation::BeginStep)+1;
    if constexpr (std::is_same_v<T,brake::ActuationMode>) return 3;
    return 2;
}
template<class Stream,class T> void transfer(Stream& io,T& field);
template<class Stream,class T> void transfer(Stream& io,std::optional<T>& optional) {
    bool present=optional.has_value();
    transfer(io,present);
    if(!present) {optional.reset();return;}
    if(!optional)optional.emplace();
    transfer(io,*optional);
}
template<class Stream,class T,std::size_t N> void transfer(Stream& io,std::array<T,N>& data) {
    for(auto& item:data)transfer(io,item);
}
template<class Stream,class T> void transfer(Stream& io,T& field) {
    if constexpr (std::is_same_v<T,bool> || std::is_enum_v<T> || std::is_unsigned_v<T>) {
        auto bits=static_cast<std::uint64_t>(field);
        io.integer(bits);
        if constexpr (std::is_same_v<T,bool>) {
            if(bits>1)throw std::runtime_error("plant bool");
        } else if constexpr (std::is_enum_v<T>) {
            if(bits>=enum_bound<T>())throw std::runtime_error("plant enum");
        } else if(bits>std::numeric_limits<T>::max())throw std::runtime_error("plant value range");
        field=static_cast<T>(bits);
    } else if constexpr (std::is_same_v<T,double>) {
        auto bits=std::bit_cast<std::uint64_t>(field);
        io.integer(bits);
        field=std::bit_cast<double>(bits);
        if(!std::isfinite(field))throw std::runtime_error("non-finite plant value");
    } else {
        std::apply([&](auto&... values) { (transfer(io,values),...); },fields(field));
    }
}
struct Encoder {
    std::vector<std::uint8_t> bytes;
    void integer(std::uint64_t& value) {
        for(unsigned shift=64;shift;shift-=8)bytes.push_back(static_cast<std::uint8_t>(value>>(shift-8)));
    }
};
struct Decoder {
    std::span<const std::uint8_t> bytes;
    void integer(std::uint64_t& value) {
        if(bytes.size()<8)throw std::runtime_error("short plant value");
        value=0;
        for(auto byte:bytes.first(8))value=(value<<8)|byte;
        bytes=bytes.subspan(8);
    }
    void finish() const { if(!bytes.empty())throw std::runtime_error("extra plant bytes"); }
};

std::vector<std::uint8_t> read_record(const fs::path& path) {
    std::ifstream input(path,std::ios::binary);
    if(!input)throw std::runtime_error("missing durable plant record: "+path.filename().string());
    std::vector<std::uint8_t> bytes(capacity+1);
    input.read(reinterpret_cast<char*>(bytes.data()),bytes.size());
    if(input.bad() || input.gcount()>static_cast<std::streamsize>(capacity))
        throw std::runtime_error("invalid durable plant record size");
    bytes.resize(input.gcount());
    return bytes;
}

struct SyncTiming {Clock::duration file{},directory{};};
void persist(const fs::path& path,std::span<const std::uint8_t> bytes,
             SyncTiming* timing=nullptr,bool sync_directory=true) {
    const auto check_existing=[&] {
        if(!std::ranges::equal(read_record(path),bytes))
            throw std::runtime_error("conflicting durable plant record");
    };
    auto temporary=path.string()+".XXXXXX";
    const auto fd=::mkstemp(temporary.data());
    if(fd<0)throw std::runtime_error("plant record temporary file");
    try {
        auto remaining=bytes;
        while(!remaining.empty()) {
            const auto n=::write(fd,remaining.data(),remaining.size());
            if(n<0 && errno==EINTR)continue;
            if(n<=0)throw std::runtime_error("plant record write");
            remaining=remaining.subspan(n);
        }
        const auto file_started=timing?Clock::now():Clock::time_point{};
        if(::fsync(fd))throw std::runtime_error("plant record fsync");
        if(timing)timing->file=Clock::now()-file_started;
        if(::link(temporary.c_str(),path.c_str())) {
            if(errno!=EEXIST)throw std::runtime_error("plant record publish");
            check_existing();
        }
        if(sync_directory) {
            const auto dir=::open(path.parent_path().c_str(),O_RDONLY|O_DIRECTORY|O_CLOEXEC);
            if(dir<0)throw std::runtime_error("plant directory open");
            const auto dir_started=timing?Clock::now():Clock::time_point{};
            const auto synced=::fsync(dir);
            if(timing)timing->directory=Clock::now()-dir_started;
            ::close(dir);
            if(synced)throw std::runtime_error("plant directory fsync");
        }
    } catch(...) {
        ::close(fd);::unlink(temporary.c_str());throw;
    }
    ::close(fd);::unlink(temporary.c_str());
}

struct CompletedWork {SolverWork work{};std::uint64_t ticket=0;};
auto fields(CompletedWork& x) {return std::tie(x.work,x.ticket);}
struct LedgerEntry {CompletedWork receipt;power::CoilCommand before{},after{};ElectricalAudit audit;};
auto fields(LedgerEntry& x) { return std::tie(x.receipt,x.before,x.after,x.audit); }

template<class T> std::vector<std::uint8_t> encode(T value) {
    Encoder encoder;
    transfer(encoder,value);
    return std::move(encoder.bytes);
}
template<class T> T decode(const std::vector<std::uint8_t>& bytes) {
    Decoder decoder{bytes};
    T entry{};
    transfer(decoder,entry);
    decoder.finish();
    return entry;
}

class LedgerLock {
public:
    explicit LedgerLock(const fs::path& directory) {
        fd_=::open((directory/"ledger.lock").c_str(),O_CREAT|O_RDWR|O_CLOEXEC,0600);
        if(fd_<0 || ::flock(fd_,LOCK_EX|LOCK_NB)) {
            if(fd_>=0)::close(fd_);
            throw std::runtime_error("Host EV ledger owner unavailable");
        }
    }
    LedgerLock(const LedgerLock&)=delete;
    LedgerLock& operator=(const LedgerLock&)=delete;
    ~LedgerLock(){::close(fd_);}
private:
    int fd_;
};

class WorkLedger {
public:
    explicit WorkLedger(const fs::path& directory):directory_(directory),lock_(directory) {}
    CompletedWork receipt(std::uint64_t frame) const {
        auto entry=decode<CompletedWork>(read_record(work_path(frame)));
        if(entry.work.frame!=frame || !entry.work.valid() || !entry.ticket)
            throw std::runtime_error("durable CARLA receipt identity");
        const auto raw=read_record(directory_/("intent-"+std::to_string(frame)+".bin"));
        Decoder intent{raw};
        std::uint64_t ticket=0,begin=0;
        transfer(intent,ticket);
        transfer(intent,begin);
        intent.finish();
        if(ticket!=entry.ticket || begin!=entry.work.begin)
            throw std::runtime_error("completed CARLA receipt conflicts with advance intent");
        return entry;
    }
    void commit(const LedgerEntry& entry,SyncTiming* timing=nullptr) const {
        auto bytes=encode(entry);
        persist(energy_path(entry.receipt.work.frame,".commit"),bytes,timing);
    }
    void acknowledge(const LedgerEntry& entry,SyncTiming* timing=nullptr) const {
        const auto& work=entry.receipt.work;
        std::ostringstream out;
        out<<std::setprecision(17)<<"{\"frame\":"<<work.frame<<",\"end_ns\":\""<<work.end
           <<"\",\"ticket\":\""<<entry.receipt.ticket<<"\",\"total_mechanical_j\":"
           <<entry.audit.total_mechanical_j<<",\"balance_j\":"<<entry.audit.balance_j
           <<",\"soc\":"<<entry.audit.soc<<"}\n";
        auto text=out.str();
        persist(energy_path(work.frame,".ack"),{reinterpret_cast<const std::uint8_t*>(text.data()),text.size()},timing);
    }
    std::vector<std::uint64_t> receipts() const {
        auto frames=record_frames("receipt-",".work");
        const auto intents=record_frames("intent-",".bin");
        const auto commits=record_frames("ev-",".commit");
        if(!std::ranges::includes(intents,frames) || !std::ranges::includes(frames,commits))
            throw std::runtime_error("advance, receipt or EV commit proof is missing");
        return frames;
    }
    bool unresolved() const {
        return record_frames("intent-",".bin")!=record_frames("receipt-",".work");
    }
    std::optional<LedgerEntry> committed(std::uint64_t frame) const {
        const auto path=energy_path(frame,".commit");
        if(!fs::exists(path))return std::nullopt;
        auto entry=decode<LedgerEntry>(read_record(path));
        if(encode(entry.receipt)!=encode(receipt(frame)))
            throw std::runtime_error("durable energy commit does not match receipt");
        return entry;
    }
private:
    std::vector<std::uint64_t> record_frames(std::string_view prefix,std::string_view suffix) const {
        std::vector<std::uint64_t> frames;
        for(const auto& path:fs::directory_iterator(directory_)) {
            const auto name=path.path().filename().string();
            if(!name.starts_with(prefix) || !name.ends_with(suffix) || name.size()<=prefix.size()+suffix.size())continue;
            const auto number=std::string_view(name).substr(prefix.size(),name.size()-prefix.size()-suffix.size());
            std::uint64_t frame=0;
            const auto [end,error]=std::from_chars(number.data(),number.data()+number.size(),frame);
            if(error!=std::errc{} || end!=number.data()+number.size() || !frame || !path.is_regular_file())
                throw std::runtime_error("invalid durable plant record name or type");
            frames.push_back(frame);
        }
        std::ranges::sort(frames);
        const auto adjacent=std::adjacent_find(frames.begin(),frames.end(),[](auto a,auto b){return b!=a+1;});
        if(adjacent!=frames.end())throw std::runtime_error("incomplete durable CARLA work sequence");
        return frames;
    }
    fs::path work_path(std::uint64_t frame) const {return directory_/("receipt-"+std::to_string(frame)+".work");}
    fs::path energy_path(std::uint64_t frame,const char* suffix) const {
        return directory_/("ev-"+std::to_string(frame)+suffix);
    }
    fs::path directory_;
    LedgerLock lock_;
};

class Channel {
public:
    explicit Channel(int fd,std::size_t limit=capacity):fd_(fd),limit_(limit) {
        if(fd_<3)throw std::runtime_error("dedicated plant socket required");
    }
    Channel(const Channel&)=delete;
    Channel& operator=(const Channel&)=delete;
    ~Channel() { close(); }
    void close() noexcept { if(fd_>=0) {::close(fd_);fd_=-1;} }
    void interrupt() noexcept {::shutdown(fd_,SHUT_RDWR);}
    bool peer_closed() const noexcept {
        pollfd p{fd_,POLLRDHUP,0};
        return ::poll(&p,1,0)>0 && (p.revents&(POLLRDHUP|POLLERR|POLLHUP));
    }
    void send(std::vector<std::uint8_t>& bytes) {
        auto deadline=Clock::now()+std::chrono::seconds(3);
        std::uint64_t size=bytes.size();
        if(size==0 || size>limit_)throw std::runtime_error("invalid plant send size");
        Encoder record;
        record.bytes.reserve(8+bytes.size());
        record.integer(size);
        record.bytes.insert(record.bytes.end(),bytes.begin(),bytes.end());
        move(record.bytes,deadline,true);
    }
    std::vector<std::uint8_t> receive(bool between_requests=false) {
        const auto start=Clock::now();
        auto deadline=start+std::chrono::seconds(between_requests?5:3);
        std::array<std::uint8_t,8> prefix{};
        if(!move(prefix,deadline,false,between_requests))return {};
        Decoder header{prefix};
        std::uint64_t size=0;
        header.integer(size);
        if(size==0 || size>limit_)throw std::runtime_error("invalid plant receive size");
        std::vector<std::uint8_t> bytes(size);
        move(bytes,deadline,false);
        return bytes;
    }
private:
    bool move(std::span<std::uint8_t> bytes,Clock::time_point deadline,bool sending,bool at_boundary=false) {
        bool partial=false;
        while(!bytes.empty()) {
            auto left=std::chrono::ceil<std::chrono::milliseconds>(deadline-Clock::now()).count();
            if(left<=0)throw std::runtime_error("plant peer deadline");
            pollfd p{fd_,static_cast<short>(sending?POLLOUT:POLLIN),0};
            const auto ready=::poll(&p,1,static_cast<int>(left));
            if(ready<0 && errno==EINTR)continue;
            if(ready<=0)throw std::runtime_error("plant peer poll");
            auto n=sending?::send(fd_,bytes.data(),bytes.size(),MSG_NOSIGNAL|MSG_DONTWAIT):
                ::recv(fd_,bytes.data(),bytes.size(),MSG_DONTWAIT);
            if(n<0 && (errno==EINTR || errno==EAGAIN))continue;
            if(n==0 && at_boundary && !partial)return false;
            if(n<=0)throw std::runtime_error("plant peer disconnected or truncated");
            partial=true;
            bytes=bytes.subspan(static_cast<std::size_t>(n));
        }
        return true;
    }
    int fd_;
    const std::size_t limit_;
};

class RemoteStatePort:public PlantPort {
public:
    const std::optional<simulation::OwnerSensors>& sensors() const override { return state_.sensors; }
    const ElectricalAudit& audit() const override { return state_.audit; }
    bool ok() const override { return state_.ok && error_.empty(); }
    const std::string& error() const override { return error_; }
    Time last_success() const override { return state_.last; }
    Time electrical_time() const override { return state_.electrical; }
    Time electrical_acquisition() const override { return state_.acquisition; }
    Time applied_coil_source() const override { return state_.coil_source; }
    power::CoilCommand applied_coils() const override { return state_.coils; }
    bool advance_actuators(Time,const std::optional<Wheel>&,const Outputs&,std::uint32_t,bool) override { return false; }
    bool settle_observed_frame(const SolverWork&) override { return false; }
    bool settle_carla_frame(const CarlaWork&) override { return false; }
    bool prepare_wall_rejoin(std::uint32_t,std::uint32_t) override { return false; }
    bool electrical_ok() const override { return ok(); }
    bool begin_terminal_response() override { return false; }
protected:
    State state_{};
    std::string error_;
};

class RemotePlant final: public RemoteStatePort {
public:
    RemotePlant(int descriptor,Time start,std::uint32_t application):channel_(descriptor) {
        if(!request(Operation::Init,start,application))throw std::runtime_error(error_);
    }
    bool step(Time now,const std::optional<Wheel>& wheel,const Outputs& outputs,std::uint32_t application,bool protect) override {
        if(auto first=std::exchange(first_work_,std::nullopt))
            return request(Operation::BeginStep,*first,now,wheel,outputs,application,protect);
        return request(Operation::Step,now,wheel,outputs,application,protect);
    }
    bool begin_work_frame(const SolverWork& work) override {
        if(!merge_begin_)return request(Operation::Begin,work);
        if(first_work_ || !ok() || !work.valid() || work.begin!=state_.electrical)return false;
        first_work_=work;
        return true;
    }
    bool finish_work_frame(Time end) override {
        if(auto first=std::exchange(first_work_,std::nullopt);first && !request(Operation::Begin,*first))
            return false;
        return request(Operation::Finish,end);
    }
    void commit_work_frame() override {
        if(!request(Operation::Commit))throw std::runtime_error(error_);
    }
    void abort_work_frame() override {
        first_work_.reset();
        if(error_.empty())request(Operation::Abort);
    }
private:
    template<class... T> bool request(Operation op,T... fields_of_request) {
        if(!error_.empty())return false;
        try {
            Encoder request;
            auto version=protocol;
            auto sequence=++sequence_;
            transfer(request,version);
            transfer(request,sequence);
            transfer(request,op);
            (transfer(request,fields_of_request),...);
            const auto begin=trace_.stamp();
            channel_.send(request.bytes);
            auto response=channel_.receive();
            const auto received=trace_.stamp();
            Decoder reader{response};
            std::uint64_t reply=0;
            transfer(reader,reply);
            transfer(reader,state_);
            reader.finish();
            trace_.record(sequence,op,begin,received);
            if(reply!=sequence || !state_.ok)throw std::runtime_error("Host plant rejected the transaction");
            return true;
        } catch(const std::exception& e) {
            error_=e.what();
            channel_.close();
            return false;
        }
    }
    Channel channel_;
    RpcTrace trace_{"STRATADRIVE_M12_PLANT_NX_TRACE"};
    std::uint64_t sequence_=0;
    const bool merge_begin_=std::getenv("STRATADRIVE_M12_MERGE_BEGIN")!=nullptr;
    std::optional<SolverWork> first_work_;
};
constexpr std::uint64_t stream_version=0x4d31325055420102ULL;
constexpr Time millisecond=1'000'000;

struct Start {std::uint64_t version=stream_version;Time source=0;std::uint32_t application=0;};
auto fields(Start& x) {return std::tie(x.version,x.source,x.application);}
struct Publication {
    std::uint64_t frame=0;
    Time source=0;
    std::uint32_t release=0;
    bool protection=false;
    Outputs outputs{};
};
auto fields(Publication& x) {return std::tie(x.frame,x.source,x.release,x.protection,x.outputs);}

struct StepInput {
    std::optional<Wheel> wheel;
    Outputs outputs{};
    std::uint32_t release=0;
    bool protection=false;
};
auto fields(StepInput& x) {return std::tie(x.wheel,x.outputs,x.release,x.protection);}
enum class ProgressKind : std::uint8_t { Revise, Seal };
struct Progress {
    ProgressKind kind{};
    std::uint64_t frame=0;
    Time source=0;
    StepInput input{};
};
auto fields(Progress& x) {return std::tie(x.kind,x.frame,x.source,x.input);}

struct PlantBatch {
    SolverWork work{};
    std::vector<State> samples;
    State settled{};
};
PlantBatch decode_batch(const std::vector<std::uint8_t>& bytes) {
    Decoder input{bytes};
    PlantBatch batch;
    std::uint64_t count=0;
    transfer(input,batch.work);
    transfer(input,count);
    if(!batch.work.valid() || count<9 || count>11)throw std::runtime_error("Host plant sample coverage");
    batch.samples.resize(count);
    Time prior=batch.work.begin;
    for(auto& sample:batch.samples) {
        transfer(input,sample);
        if(!sample.ok || !sample.sensors || sample.sensors->source_ns!=sample.last ||
           sample.last<=prior || sample.last>batch.work.end || sample.electrical!=sample.last)
            throw std::runtime_error("Host plant sample provenance");
        prior=sample.last;
    }
    transfer(input,batch.settled);
    input.finish();
    if(!batch.settled.ok || batch.settled.last!=prior || batch.settled.electrical!=batch.work.end ||
       batch.settled.audit.end!=batch.work.end)
        throw std::runtime_error("Host plant settlement provenance");
    return batch;
}

// The simulator offers one completed interval at a time. This rendezvous is
// outside the ECU scheduler. Each Step only consumes a pre-existing sample.
class StreamPlant final: public RemoteStatePort {
public:
    StreamPlant(int descriptor,Time start,std::uint32_t application)
        :channel_(descriptor,65536) {
        state_={};state_.ok=true;state_.last=state_.electrical=start;
        io_=std::thread([this,start,application]{exchange(start,application);});
    }
    ~StreamPlant() override {
        {
            std::lock_guard lock(mutex_);stopping_=true;
        }
        changed_.notify_all();
        channel_.interrupt();
        io_.join();
    }
    void complete_boundary(Time frame,Time now,const Outputs& outputs,std::uint32_t release,bool protection) override {
        expected_={std::nullopt,outputs,release,protection};
        publish(encode(Publication{frame,now,release,protection,outputs}));
    }
    bool begin_work_frame(const SolverWork& work) override {
        if(current_ || work.begin!=state_.electrical)return reject("plant begin out of order");
        auto batch=decode_batch(take());
        if(encode(batch.work)!=encode(work))return reject("Host plant batch differs from verified physics receipt");
        current_=std::move(batch);
        expected_.wheel=work.wheel;
        cursor_=0;
        return true;
    }
    bool step(Time now,const std::optional<Wheel>& wheel,const Outputs& outputs,std::uint32_t release,bool protect) override {
        if(!current_ || cursor_==current_->samples.size() || current_->samples[cursor_].last!=now)
            return reject("missing or mismatched Host sample on native 1ms grid");
        const StepInput original{wheel,outputs,release,protect};
        if(encode(original)!=encode(expected_)) {
            publish(encode(Progress{ProgressKind::Revise,current_->work.frame,now,original}));
            auto revised=decode_batch(take());
            if(encode(revised.work)!=encode(current_->work) || revised.samples.size()!=current_->samples.size())
                return reject("Host revision work identity changed");
            for(std::size_t sample=0;sample<cursor_;++sample)
                if(encode(revised.samples[sample])!=encode(current_->samples[sample]))
                    return reject("Host revision changed already consumed Actual");
            if(revised.samples[cursor_].last!=now)return reject("Host revision step identity changed");
            current_=std::move(revised);
            expected_=original;
        }
        state_=current_->samples[cursor_++];
        return true;
    }
    bool finish_work_frame(Time end) override {
        if(!current_ || cursor_!=current_->samples.size() || current_->work.end!=end)
            return reject("Host work coverage at committed boundary");
        publish(encode(Progress{ProgressKind::Seal,current_->work.frame,end,{}}));
        const auto committed=decode<State>(take());
        if(encode(committed)!=encode(current_->settled))return reject("Host committed state differs from consumed inputs");
        state_=committed;
        current_.reset();
        return true;
    }
    void commit_work_frame() override {throw std::logic_error("stream plant requires original boundary publication");}
    void abort_work_frame() override {current_.reset();}
private:
    bool reject(const char* error) {error_=error;return false;}
    void publish(std::vector<std::uint8_t> record) {
        {
            std::lock_guard lock(mutex_);
            if(outgoing_ || incoming_ || !failure_.empty())
                throw std::runtime_error(failure_.empty()?"Host plant publication overrun":failure_);
            outgoing_=std::move(record);
        }
        changed_.notify_one();
    }
    std::vector<std::uint8_t> take() {
        std::unique_lock lock(mutex_);
        if(!changed_.wait_for(lock,std::chrono::seconds(5),[&]{return incoming_ || !failure_.empty();}))
            throw std::runtime_error("original Host plant state did not arrive");
        if(!incoming_)throw std::runtime_error(failure_);
        return std::move(*std::exchange(incoming_,std::nullopt));
    }
    void exchange(Time start,std::uint32_t application) try {
        auto bytes=encode(Start{stream_version,start,application});
        channel_.send(bytes);
        for(;;) {
            std::vector<std::uint8_t> record;
            {
                std::unique_lock lock(mutex_);
                changed_.wait(lock,[&]{return outgoing_ || stopping_;});
                if(stopping_)return;
                record=std::move(*std::exchange(outgoing_,std::nullopt));
            }
            channel_.send(record);
            auto response=channel_.receive(true);
            if(response.empty())throw std::runtime_error("Host plant disconnected");
            {
                std::lock_guard lock(mutex_);
                incoming_=std::move(response);
            }
            changed_.notify_one();
        }
    } catch(const std::exception& e) {
        {
            std::lock_guard lock(mutex_);
            failure_=e.what();
        }
        changed_.notify_one();
    }
    Channel channel_;
    std::mutex mutex_;
    std::condition_variable changed_;
    bool stopping_=false;
    std::string failure_;
    std::optional<std::vector<std::uint8_t>> outgoing_,incoming_;
    std::optional<PlantBatch> current_;
    StepInput expected_{};
    std::size_t cursor_=0;
    std::thread io_;
};

State current_state(const ActuatorElectrical& plant) {
    return {plant.ok(),plant.last_success(),plant.electrical_time(),plant.electrical_acquisition(),
            plant.applied_coil_source(),plant.applied_coils(),plant.audit(),plant.sensors()};
}

bool wait_file(const fs::path& path,Clock::time_point deadline) {
    while(!fs::exists(path)) {
        if(Clock::now()>=deadline)return false;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    return true;
}

// The original Plant stays alive after the target socket is retired. The local
// CARLA owner can only request a protected interval and furnish its receipt.
void run_host_protection(ActuatorElectrical& plant,const WorkLedger& ledger,
                         const fs::path& directory,const fs::path& guard,std::uint64_t frame) {
    if(!frame)return;
    for(unsigned i=0;i<300;++i,++frame) {
        const auto request=guard/("request-"+std::to_string(frame)+".bin");
        const auto deadline=Clock::now()+std::chrono::seconds(12);
        while(!fs::exists(request)) {
            if(fs::exists(guard/"complete"))return;
            if(Clock::now()>=deadline)throw std::runtime_error("local protective interval request timed out");
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        const auto bytes=read_record(request);
        Decoder input{bytes};
        Time requested_frame=0,begin=0;
        transfer(input,requested_frame);
        transfer(input,begin);
        input.finish();
        const auto& sensors=plant.sensors();
        if(requested_frame!=frame || begin!=plant.electrical_time() || !sensors || !sensors->angle ||
           !sensors->pressure || !sensors->torque || sensors->source_ns!=plant.last_success() ||
           sensors->source_ns>begin || begin-sensors->source_ns>=millisecond)
            throw std::runtime_error("local protective sample scope");
        std::ostringstream out;
        out<<std::setprecision(17)<<"{\"frame\":"<<frame<<",\"begin_ns\":"<<begin
           <<",\"sample_ns\":"<<sensors->source_ns<<",\"angle_rad\":"<<sensors->angle->angle_rad
           <<",\"pressure_pa\":"<<sensors->pressure->pressure_pa<<",\"motor_actual_nm\":"<<sensors->torque->torque_nm<<"}\n";
        const auto sample=out.str();
        persist(guard/("sample-"+std::to_string(frame)+".json"),
                {reinterpret_cast<const std::uint8_t*>(sample.data()),sample.size()});
        if(!wait_file(directory/("receipt-"+std::to_string(frame)+".work"),
                      Clock::now()+std::chrono::seconds(5)))
            throw std::runtime_error("protected CARLA advance has no verified receipt");
        const auto receipt=ledger.receipt(frame);
        const auto coils=plant.applied_coils();
        if(receipt.work.begin!=begin || receipt.work.torque!=0 || !plant.begin_work_frame(receipt.work))
            throw std::runtime_error("local protective solver work binding");
        for(auto step=plant.last_success()+millisecond;step<=receipt.work.end;step+=millisecond)
            if(!plant.step(step,receipt.work.wheel,{},0,true))
                throw std::runtime_error("local protective actuator: "+plant.error());
        if(!plant.finish_work_frame(receipt.work.end))
            throw std::runtime_error("local protective settlement: "+plant.error());
        const LedgerEntry entry{receipt,coils,plant.applied_coils(),plant.audit()};
        ledger.commit(entry);
        plant.commit_work_frame();
        ledger.acknowledge(entry);
    }
    throw std::runtime_error("local protective interval limit");
}

// A published Actuation cannot grant CARLA authority. The existing gate still
// validates P05 proof and original deadlines before starting each physical tick.
void stream_host(int descriptor,const fs::path& directory) {
    Channel channel(descriptor,65536);
    WorkLedger ledger(directory);
    if(!ledger.receipts().empty() || ledger.unresolved())
        throw std::runtime_error("stream plant requires a new ledger");
    const auto init=decode<Start>(channel.receive());
    if(init.version!=stream_version || !init.source || init.application!=42)
        throw std::runtime_error("invalid stream plant INIT");
    ActuatorElectrical plant(init.source,init.application,PlantExecution::CoupledLatchedWork);
    std::ofstream timing(directory.parent_path()/"plant-stream.csv");
    if(!timing)throw std::runtime_error("open plant stream trace");
    timing<<"frame,samples,prepare_ns,settle_ns,persist_ns,revisions,"
          <<"boundary_file_fsync_ns,boundary_directory_fsync_ns,commit_file_fsync_ns,"
          <<"commit_directory_fsync_ns,ack_file_fsync_ns,ack_directory_fsync_ns\n";
    const auto* guard=std::getenv("STRATADRIVE_M12_PROTECT_DIR");
    const auto* grouped=std::getenv("STRATADRIVE_M12_GROUP_BOUNDARY_SYNC");
    const bool group_boundary=grouped && std::string_view(grouped)=="1";
    std::uint64_t previous=0;
    for(;;) {
        std::vector<std::uint8_t> record;
        try {
            record=channel.receive(true);
        } catch(const std::runtime_error&) {
            if(!guard)throw;
            break;
        }
        if(record.empty())break;
        const auto job=decode<Publication>(record);
        if(!job.frame || job.frame>UINT32_MAX || (previous && job.frame!=previous+1) ||
           job.source!=plant.electrical_time() || (job.release && job.release!=init.application))
            throw std::runtime_error("invalid stream plant actuation scope");
        for(const auto& out:job.outputs)if(out && (out->epoch!=init.application ||
            !out->source_ns || out->source_ns>job.source))
            throw std::runtime_error("invalid stream original source");
        const auto before=plant.applied_coils();
        // Immutable boundary: source/epoch, original actuator selections and
        // coil state are durable before the CARLA writer stages this interval.
        Encoder boundary;
        auto recorded=job;
        auto coils=before;
        transfer(boundary,recorded);
        transfer(boundary,coils);
        SyncTiming boundary_sync,commit_sync,ack_sync;
        // The CARLA owner fsyncs the intent in this same directory before it
        // can advance. That barrier can also persist the already linked name.
        persist(directory/("boundary-"+std::to_string(job.frame)+".bin"),boundary.bytes,
                &boundary_sync,!group_boundary);
        const auto wait=Clock::now()+std::chrono::seconds(guard?12:5);
        const auto name=directory/("receipt-"+std::to_string(job.frame)+".work");
        const auto intent=directory/("intent-"+std::to_string(job.frame)+".bin");
        bool retired_without_intent=false;
        while(!fs::exists(name)) {
            // A valid normal advance may be staged before the target disappears.
            // Only its local writer can retire the frame without an intent.
            if(!fs::exists(intent) && ((!guard && channel.peer_closed()) ||
               (guard && fs::exists(fs::path(guard)/("request-"+std::to_string(job.frame)+".bin"))))) {
                retired_without_intent=true;
                break;
            }
            if(Clock::now()>=wait)throw std::runtime_error("CARLA did not publish completed solver work");
            std::this_thread::sleep_for(std::chrono::microseconds(500));
        }
        if(retired_without_intent)break;
        auto receipt=ledger.receipt(job.frame);
        if(receipt.work.begin!=job.source)throw std::runtime_error("stream plant receipt binding");
        const auto terminal=receipt.work.end;
        const auto first=plant.last_success()+millisecond;
        std::uint64_t count=terminal<first?0:(terminal-first)/millisecond+1;
        if(count<9 || count>11)throw std::runtime_error("stream plant integration grid");
        Clock::duration prepare{},settle{};
        std::vector<Progress> revisions;
        bool sealed=false;
        // The sample window is conditional on unchanged original input. The
        // target admits each sample only after checking that exact step input.
        // A changed output rewinds this candidate, never a durable commit.
        for(;;) {
            const auto started=Clock::now();
            if(!plant.begin_work_frame(receipt.work))
                throw std::runtime_error("stream plant begin: "+plant.error());
            Encoder output;
            transfer(output,receipt.work);
            transfer(output,count);
            StepInput held{receipt.work.wheel,job.outputs,job.release,job.protection};
            auto change=revisions.begin();
            for(auto step=first;step<=terminal;step+=millisecond) {
                if(change!=revisions.end() && change->source==step)held=(change++)->input;
                if(!plant.step(step,held.wheel,held.outputs,held.release,held.protection))
                    throw std::runtime_error("stream plant response: "+plant.error());
                auto state=current_state(plant);
                transfer(output,state);
            }
            const auto integrated=Clock::now();
            prepare+=integrated-started;
            if(!plant.finish_work_frame(terminal))
                throw std::runtime_error("stream plant finish: "+plant.error());
            settle+=Clock::now()-integrated;
            auto state=current_state(plant);
            transfer(output,state);
            if(channel.peer_closed())break;
            std::vector<std::uint8_t> reply;
            try {
                channel.send(output.bytes);
                reply=channel.receive(true);
            } catch(const std::runtime_error&) {
                if(!guard && !channel.peer_closed())throw;
                break;
            }
            if(reply.empty())break;
            auto progress=decode<Progress>(reply);
            if(progress.frame!=job.frame)throw std::runtime_error("stream plant progress frame");
            if(progress.kind==ProgressKind::Seal && progress.source==terminal) {
                sealed=true;
                break;
            }
            if(progress.kind!=ProgressKind::Revise || progress.source<first || progress.source>terminal ||
               (progress.source-first)%millisecond || (!revisions.empty() && progress.source<=revisions.back().source))
                throw std::runtime_error("stream plant revision order");
            revisions.push_back(std::move(progress));
            plant.rollback_pending_work();
        }
        if(!sealed && !guard) {
            // Original completed physics still settles with its original coil
            // boundary. No candidate actuator sample survives a disconnect.
            plant.rollback_pending_work();
            if(!plant.settle_latched_work(receipt.work,before))
                throw std::runtime_error("stream terminal energy: "+plant.error());
        }
        const auto settled=Clock::now();
        const LedgerEntry entry{receipt,before,plant.applied_coils(),plant.audit()};
        ledger.commit(entry,&commit_sync);
        plant.commit_work_frame();
        ledger.acknowledge(entry,&ack_sync);
        const auto persisted=Clock::now();
        const auto ns=[](auto duration){return std::chrono::duration_cast<std::chrono::nanoseconds>(duration).count();};
        timing<<job.frame<<','<<count<<','<<ns(prepare)<<','<<ns(settle)<<','
            <<ns(persisted-settled)<<','<<revisions.size()<<','<<ns(boundary_sync.file)<<','
            <<ns(boundary_sync.directory)<<','<<ns(commit_sync.file)<<','<<ns(commit_sync.directory)
            <<','<<ns(ack_sync.file)<<','<<ns(ack_sync.directory)<<'\n';
        previous=job.frame;
        if(!sealed || channel.peer_closed())break;
        auto confirmation=encode(current_state(plant));
        try {
            channel.send(confirmation);
        } catch(const std::runtime_error&) {
            if(!guard)throw;
            break;
        }
    }
    channel.interrupt();
    if(guard)run_host_protection(plant,ledger,directory,fs::path(guard),previous?previous+1:0);
}

}

std::unique_ptr<PlantPort> attach_remote_plant(int descriptor,Time start,std::uint32_t application) {
    if(std::getenv("STRATADRIVE_M12_STREAM_PLANT"))
        return std::make_unique<StreamPlant>(descriptor,start,application);
    return std::make_unique<RemotePlant>(descriptor,start,application);
}

void serve_remote_plant(int descriptor) {
    if(std::getenv("STRATADRIVE_M12_STREAM_PLANT")) {
        const auto* directory=std::getenv("STRATADRIVE_M12_LATCH_DIR");
        if(!directory)throw std::runtime_error("stream plant requires a Host work ledger");
        stream_host(descriptor,directory);
        return;
    }
    Channel channel(descriptor);
    RpcTrace trace{"STRATADRIVE_M12_PLANT_HOST_TRACE"};
    std::unique_ptr<ActuatorElectrical> plant;
    std::optional<WorkLedger> ledger;
    if(const auto* directory=std::getenv("STRATADRIVE_M12_LATCH_DIR")) {
        ledger.emplace(directory);
        if(!ledger->receipts().empty() || ledger->unresolved())throw std::runtime_error("live plant requires a new receipt ledger");
    }
    std::uint64_t crash_ticket=0;
    if(const auto* value=std::getenv("STRATADRIVE_M12_CRASH_BEFORE_COMMIT_TICKET")) {
        const std::string_view input(value);
        const auto [end,error]=std::from_chars(input.data(),input.data()+input.size(),crash_ticket);
        if(!ledger || !crash_ticket || error!=std::errc{} || end!=input.data()+input.size())
            throw std::runtime_error("commit fault requires a valid ticket and the test ledger");
    }
    std::optional<LedgerEntry> pending;
    std::uint64_t committed_frame=0;
    bool initial_commit=false;
    const auto begin_work=[&](const SolverWork& work) {
        if(ledger) {
            auto receipt=ledger->receipt(work.frame);
            if(encode(receipt.work)!=encode(work))throw std::runtime_error("NX work differs from durable Host receipt");
            pending=LedgerEntry{receipt,plant->applied_coils(),{},{}};
        }
        return plant->begin_work_frame(work);
    };
    const auto terminal_settlement=[&] {
        if(!plant)return;
        if(!ledger){plant->abort_work_frame();return;}
        plant->rollback_pending_work();
        const auto frames=ledger->receipts();
        if(frames.empty() || frames.back()==committed_frame)return;
        if(committed_frame ? frames.back()!=committed_frame+1 : frames.size()!=1)
            throw std::runtime_error("terminal settlement needs every original solver receipt");
        auto receipt=ledger->receipt(frames.back());
        const auto coils=plant->applied_coils();
        if(!plant->settle_latched_work(receipt.work,coils))
            throw std::runtime_error("terminal solver work rejected");
        LedgerEntry entry{receipt,coils,coils,plant->audit()};
        ledger->commit(entry);
        ledger->acknowledge(entry);
    };
    std::uint64_t expected=1;
    try {
        for(;;) {
            auto bytes=channel.receive(true);
            if(bytes.empty())break;
            Decoder reader{bytes};
            std::uint64_t version=0,sequence=0;
            Operation op{};
            transfer(reader,version);
            transfer(reader,sequence);
            transfer(reader,op);
            if(version!=protocol || sequence!=expected++ || (!plant && op!=Operation::Init)
                    || (plant && op==Operation::Init))throw std::runtime_error("plant transaction identity");
            const auto begin=trace.stamp();
            bool ok=false;
            switch(op) {
            case Operation::Init: {
                Time start=0;
                std::uint32_t application=0;
                transfer(reader,start);
                transfer(reader,application);
                reader.finish();
                if(!start || application!=42)throw std::runtime_error("plant INIT identity");
                plant=std::make_unique<ActuatorElectrical>(start,application,
                    ledger?PlantExecution::CoupledLatchedWork:PlantExecution::CoupledObservedWork);
                ok=true;
                break;
            }
            case Operation::Begin: {
                SolverWork work{};
                transfer(reader,work);
                reader.finish();
                ok=begin_work(work);
                break;
            }
            case Operation::BeginStep:
            case Operation::Step: {
                std::optional<SolverWork> first;
                if(op==Operation::BeginStep) {
                    first.emplace();
                    transfer(reader,*first);
                }
                Time now=0;
                std::optional<Wheel> wheel;
                PlantPort::Outputs outputs{};
                std::uint32_t application=0;
                bool protect=false;
                transfer(reader,now);
                transfer(reader,wheel);
                transfer(reader,outputs);
                transfer(reader,application);
                transfer(reader,protect);
                reader.finish();
                ok=(!first || begin_work(*first)) && plant->step(now,wheel,outputs,application,protect);
                break;
            }
            case Operation::Finish: {
                Time end=0;
                transfer(reader,end);
                reader.finish();
                ok=plant->finish_work_frame(end);
                break;
            }
            case Operation::Commit:
                reader.finish();
                if(ledger && !pending && !committed_frame && !initial_commit) {
                    // Its initial observation has no preceding physics interval.
                    initial_commit=true;
                    ok=true;
                    break;
                }
                if(ledger) {
                    if(!pending || plant->electrical_time()!=pending->receipt.work.end)
                        throw std::runtime_error("uncompleted plant commit");
                    pending->after=plant->applied_coils();
                    pending->audit=plant->audit();
                    // Test-only power-loss boundary: no destructor or ACK.
                    if(pending->receipt.ticket==crash_ticket)::_exit(79);
                    ledger->commit(*pending);
                    committed_frame=pending->receipt.work.frame;
                }
                plant->commit_work_frame();
                if(ledger) {
                    ledger->acknowledge(*pending);
                    pending.reset();
                }
                ok=true;
                break;
            case Operation::Abort:
                reader.finish();
                if(ledger)plant->rollback_pending_work();
                else plant->abort_work_frame();
                ok=true;
                break;
            default: throw std::runtime_error("unknown plant operation");
            }
            const auto computed=trace.stamp();
            State state{ok,plant->last_success(),plant->electrical_time(),plant->electrical_acquisition(),
                plant->applied_coil_source(),plant->applied_coils(),plant->audit(),plant->sensors()};
            Encoder response;
            transfer(response,sequence);
            transfer(response,state);
            channel.send(response.bytes);
            trace.record(sequence,op,begin,computed);
            if(!ok)throw std::runtime_error(plant->error());
        }
    } catch(...) {
        terminal_settlement();
        throw;
    }
    terminal_settlement();
}
// Offline energy reconstruction. No actuator output, CARLA advance or new session.
void audit_latched_plant(const char* directory,std::ostream& output) {
    const WorkLedger ledger(directory);
    const auto frames=ledger.receipts();
    std::unique_ptr<ActuatorElectrical> plant;
    power::CoilCommand coils{};
    std::size_t commits=0;
    for(auto frame:frames) {
        const auto receipt=ledger.receipt(frame);
        if(!plant)plant=std::make_unique<ActuatorElectrical>(
            receipt.work.begin,42,PlantExecution::CoupledLatchedWork);
        auto entry=ledger.committed(frame);
        if(!entry && frame!=frames.back())throw std::runtime_error("durable EV commit gap");
        if(entry && encode(entry->before)!=encode(coils))
            throw std::runtime_error("durable EV coil boundary mismatch");
        if(!plant->settle_latched_work(receipt.work,coils))
            throw std::runtime_error("durable EV work replay rejected");
        if(entry) {
            // Live and replay audit metadata can cover different final sub-intervals.
            // Compare cumulative energy and SOC, with unchanged summation tolerance.
            const auto compare=[](double a,double b){return std::abs(a-b)<=1e-12*(1+std::abs(b));};
            auto saved=entry->audit;
            const auto actual=plant->audit();
            if(!compare(saved.total_mechanical_j,actual.total_mechanical_j) ||
               !compare(saved.soc,actual.soc) || !compare(saved.balance_j,actual.balance_j) ||
               !compare(saved.motor_loss_j,actual.motor_loss_j) || !compare(saved.auxiliary_j,actual.auxiliary_j) ||
               !compare(saved.ohmic_j,actual.ohmic_j) || !compare(saved.capacitor_delta_j,actual.capacitor_delta_j) ||
               !compare(saved.circuit_loss_j,actual.circuit_loss_j) || !compare(saved.chemical_j,actual.chemical_j))
                throw std::runtime_error("durable EV energy or SOC diverged at frame "+std::to_string(frame));
            coils=entry->after;
        } else {
            entry=LedgerEntry{receipt,coils,coils,plant->audit()};
            ledger.commit(*entry);
        }
        ledger.acknowledge(*entry);
        ++commits;
    }
    const bool unresolved=ledger.unresolved();
    output<<"{\"receipts\":"<<frames.size()<<",\"commits\":"<<commits
          <<",\"unresolved_advance\":"<<(unresolved?"true":"false")<<"}\n";
    if(unresolved)throw std::runtime_error("CARLA advance has no verified solver receipt");
}
} // namespace stratadrive::m7_external
