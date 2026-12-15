#pragma once
#include "wall_bridge.hpp"
#include <atomic>
#include <chrono>
#include <mutex>
#include <thread>
#include <vector>

namespace stratadrive::m7_native {

// Host writes once per decoded Outputs, before the latest-value publication can coalesce it.
// No overwrite: lag beyond capacity closes the original independent protection latch.
struct OrderedProofQueue {
    static constexpr unsigned capacity = 256;
    alignas(64) Time written = 0;
    alignas(64) Time consumed = 0;
    Time enabled = 0;
    struct Item { Time sequence; SharedProof proof; };
    Item slots[capacity]{};

    bool publish(const Item* items, unsigned count, const SharedProof& completed) {
        if (!count || !__atomic_load_n(&enabled, __ATOMIC_ACQUIRE)) return true;
        const auto w = __atomic_load_n(&written, __ATOMIC_RELAXED);
        const auto used = w - __atomic_load_n(&consumed, __ATOMIC_ACQUIRE);
        if (count > capacity || used > capacity - count) return false;
        for (unsigned i = 0; i + 1 < count; ++i) slots[(w + i) % capacity] = items[i];
        slots[(w + count - 1) % capacity] = {items[count - 1].sequence, completed};
        // Only expose complete Host publications. Intermediate Outputs still advance the receiver.
        __atomic_store_n(&written, w + count, __ATOMIC_RELEASE);
        return true;
    }
    unsigned available() const {
        return unsigned(__atomic_load_n(&written, __ATOMIC_ACQUIRE) -
                        __atomic_load_n(&consumed, __ATOMIC_RELAXED));
    }
    bool pop(Item& item) {
        const auto r = __atomic_load_n(&consumed, __ATOMIC_RELAXED);
        if (r == __atomic_load_n(&written, __ATOMIC_ACQUIRE)) return false;
        item = slots[r % capacity];
        __atomic_store_n(&consumed, r + 1, __ATOMIC_RELEASE);
        return true;
    }
};
struct OrderedWallBridge {
    static constexpr Time publication_abi = 2;
    ClockWallBridge original{};
    OrderedProofQueue fifo{};
    Time version = publication_abi;
};
inline bool equal_feedback_packet(const SharedPacket& a, const SharedPacket& b) {
    return a.size == b.size && a.size <= sizeof(a.bytes) && std::memcmp(a.bytes, b.bytes, a.size) == 0;
}
inline bool equal_feedback(const SharedProof& a, const SharedProof& b) {
    for (unsigned i = 0; i < 3; ++i)
        if (!equal_feedback_packet(a.actual[i], b.actual[i])) return false;
    return equal_feedback_packet(a.permission, b.permission);
}

struct FeedbackObservation {
    Time at, observed, enable;
    unsigned generation;
    bool normal, accepted;
    SharedPacket actual[3], permission;
    std::string reason;
};

// The receiver and a due physics pump serialize FIFO consumption under gate_mutex.
// World tick, solver, rendering and settlement run outside it.
class OrderedFeedback {
public:
    using Clock = Time(*)();
    std::mutex gate_mutex;
    std::vector<FeedbackObservation> observations;
    const char* failure = nullptr;
    OrderedFeedback(OrderedWallBridge& bridge, Admission& gate, Clock clock)
        : bridge_(bridge), gate_(gate), clock_(clock) {
        observations.reserve(OrderedProofQueue::capacity);
        __atomic_store_n(&bridge_.fifo.enabled, Time(1), __ATOMIC_RELEASE);
        worker_ = std::thread([this] { run(); });
    }
    OrderedFeedback(const OrderedFeedback&) = delete;
    ~OrderedFeedback() {
        __atomic_store_n(&bridge_.fifo.enabled, Time(0), __ATOMIC_RELEASE);
        stop_.store(true);
        if (worker_.joinable()) worker_.join();
    }
    // Called with gate_mutex held. Snapshot once *after* acquiring the lock:
    // the other consumer may already have drained the entire previously seen batch.
    // Never wait for another publication or skip an intermediate receiver update.
    unsigned drain_locked() {
        const unsigned count = bridge_.fifo.available();
        if (!count) return 0;
        if (count > OrderedProofQueue::capacity) { reject("ordered_feedback_cursor"); return 0; }
        OrderedProofQueue::Item item;
        for (unsigned i = 0; i < count; ++i) {
            if (!bridge_.fifo.pop(item)) { reject("ordered_feedback_cursor"); return i; }
            consume(item);
        }
        return count;
    }
    // Called with gate_mutex held. All session and source clocks are rechecked by Admission.
    bool selected(SharedProof& proof) const {
        if (!sequence_ || failure) return false;
        proof = latest_;
        return true;
    }

private:
    OrderedWallBridge& bridge_;
    Admission& gate_;
    Clock clock_;
    std::thread worker_;
    std::atomic<bool> stop_{false};
    Time sequence_ = 0;
    SharedProof latest_{};
    void reject(const char* reason) {
        failure = reason;
        __atomic_store_n(&bridge_.original.route.original.local.original.server_trip, Time(1), __ATOMIC_RELEASE);
    }
    void consume(const OrderedProofQueue::Item& item) {
        const auto& p = item.proof;
        if (failure) return;
        if (item.sequence <= sequence_ || p.observed < latest_.observed) { reject("ordered_feedback_sequence"); return; }
        const bool changed = !equal_feedback(latest_, p);
        sequence_ = item.sequence;
        latest_ = p;
        const auto& binding = bridge_.original.route.original.local.original;
        if (!changed || !gate_.started() || wall_fault(&binding.signal) ||
            __atomic_load_n(&binding.server_trip, __ATOMIC_ACQUIRE)) return;
        if (observations.size() == OrderedProofQueue::capacity) { reject("ordered_feedback_evidence_full"); return; }
        const auto gen = bridge_.original.history.snapshot();
        const Time at = clock_();
        clock_bridge::Range range;
        Input input;
        const char* reason = nullptr;
        if (!restore(p, input) || !restore_remote_stop(input)) reason = "shared_proof_format";
        else if (!bridge_.original.history.bounds(at, gen, range)) reason = "remote_clock_expired";
        else if (!gate_.ingest(input, gate_.received_clock(range.low, range.high, p.observed)))
            reason = gate_.error().c_str();
        observations.push_back({at, p.observed, p.enable, gen, bool(p.normal), !reason,
            {p.actual[0],p.actual[1],p.actual[2]}, p.permission, reason ? reason : ""});
        if (reason) reject(reason);
    }
    void run() {
        while (!stop_.load()) {
            if (bridge_.fifo.available()) {
                std::lock_guard<std::mutex> lock(gate_mutex);
                drain_locked();
            } else {
                std::this_thread::sleep_for(std::chrono::microseconds(100));
            }
        }
    }
};
} // namespace stratadrive::m7_native
