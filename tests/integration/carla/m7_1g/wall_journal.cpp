#include "wall_journal.hpp"
#include <algorithm>
#include <array>
#include <fstream>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <fcntl.h>
#include <filesystem>
#include <mutex>
#include <sched.h>
#include <sqlite3.h>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <unistd.h>
#include <vector>

namespace stratadrive::m12 {
namespace {
void check(int rc, sqlite3 *db) {
    if (rc != SQLITE_OK)
        throw std::runtime_error(db ? sqlite3_errmsg(db) : "SQLite open failure");
}
void exec(sqlite3 *db, const char *sql) { check(sqlite3_exec(db, sql, nullptr, nullptr, nullptr), db); }
struct Stmt {
    sqlite3 *db;
    sqlite3_stmt *s = nullptr;
    Stmt(sqlite3 *db, const char *sql) : db(db) { check(sqlite3_prepare_v2(db, sql, -1, &s, nullptr), db); }
    ~Stmt() { sqlite3_finalize(s); }
    void integer(int i, std::uint64_t v) { check(sqlite3_bind_int64(s, i, v), db); }
    void step() {
        if (sqlite3_step(s) != SQLITE_DONE)
            throw std::runtime_error(sqlite3_errmsg(db));
        check(sqlite3_reset(s), db);
    }
};
void sync_parent(const std::string &path) {
    const auto parent = std::filesystem::absolute(path).parent_path();
    int fd = open(parent.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0)
        throw std::runtime_error("journal parent open");
    const auto rc = fsync(fd);
    close(fd);
    if (rc < 0)
        throw std::runtime_error("journal parent sync");
}
struct Entry {
    m7_native::SharedReceipt receipt{};
    m7_native::WallApplied applied{};
    std::uint64_t queued_ns = 0;
    bool settlement = false;
    std::array<double, 9> energy{};
};
} // namespace
struct WallJournal::Impl {
    static constexpr std::size_t reference_entries = 64;
    static constexpr std::size_t operating_entries = 256;
    static constexpr std::uint64_t operating_batch_ns = 20'000'000;
    sqlite3 *db = nullptr;
    const std::uint64_t batch_ns;
    std::vector<Entry> queue;
    std::atomic<std::uint64_t> head{0}, tail{0}, committed{0};
    std::atomic<bool> stopping{false}, failed{false};
    std::thread writer;
    std::exception_ptr error;
    std::uint64_t last_frame = 0, last_end = 0;
    bool unresolved = false, producer_failed = false;
    const std::string stats_path;
    std::uint64_t highwater=0, batches=0, max_pickup_ns=0, max_commit_ns=0, cpu_at_max_commit_ns=0;
    static std::uint64_t batch_window() {
        const char* profile = std::getenv("STRATADRIVE_M13_OPERATING");
        return profile && std::string_view(profile) == "1" ? operating_batch_ns : 0;
    }
    static std::uint64_t stamp(clockid_t clock) {
        timespec t{};
        if(clock_gettime(clock,&t))throw std::runtime_error("journal clock");
        return std::uint64_t(t.tv_sec)*1000000000+t.tv_nsec;
    }
    void write_stats() const {
        if(stats_path.empty())return;
        std::ofstream stats(stats_path);
        stats<<"{\"queue_capacity\":"<<queue.size()<<",\"batch_window_ns\":"<<batch_ns
             <<",\"highwater\":"<<highwater<<",\"batches\":"<<batches
             <<",\"max_pickup_ns\":"<<max_pickup_ns<<",\"max_commit_ns\":"<<max_commit_ns
             <<",\"writer_cpu_at_max_commit_ns\":"<<cpu_at_max_commit_ns<<",\"entries_offered\":"<<head.load()
             <<",\"entries_committed\":"<<tail.load()<<"}\n";
        stats.close();
        if(!stats)throw std::runtime_error("journal writer evidence");
    }
    Impl(const std::string &path, const m7_native::WallBridge &b)
        : batch_ns(batch_window()), queue(batch_ns ? operating_entries : reference_entries),
          stats_path(std::getenv("STRATADRIVE_CARLA_STREAM") ? path+".writer.json" : "") {
        const int fd = open(path.c_str(), O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd < 0)
            throw std::runtime_error("wall journal requires a new output file");
        close(fd);
        try {
            check(sqlite3_open_v2(path.c_str(), &db, SQLITE_OPEN_READWRITE, nullptr), db);
            exec(db, "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON;"
                     "BEGIN IMMEDIATE; CREATE TABLE session(run TEXT PRIMARY KEY,session INTEGER,actor "
                     "INTEGER,generation INTEGER,step INTEGER,abi INTEGER,drained INTEGER DEFAULT 0);"
                     "CREATE TABLE receipt(frame INTEGER PRIMARY KEY,begin INTEGER NOT NULL,end INTEGER NOT "
                     "NULL,applied INTEGER,acquired INTEGER,acquired_end INTEGER,oldest INTEGER,coil_source "
                     "INTEGER,coils INTEGER,sleeping INTEGER,torque REAL,dt REAL,wheel_begin REAL,omega "
                     "BLOB,means BLOB,ticket INTEGER NOT NULL UNIQUE,application INTEGER,expiry "
                     "INTEGER,angle REAL,pressure REAL,proof BLOB NOT NULL);"
                     "CREATE TABLE settlement(frame INTEGER PRIMARY KEY REFERENCES receipt,end INTEGER NOT "
                     "NULL,total REAL,balance REAL,soc REAL,chemical REAL,motor_loss REAL,auxiliary "
                     "REAL,ohmic REAL,capacitor REAL,circuit REAL);");
            Stmt session(db,
                         "INSERT INTO session(run,session,actor,generation,step,abi) VALUES(?,?,?,?,?,?)");
            check(sqlite3_bind_text(session.s, 1, b.run, -1, SQLITE_TRANSIENT), db);
            session.integer(2, b.session);
            session.integer(3, b.actor);
            session.integer(4, b.generation);
            session.integer(5, b.model_step);
            session.integer(6, b.abi);
            session.step();
            exec(db, "COMMIT");
            sync_parent(path);
            writer = std::thread([this] { run(); });
        } catch (...) {
            sqlite3_close(db);
            throw;
        }
    }
    ~Impl() {
        stopping = true;
        if (writer.joinable())
            writer.join();
        sqlite3_close(db);
    }
    void push(const Entry &e) {
        const auto w = head.load(std::memory_order_relaxed);
        const auto pending=w-tail.load(std::memory_order_acquire);
        if (failed.load()) throw std::runtime_error("wall journal writer failed");
        if (pending >= queue.size()) throw std::runtime_error("wall journal queue full");
        queue[w % queue.size()] = e;
        highwater=std::max(highwater,pending+1);
        if(batch_ns || !stats_path.empty())queue[w % queue.size()].queued_ns=stamp(CLOCK_MONOTONIC);
        head.store(w + 1, std::memory_order_release);
    }
    void run() noexcept {
        try {
            pthread_setname_np(pthread_self(),"sd_wal_writer");
            sched_param policy{};
            if (pthread_setschedparam(pthread_self(), SCHED_OTHER, &policy))
                throw std::runtime_error("wall journal writer policy");
            Stmt receipt(db, "INSERT INTO receipt VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)");
            Stmt settle(db, "INSERT INTO settlement VALUES(?,?,?,?,?,?,?,?,?,?,?)");
            for (;;) {
                auto r = tail.load(std::memory_order_relaxed);
                const auto done = stopping.load();
                std::uint64_t settled_frame = 0;
                auto stop = head.load(std::memory_order_acquire);
                if (r == stop) {
                    if (done)
                        break;
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
                    continue;
                }
                // EV updates are already visible to the Plant. Group only the
                // durable writes, keeping the earliest entry's wait bounded.
                if (batch_ns && !done && stop-r < queue.size()/2) {
                    const auto age = stamp(CLOCK_MONOTONIC)-queue[r%queue.size()].queued_ns;
                    if (age < batch_ns) std::this_thread::sleep_for(std::chrono::nanoseconds(batch_ns-age));
                    stop = head.load(std::memory_order_acquire);
                }
                if(!stats_path.empty())max_pickup_ns=std::max(max_pickup_ns,stamp(CLOCK_MONOTONIC)-queue[r%queue.size()].queued_ns);
                exec(db, "BEGIN IMMEDIATE");
                for (; r < stop; ++r) {
                    const auto &e = queue[r % queue.size()];
                    const auto &v = e.receipt;
                    if (e.settlement) {
                        settle.integer(1, v.frame);
                        settle.integer(2, v.end);
                        for (unsigned j = 0; j < e.energy.size(); ++j)
                            check(sqlite3_bind_double(settle.s, 3 + j, e.energy[j]), db);
                        settle.step();
                        settled_frame = v.frame;
                    } else {
                        int j = 1;
                        for (auto value : {v.frame, v.begin, v.end, v.applied, v.acquired_begin,
                                           v.acquired_end, v.oldest, v.coil_source, v.coils, v.sleeping})
                            receipt.integer(j++, value);
                        for (auto value : {v.torque, v.dt, v.wheel_begin})
                            check(sqlite3_bind_double(receipt.s, j++, value), db);
                        check(sqlite3_bind_blob(receipt.s, 14, v.omega, sizeof(v.omega), SQLITE_TRANSIENT),
                              db);
                        check(sqlite3_bind_blob(receipt.s, 15, v.means, sizeof(v.means), SQLITE_TRANSIENT),
                              db);
                        receipt.integer(16, e.applied.ticket);
                        receipt.integer(17, e.applied.application);
                        receipt.integer(18, e.applied.expiry);
                        check(sqlite3_bind_double(receipt.s, 19, e.applied.angle), db);
                        check(sqlite3_bind_double(receipt.s, 20, e.applied.pressure), db);
                        check(sqlite3_bind_blob(receipt.s, 21, &e.applied.proof, sizeof(e.applied.proof),
                                                SQLITE_TRANSIENT),
                              db);
                        receipt.step();
                    }
                }
                const auto start=stats_path.empty()?0:stamp(CLOCK_MONOTONIC);
                const auto cpu=start?stamp(CLOCK_THREAD_CPUTIME_ID):0;
                exec(db, "COMMIT");
                if(start) {
                    ++batches;
                    const auto elapsed=stamp(CLOCK_MONOTONIC)-start;
                    if(elapsed>max_commit_ns) {
                        max_commit_ns=elapsed;
                        cpu_at_max_commit_ns=stamp(CLOCK_THREAD_CPUTIME_ID)-cpu;
                    }
                }
                if (settled_frame) committed.store(settled_frame, std::memory_order_release);
                tail.store(r, std::memory_order_release);
            }
        } catch (...) {
            error = std::current_exception();
            failed = true;
        }
    }
};
WallJournal::WallJournal(const std::string &path, const m7_native::WallBridge &b)
    : impl_(std::make_unique<Impl>(path, b)) {}
WallJournal::~WallJournal() = default;
void WallJournal::observe(const m7_native::SharedReceipt *receipt, const m7_native::WallApplied *applied,
                          const m7_native::SharedProof &state) try {
    auto &w = *impl_;
    if (w.failed.load())
        throw std::runtime_error("wall journal writer failed");
    if (receipt) {
        if (!applied || applied->frame != receipt->frame || !applied->ticket || w.unresolved ||
            (w.last_frame && (receipt->frame != w.last_frame + 1 || receipt->begin != w.last_end)))
            throw std::runtime_error("wall journal receipt discontinuity");
        Entry entry;
        entry.receipt = *receipt;
        entry.applied = *applied;
        w.push(entry);
        w.last_frame = receipt->frame;
        w.last_end = receipt->end;
        w.unresolved = true;
    }
    if (w.unresolved && state.energy_end == w.last_end) {
        Entry entry;
        entry.settlement = true;
        entry.receipt.frame = w.last_frame;
        entry.receipt.end = w.last_end;
        entry.energy = {state.total_mechanical, state.balance,   state.soc,   state.chemical,
                        state.motor_loss,       state.auxiliary, state.ohmic, state.capacitor,
                        state.circuit};
        for (auto v : entry.energy)
            if (!std::isfinite(v))
                throw std::runtime_error("invalid EV settlement");
        w.push(entry);
        w.unresolved = false;
    }
} catch (...) {
    impl_->producer_failed = true;
    throw;
}
std::uint64_t WallJournal::durable_frame() const {
    return impl_->committed.load(std::memory_order_acquire);
}
void WallJournal::finish() {
    auto &w = *impl_;
    w.stopping = true;
    w.writer.join();
    w.write_stats();
    if (w.error)
        std::rethrow_exception(w.error);
    if (w.producer_failed)
        throw std::runtime_error("wall journal producer stopped before drain");
    if (w.unresolved)
        throw std::runtime_error("wall journal has unsettled receipt");
    exec(w.db, "UPDATE session SET drained=1");
}
} // namespace stratadrive::m12
