#include "actuator_electrical.hpp"
#include <bit>
#include <cerrno>
#include <chrono>
#include <limits>
#include <poll.h>
#include <span>
#include <stdexcept>
#include <sys/socket.h>
#include <tuple>
#include <type_traits>
#include <unistd.h>
#include <vector>

namespace stratadrive::m7_external {
namespace {
using Clock = std::chrono::steady_clock;
using Outputs = PlantPort::Outputs;
constexpr std::uint64_t protocol = 0x4d3132504c414e31ULL;
constexpr std::size_t capacity = 8192;
enum class Operation : std::uint8_t { Init=1, Begin, Step, Finish, Commit, Abort };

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
    if constexpr (std::is_same_v<T,Operation>) return unsigned(Operation::Abort)+1;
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

class Channel {
public:
    explicit Channel(int fd):fd_(fd) {
        if(fd_<3)throw std::runtime_error("dedicated plant socket required");
    }
    Channel(const Channel&)=delete;
    Channel& operator=(const Channel&)=delete;
    ~Channel() { close(); }
    void close() noexcept { if(fd_>=0) {::close(fd_);fd_=-1;} }
    void send(std::vector<std::uint8_t>& bytes) {
        auto deadline=Clock::now()+std::chrono::seconds(3);
        std::uint64_t size=bytes.size();
        if(size==0 || size>capacity)throw std::runtime_error("invalid plant send size");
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
        if(size==0 || size>capacity)throw std::runtime_error("invalid plant receive size");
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
};

class RemotePlant final: public PlantPort {
public:
    RemotePlant(int descriptor,Time start,std::uint32_t application):channel_(descriptor) {
        if(!request(Operation::Init,start,application))throw std::runtime_error(error_);
    }
    bool step(Time now,const std::optional<Wheel>& wheel,const Outputs& outputs,std::uint32_t application,bool protect) override {
        return request(Operation::Step,now,wheel,outputs,application,protect);
    }
    const std::optional<simulation::OwnerSensors>& sensors() const override { return state_.sensors; }
    const ElectricalAudit& audit() const override { return state_.audit; }
    bool ok() const override { return state_.ok && error_.empty(); }
    const std::string& error() const override { return error_; }
    Time last_success() const override { return state_.last; }
    bool begin_work_frame(const SolverWork& work) override { return request(Operation::Begin,work); }
    bool finish_work_frame(Time end) override { return request(Operation::Finish,end); }
    void commit_work_frame() override {
        if(!request(Operation::Commit))throw std::runtime_error(error_);
    }
    void abort_work_frame() override {
        if(error_.empty())request(Operation::Abort);
    }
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
            channel_.send(request.bytes);
            auto response=channel_.receive();
            Decoder reader{response};
            std::uint64_t reply=0;
            transfer(reader,reply);
            transfer(reader,state_);
            reader.finish();
            if(reply!=sequence || !state_.ok)throw std::runtime_error("Host plant rejected the transaction");
            return true;
        } catch(const std::exception& e) {
            error_=e.what();
            channel_.close();
            return false;
        }
    }
    Channel channel_;
    State state_{};
    std::uint64_t sequence_=0;
    std::string error_;
};
}

std::unique_ptr<PlantPort> attach_remote_plant(int descriptor,Time start,std::uint32_t application) {
    return std::make_unique<RemotePlant>(descriptor,start,application);
}

void serve_remote_plant(int descriptor) {
    Channel channel(descriptor);
    std::unique_ptr<ActuatorElectrical> plant;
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
            bool ok=false;
            switch(op) {
            case Operation::Init: {
                Time start=0;
                std::uint32_t application=0;
                transfer(reader,start);
                transfer(reader,application);
                reader.finish();
                if(!start || application!=42)throw std::runtime_error("plant INIT identity");
                plant=std::make_unique<ActuatorElectrical>(start,application,true);
                ok=true;
                break;
            }
            case Operation::Begin: {
                SolverWork work{};
                transfer(reader,work);
                reader.finish();
                ok=plant->begin_work_frame(work);
                break;
            }
            case Operation::Step: {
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
                ok=plant->step(now,wheel,outputs,application,protect);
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
                plant->commit_work_frame();
                ok=true;
                break;
            case Operation::Abort:
                reader.finish();
                plant->abort_work_frame();
                ok=true;
                break;
            default: throw std::runtime_error("unknown plant operation");
            }
            State state{ok,plant->last_success(),plant->electrical_time(),plant->electrical_acquisition(),
                plant->applied_coil_source(),plant->applied_coils(),plant->audit(),plant->sensors()};
            Encoder response;
            transfer(response,sequence);
            transfer(response,state);
            channel.send(response.bytes);
            if(!ok)throw std::runtime_error(plant->error());
        }
    } catch(...) {
        if(plant)plant->abort_work_frame();
        throw;
    }
    if(plant)plant->abort_work_frame();
}
} // namespace stratadrive::m7_external
