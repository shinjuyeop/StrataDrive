#pragma once
#include "plant_wire.hpp"
#include "../../interfaces/common/async_evidence.hpp"
#include "owner_wire.hpp"
#include <array>
#include <atomic>
#include <chrono>
#include <cstring>
#include <fstream>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

namespace stratadrive::m12 {
using namespace simulation::plant_wire;
using Bytes = std::vector<std::uint8_t>;
using Time = std::uint64_t;
inline Time now() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               std::chrono::steady_clock::now().time_since_epoch())
        .count();
}
inline void demand(bool ok, const char *why) {
    if (!ok)
        throw std::runtime_error(why);
}
inline sockaddr_un address(const std::string &path) {
    sockaddr_un a{};
    a.sun_family = AF_UNIX;
    demand(path.size() < sizeof(a.sun_path), "Plant socket path too long");
    std::memcpy(a.sun_path, path.c_str(), path.size() + 1);
    return a;
}
constexpr Time protocol = 0x4d313257414c4c01ULL;
enum Kind : Time { Ping = 1, Pong, Actual, Outputs, End, EndAck, ClockObservation };

struct PlantSocketTiming {
    struct Owner {
        Time wait_begin = 0, requested = 0, resumed = 0, entered = 0;
        int wait_result = 0;
    };
    struct Row {
        char direction;
        Time kind, sequence, size, first, io_begin, io_end, complete, last_empty, attempts;
        Owner owner;
    };
    std::vector<Row> rows;
    Time omitted = 0;
    Owner owner;
    Time recv_begin = 0, recv_end = 0, last_empty = 0;
    Time send_begin = 0, first_send_call = 0, send_attempts = 0;

    PlantSocketTiming() { rows.reserve(131072); }

    void add(char direction, std::span<const std::uint8_t> body, Time first,
             Time io_begin, Time io_end, Time complete, Time attempts) {
        if (body.size() < 24 || body[15] < Actual || body[15] > Outputs)
            return;
        Decoder d{body};
        Time magic, kind, sequence;
        d.integer(magic);
        d.integer(kind);
        d.integer(sequence);
        if (magic != protocol || (kind != Actual && kind != Outputs))
            return;
        if (rows.size() == rows.capacity()) {
            ++omitted;
            return;
        }
        rows.push_back({direction, kind, sequence, body.size(), first, io_begin, io_end, complete,
                        direction == 'R' ? last_empty : 0, attempts, owner});
    }

    void write(const std::string &path) const {
        std::ofstream file(path);
        file << "direction,kind,sequence,size,first_ns,io_begin_ns,io_end_ns,complete_ns,last_empty_ns,attempts,"
                "wait_begin_ns,requested_ns,resumed_ns,entered_ns,wait_result\n";
        for (const auto &r : rows) {
            const auto &o = r.owner;
            file << r.direction << ',' << r.kind << ',' << r.sequence << ',' << r.size << ',' << r.first << ','
                 << r.io_begin << ',' << r.io_end << ',' << r.complete << ',' << r.last_empty << ','
                 << r.attempts << ',' << o.wait_begin << ',' << o.requested << ',' << o.resumed << ','
                 << o.entered << ',' << o.wait_result << '\n';
        }
        file << "omitted," << omitted << '\n';
        file.close();
        demand(bool(file), "write Plant socket timing");
    }
};

// One outstanding partial write and a bounded receive buffer. A stalled SSH
// stream stops the run. An ECU or physics tick never waits for its response.
class Stream {
    int fd_;
    Bytes pending_, input_;
    std::size_t sent_ = 0;
    std::unique_ptr<PlantSocketTiming> timing_;

