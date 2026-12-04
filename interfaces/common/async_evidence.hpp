#pragma once
#include <array>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <functional>
#include <memory>
#include <pthread.h>
#include <thread>
#include <utility>

namespace stratadrive::runtime {
inline bool carla_streaming_enabled() {
    const auto* value=std::getenv("STRATADRIVE_CARLA_STREAM");
    return value && std::strcmp(value,"1")==0;
}
// Bounded multi-producer evidence lane. Reservation order is the file order.
// Producers never wait for slow formatting or a descheduled earlier producer.
template<class Row, std::size_t Capacity=1024> class AsyncEvidence {
    struct Slot {Row row{};std::atomic<bool> ready{false};};
    std::unique_ptr<Slot[]> slots_{new Slot[Capacity]};
    std::atomic<std::uint64_t> claimed_{0}, consumed_{0};
    std::atomic<std::size_t> peak_{0};
    std::atomic<bool> stopping_{false},failed_{false};
    std::function<void(const Row&)> write_;
    std::thread worker_;
    void consume() {
        try {
            sched_param policy{};
            if(pthread_setschedparam(pthread_self(),SCHED_OTHER,&policy)){failed_=true;return;}
            std::uint64_t read=0;
            for(;;) {
                const bool close=stopping_.load();
                while(read<claimed_.load(std::memory_order_acquire)) {
                    auto& slot=slots_[read%Capacity];
                    if(!slot.ready.load(std::memory_order_acquire))break;
                    write_(slot.row);
                    slot.ready.store(false,std::memory_order_release);
                    consumed_.store(++read,std::memory_order_release);
                }
                if(close && read==claimed_.load())return;
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        }catch(...){failed_=true;}
    }
public:
    explicit AsyncEvidence(std::function<void(const Row&)> write):write_(std::move(write)),worker_([this]{consume();}){}
    bool append(Row row) {
        auto write=claimed_.load(std::memory_order_relaxed);
        for(;;) {
            const auto read=consumed_.load(std::memory_order_acquire);
            // A producer can be preempted after loading the reservation cursor.
            // Another producer and the writer can advance past that old cursor.
            if(write<read){write=claimed_.load(std::memory_order_relaxed);continue;}
            if(failed_ || stopping_ || write-read>=Capacity){failed_=true;return false;}
            const auto depth=write-read+1;
            if(!claimed_.compare_exchange_weak(write,write+1,std::memory_order_relaxed))continue;
            auto peak=peak_.load(std::memory_order_relaxed);
            while(depth>peak && !peak_.compare_exchange_weak(peak,depth,std::memory_order_relaxed)){}
            break;
        }
        auto& slot=slots_[write%Capacity];
        slot.row=std::move(row);
        slot.ready.store(true,std::memory_order_release);
        return true;
    }
    bool finish() {
        stopping_=true;
        if(worker_.joinable())worker_.join();
        return !failed_ && claimed_==consumed_.load();
    }
    std::size_t peak() const{return peak_.load();}
    bool failed() const{return failed_.load();}
    ~AsyncEvidence(){finish();}
};
}
