#pragma once
#include "m4_execution_watch.hpp"
#include "../../interfaces/common/async_evidence.hpp"
#include "../../tools/carla/m7_nodrive/ordered_spool.hpp"
#include <atomic>
#include <cstring>
#include <cstdlib>
#include <algorithm>
#include <filesystem>
#include <fstream>

namespace stratadrive::simulation {
// Slot numbers and original wake targets never wrap. Only completed timestamps
// wrap in memory. A timestamp outside the requested slot cannot satisfy it.
inline constexpr std::uint64_t native_period=2000000, native_deadline=4000000;
inline bool streaming_watch(){return runtime::carla_streaming_enabled();}
enum class OwnerStartWindow { Period, UntilDeadline };
struct RollingJobs {
    evidence::OrderedSpool spool;
    std::array<std::atomic<std::uint64_t>,256> finished{};
    const std::uint64_t origin,stop;
    const std::size_t role;
    std::size_t next=0,inspected=0,written=0;
    M4ExecutionRow current{};
    RollingJobs(const std::string& path,std::uint64_t enable,std::uint64_t until,std::size_t owner):
        spool(path,0644,sizeof(M4ExecutionRow)),origin(enable),stop(until),role(owner) {
        for(auto& t:finished)t=0;
        if(!spool.ok())throw std::runtime_error("open rolling watchdog evidence");
    }
    std::uint64_t next_wake(std::uint64_t now,std::uint64_t poll,
                            OwnerStartWindow window=OwnerStartWindow::Period) const {
        const auto due=origin+next*native_period;
        // This absolute release was scheduled at INIT. If a preceding IO
        // turn finishes within its window, run a separate body immediately.
        // Once that window is gone, leave the absent slot for the monitor.
        const auto budget = window == OwnerStartWindow::UntilDeadline ? native_deadline : native_period;
        if(due<stop && now<due+budget)return std::min(due,poll);
        return poll;
    }
    std::optional<std::size_t> begin(std::uint64_t now,std::uint64_t requested) {
        if(!requested || requested>now)throw std::invalid_argument("invalid native wake target");
        if(requested<origin || requested>=stop)return {};
        auto slot=static_cast<std::size_t>((requested-origin)/native_period);
        if(slot<next)return {};
        next=slot+1;
        const auto release=origin+slot*native_period;
        current={role,slot,release,release+native_deadline,now,0,0,0,requested};
        return slot;
    }
    void finish(std::optional<std::size_t> slot,std::uint64_t now,std::uint64_t cpu) {
        if(!slot)return;
        current.end_ns=now;current.cpu_ns=cpu;
        finished[*slot%finished.size()].store(now,std::memory_order_release);
        if(spool.append(&current,sizeof current))++written;
    }
    std::uint64_t miss(std::uint64_t now) {
        for(;;) {
            const auto release=origin+inspected*native_period;
            if(release>=stop || release+native_deadline>now)return 0;
            const auto completed=finished[inspected%finished.size()].load(std::memory_order_acquire);
            ++inspected;
            if(completed<release || completed>release+native_deadline)return release+native_deadline;
        }
    }
    void export_rows(std::ostream& out,std::uint64_t quiesced,std::uint64_t fault_deadline,std::uint64_t fault_stamp) {
        if(!spool.finish())throw std::runtime_error("rolling watchdog disk drain");
        std::size_t next_row=0;
        M4ExecutionRow row{};
        const auto read=[&]{
            if(next_row==written)return false;
            std::string bytes;
            if(!spool.read(next_row++,bytes) || bytes.size()!=sizeof row)throw std::runtime_error("rolling watchdog row");
            std::memcpy(&row,bytes.data(),sizeof row);return true;
        };
        bool have=read();
        for(std::size_t slot=0;origin+slot*native_period<std::min(stop,quiesced);++slot) {
            auto release=origin+slot*native_period;
            M4ExecutionRow r{role,slot,release,release+native_deadline};
            if(have && row.slot==slot){r=row;have=read();}
            out<<role<<','<<slot<<','<<release<<','<<r.deadline_ns<<','<<r.start_ns<<','<<r.end_ns<<','<<r.cpu_ns<<','
               <<(r.deadline_ns==fault_deadline?fault_stamp:0)<<','<<r.requested_wake_ns<<'\n';
        }
        if(have || !out)throw std::runtime_error("rolling watchdog export");
    }
};
}