  public:
    explicit Stream(int fd) : fd_(fd) {
        if (const char *value = std::getenv("STRATADRIVE_M12_PLANT_SOCKET_TIMING"); value && std::strcmp(value, "1") == 0)
            timing_ = std::make_unique<PlantSocketTiming>();
    }
    Stream(const Stream &) = delete;
    ~Stream() { close(fd_); }
    bool timing_enabled() const { return bool(timing_); }
    void owner_wait(Time begin, Time requested, Time resumed, int result = 0) {
        if (timing_)
            timing_->owner = {begin, requested, resumed, 0, result};
    }
    void owner_entered() {
        if (timing_)
            timing_->owner.entered = now();
    }
    void write_timing(const std::string &path) const {
        if (timing_)
            timing_->write(path);
    }
    bool flushed() const { return pending_.empty(); }
    void flush() {
        if (pending_.empty())
            return;
        if (timing_) {
            if (!timing_->send_attempts)
                timing_->first_send_call = now();
            ++timing_->send_attempts;
        }
        auto n = send(fd_, pending_.data() + sent_, pending_.size() - sent_, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
            return;
        demand(n > 0, "Plant stream write");
        sent_ += n;
        if (sent_ == pending_.size()) {
            if (timing_) {
                const auto end = now();
                timing_->add('S', std::span{pending_}.subspan(2), timing_->send_begin,
                             timing_->first_send_call, end, end, timing_->send_attempts);
            }
            pending_.clear();
            sent_ = 0;
        }
    }
    void send_record(const Encoder &e) {
        const auto begin = timing_ ? now() : 0;
        flush();
        demand(pending_.empty() && !e.bytes.empty() && e.bytes.size() <= 16384, "Plant send capacity");
        if (timing_) {
            timing_->send_begin = begin;
            timing_->send_attempts = 0;
        }
        pending_ = {static_cast<uint8_t>(e.bytes.size() >> 8), static_cast<uint8_t>(e.bytes.size())};
        pending_.insert(pending_.end(), e.bytes.begin(), e.bytes.end());
        flush();
    }
    std::optional<Bytes> receive() {
        const auto begin = timing_ ? now() : 0;
        auto complete = [&]() -> std::optional<Bytes> {
            if (input_.size() < 2)
                return {};
            const size_t size = (unsigned(input_[0]) << 8) | input_[1];
            demand(size && size <= 16384, "Plant record length");
            if (input_.size() < size + 2)
                return {};
            Bytes body(input_.begin() + 2, input_.begin() + 2 + size);
            input_.erase(input_.begin(), input_.begin() + 2 + size);
            if (timing_)
                timing_->add('R', body, begin, timing_->recv_begin, timing_->recv_end, now(), 0);
            return body;
        };
        if (auto b = complete())
            return b;
        std::array<uint8_t, 16386> buffer;
        const auto call = timing_ ? now() : 0;
        auto n = recv(fd_, buffer.data(), buffer.size(), MSG_DONTWAIT);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
            if (timing_ && errno != EINTR)
                timing_->last_empty = call;
            return {};
        }
        demand(n > 0, "Plant peer closed");
        if (timing_) {
            timing_->recv_end = now();
            timing_->recv_begin = call;
        }
        input_.insert(input_.end(), buffer.begin(), buffer.begin() + n);
        return complete();
    }
};
class WireLog {
    std::ofstream file_;
    using Row=std::pair<Time,Bytes>;
    std::vector<Row> rows_;
    std::string stats_path_;
    Time records_=0, bytes_=0, first_=0, last_=0, max_pickup_=0, max_write_=0;
    Time slow_write_begin_=0, slow_pickup_begin_=0, prior_write_end_=0;
    Time refusal_interval_start_=0, refusal_interval_end_=0;
    const char* refusal_phase_="unobserved";
    std::atomic<Time> first_refusal_{0};
    std::unique_ptr<runtime::AsyncEvidence<Row,512>> stream_;
    void write(const Row& row) {
        const auto& [t,b]=row;
        const uint64_t n=b.size();
        file_.write(reinterpret_cast<const char*>(&t),8);
        file_.write(reinterpret_cast<const char*>(&n),8);
        file_.write(reinterpret_cast<const char*>(b.data()),n);
    }

