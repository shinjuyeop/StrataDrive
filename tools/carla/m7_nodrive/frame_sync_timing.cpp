// Opt-in timing for the UE4 Linux editor's dynamically imported frame fence.
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

namespace {
using Word = std::uint64_t;
constexpr Word Version = 1;
constexpr Word Capacity = 120000;

struct Stamp {
    Word wall, cpu, voluntary, involuntary;
};
struct Record {
    Stamp begin, end;
    Word allows_frame_lag;
};
struct Trace {
    Word version, count, omitted;
    Record records[Capacity];
};
static_assert(sizeof(Stamp) == 4 * sizeof(Word));
static_assert(sizeof(Record) == 9 * sizeof(Word));

Trace* open_trace() {
    const char* path = std::getenv("STRATADRIVE_M12_FRAME_SYNC_LOG");
    if (!path)
        return nullptr;
    const int fd = open(path, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0 || ftruncate(fd, sizeof(Trace)) != 0)
        std::abort();
    void* mapped = mmap(nullptr, sizeof(Trace), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (mapped == MAP_FAILED)
        std::abort();
    auto* trace = static_cast<Trace*>(mapped);
    trace->version = Version;
    return trace;
}

Stamp stamp() {
    timespec wall{}, cpu{};
    rusage usage{};
    if (clock_gettime(CLOCK_MONOTONIC, &wall) || clock_gettime(CLOCK_THREAD_CPUTIME_ID, &cpu)
        || getrusage(RUSAGE_THREAD, &usage))
        return {};
    return {Word(wall.tv_sec) * 1000000000 + Word(wall.tv_nsec),
            Word(cpu.tv_sec) * 1000000000 + Word(cpu.tv_nsec),
            Word(usage.ru_nvcsw), Word(usage.ru_nivcsw)};
}
}  // namespace

extern "C" void _ZN13FFrameEndSync4SyncEb(void* sync, bool allows_frame_lag) {
    using Sync = void (*)(void*, bool);
    const int before = errno;
    static const auto original = reinterpret_cast<Sync>(dlsym(RTLD_NEXT, "_ZN13FFrameEndSync4SyncEb"));
    if (!original)
        std::abort();
    static Trace* const trace = open_trace();
    if (!trace || syscall(SYS_gettid) != getpid()) {
        errno = before;
        original(sync, allows_frame_lag);
        return;
    }
    const Stamp begin = stamp();
    errno = before;
    original(sync, allows_frame_lag);
    const int after = errno;
    const Stamp end = stamp();
    if (!begin.wall || !end.wall || trace->count == Capacity) {
        ++trace->omitted;
    } else {
        const auto index = trace->count;
        trace->records[index] = {begin, end, allows_frame_lag};
        __atomic_store_n(&trace->count, index + 1, __ATOMIC_RELEASE);
    }
    errno = after;
}