  public:
    explicit WireLog(const std::string &path) : file_(path, std::ios::binary) {
        demand(bool(file_), "open Plant evidence");
        if(runtime::carla_streaming_enabled()) {
            const auto mode=std::getenv("STRATADRIVE_M12_RECORDING");
            const auto timings=std::getenv("STRATADRIVE_M12_WIRE_TIMING");
            if((mode && std::strcmp(mode,"debug")==0) || (timings && std::strcmp(timings,"1")==0)) {
                stats_path_=path+".writer.json";
                stream_=std::make_unique<runtime::AsyncEvidence<Row,512>>([this](const Row& row){
                    if(!records_)pthread_setname_np(pthread_self(),"m12-wire-write");
                    const auto begin=now();
                    write(row);
                    const auto end=now();
                    if(end-begin>max_write_) {max_write_=end-begin;slow_write_begin_=begin;}
                    if(begin-row.first>max_pickup_) {max_pickup_=begin-row.first;slow_pickup_begin_=row.first;}
                    const auto refusal=first_refusal_.load();
                    if(refusal && prior_write_end_<=refusal && refusal<end) {
                        const bool writing=begin<=refusal;
                        refusal_phase_=writing?"inside_write":"between_writes";
                        refusal_interval_start_=writing?begin:prior_write_end_;
                        refusal_interval_end_=writing?end:begin;
                    }
                    prior_write_end_=end;
                    if(!records_)first_=row.first;
                    last_=row.first;
                    ++records_;
                    bytes_+=16+row.second.size();
                });
            } else {
                stream_=std::make_unique<runtime::AsyncEvidence<Row,512>>([this](const Row& row){write(row);});
            }
        }
        else rows_.reserve(50000);
    }
    void add(const Bytes &bytes) {
        if(stream_) {
            if(!stream_->append({now(),bytes})) {
                if(!stats_path_.empty()) {
                    Time unset=0;
                    first_refusal_.compare_exchange_strong(unset,now());
                }
                throw std::runtime_error("Plant wire writer full");
            }
            return;
        }
        demand(rows_.size() < rows_.capacity(), "bounded Plant evidence");
        rows_.emplace_back(now(), bytes);
    }
    void finish() {
        const bool drained=!stream_ || stream_->finish();
        for(const auto& row:rows_)write(row);
        rows_.clear();
        file_.flush();
        if(!stats_path_.empty()) {
            std::ofstream stats(stats_path_);
            stats<<"{\"records_formatted\":"<<records_<<",\"bytes_formatted\":"<<bytes_
                 <<",\"first_enqueue_ns\":"<<first_<<",\"last_enqueue_ns\":"<<last_
                 <<",\"queue_capacity\":512,\"highwater\":"<<stream_->peak()
                 <<",\"max_pickup_ns\":"<<max_pickup_<<",\"max_write_ns\":"<<max_write_
                 <<",\"max_write_begin_ns\":"<<slow_write_begin_<<",\"max_pickup_enqueue_ns\":"<<slow_pickup_begin_
                 <<",\"first_refusal_ns\":"<<first_refusal_.load()<<",\"refusal_phase\":\""<<refusal_phase_
                 <<"\",\"refusal_interval_start_ns\":"<<refusal_interval_start_
                 <<",\"refusal_interval_end_ns\":"<<refusal_interval_end_
                 <<",\"drained\":"<<(drained && file_?"true":"false")<<"}\n";
            stats.close();
            stats_path_.clear();  // Explicit finish and destructor can both run.
        }
        demand(drained,"Plant wire drain");
        demand(bool(file_), "write Plant evidence");
    }
    ~WireLog() {
        try {
            finish();
        } catch (...) {
        }
    }
};
struct Header {
    Time magic = protocol, kind = 0, sequence = 0, session = 0, actor = 0, generation = 0, application = 0;
    std::array<uint8_t, 36> run{};
};
template <class IO> void header(IO &io, Header &h) {
    for (auto p : {&h.magic, &h.kind, &h.sequence, &h.session, &h.actor, &h.generation, &h.application})
        io.integer(*p);
    transfer(io, h.run);
}
inline bool same_scope(const Header &a, const Header &b) {
    return b.magic == protocol && a.run == b.run && a.session == b.session && a.actor == b.actor &&
           a.generation == b.generation && a.application == b.application;
}
inline Time project(Time t, std::int64_t offset) {
    if (!t)
        return 0;
    demand(t <= INT64_MAX && offset != INT64_MIN &&
               (offset >= 0 ? t <= Time(INT64_MAX - offset) : t > Time(-offset)),
           "Plant clock range");
    return static_cast<Time>(static_cast<int64_t>(t) + offset);
}
template<class Map> void map_sensors(simulation::OwnerSensors &s, Map map) {
    auto stamp = [&](Time &t) { if(t) t=map(t); };
    auto measure = [&](auto &m) {
        if (m) {
            stamp(m->identity.source_time_ns);
            stamp(m->input_time_ns);
        }
    };
    stamp(s.source_ns);
    if (s.angle)
        stamp(s.angle->source_time_ns);
    if (s.pressure)
        stamp(s.pressure->source_time_ns);
    if (s.torque)
        stamp(s.torque->source_time_ns);
    measure(s.drive.wheel_speed);
    measure(s.drive.hv);
    measure(s.power);
    stamp(s.battery.batch.source_time_ns);
    measure(s.battery.soc);
    measure(s.battery.electrical);
    measure(s.battery.temperature);
    measure(s.battery.cell_voltage);
    measure(s.battery.cell_temperature);
}
inline void project_sensors(simulation::OwnerSensors &s, int64_t offset) {
    map_sensors(s,[&](Time t){return project(t,offset);});
}
using OutputsArray = std::array<std::optional<simulation::OwnerActuation>, 5>;
template<class Map> void map_outputs(OutputsArray &outputs, Map map) {
    for (auto &o : outputs)
        if (o) {
            o->source_ns = map(o->source_ns);
            if (o->steering)
                o->steering->issued_time_ns = map(o->steering->issued_time_ns);
            if (o->brake)
                o->brake->issued_time_ns = map(o->brake->issued_time_ns);
            if (o->drive)
                o->drive->issued_time_ns = map(o->drive->issued_time_ns);
        }
}
inline void project_outputs(OutputsArray &outputs, int64_t offset) {
    map_outputs(outputs,[&](Time t){return project(t,offset);});
}
} // namespace stratadrive::m12
