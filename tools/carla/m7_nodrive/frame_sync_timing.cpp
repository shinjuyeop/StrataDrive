// Opt-in timing for dynamically imported UE4 Linux game-thread calls.
#include <cerrno>
#include <cstdint>
#include <cstdio>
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
constexpr Word Version = 3;
constexpr Word Capacity = 120000;
// On-disk tags consumed by audit_host_supply.py.
enum class Phase : Word { FrameSync, CollisionTree, PhysicsStart, PhysicsEnd, WorldGc, GcPurge,
                          VehicleUpdate, FlushStreaming, FrameFenceBegin, FrameFenceWait };
thread_local bool inside_frame_sync = false;
using SelectFence = void* (*)(void*);
using ResetFences = void (*)();
thread_local SelectFence select_fence = nullptr;
thread_local ResetFences reset_fences = nullptr;

struct Stamp {
    Word wall, cpu, voluntary, involuntary;
};
struct Record {
    Stamp begin, end;
    Phase phase;
    Word argument;
};
struct Trace {
    Word version, count, omitted;
    Record records[Capacity];
};
static_assert(sizeof(Stamp) == 4 * sizeof(Word));
static_assert(sizeof(Record) == 10 * sizeof(Word));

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
template <typename Function>
Function resolve(const char* name) {
    const auto original = reinterpret_cast<Function>(dlsym(RTLD_NEXT, name));
    if (!original)
        std::abort();
    return original;
}

template <typename Function>
Function resolve_plugin(const char* name, void* caller) {
    // UE opens the PhysXVehicles module locally. Look up its original method
    // through the already loaded module and keep that code mapped for the trace.
    Dl_info owner{};
    if (!dladdr(caller, &owner) || !owner.dli_fname)
        std::abort();
    void* handle = dlopen(owner.dli_fname, RTLD_NOLOAD | RTLD_NOW);
    if (!handle)
        std::abort();
    const auto original = reinterpret_cast<Function>(dlsym(handle, name));
    if (!original)
        std::abort();
    return original;
}

Trace* game_trace() {
    static Trace* const trace = open_trace();
    return trace;
}

template <typename Function, typename... Args>
void measure(int before, Phase phase, Word argument, Function original, Args... args) {
    static thread_local const bool game_thread = syscall(SYS_gettid) == getpid();
    if (!game_thread) {
        errno = before;
        original(args...);
        return;
    }
    // One shared stream. Nested calls record in completion order.
    Trace* const trace = game_trace();
    if (!trace) {
        errno = before;
        original(args...);
        return;
    }
    const Stamp begin = stamp();
    errno = before;
    original(args...);
    const int after = errno;
    const Stamp end = stamp();
    if (!begin.wall || !end.wall || trace->count == Capacity) {
        ++trace->omitted;
    } else {
        const auto index = trace->count;
        trace->records[index] = {begin, end, phase, argument};
        __atomic_store_n(&trace->count, index + 1, __ATOMIC_RELEASE);
    }
    errno = after;
}

}  // namespace

extern "C" void StrataM12RenderLead(SelectFence select, ResetFences reset) {
    select_fence = select;
    if (!reset_fences)
        std::fputs("M12_RENDER_LEAD armed\n", stderr);
    reset_fences = reset;
}

extern "C" void _ZN13FFrameEndSync4SyncEb(void* sync, bool allows_frame_lag) {
    const int before = errno;
    static const auto original = resolve<void (*)(void*, bool)>(__func__);
    if (inside_frame_sync) {
        measure(before, Phase::FrameSync, allows_frame_lag, original, sync, allows_frame_lag);
        return;
    }
    inside_frame_sync = true;
    const auto select = select_fence;
    select_fence = nullptr;
    if (allows_frame_lag && select) {
        measure(before, Phase::FrameSync, 1, original, select(sync), true);
    } else if (reset_fences) {
        // A full stock fence drains earlier commands before destroying spare
        // events. Use this path on the first frame outside the physics run.
        measure(before, Phase::FrameSync, 0, original, sync, false);
        reset_fences();
        reset_fences = nullptr;
        std::fputs("M12_RENDER_LEAD drained\n", stderr);
    } else {
        measure(before, Phase::FrameSync, allows_frame_lag, original, sync, allows_frame_lag);
    }
    inside_frame_sync = false;
}

extern "C" void _ZN19FRenderCommandFence10BeginFenceEb(void* fence, bool sync_to_gpu) {
    const int before = errno;
    static const auto original = resolve<void (*)(void*, bool)>(__func__);
    if (inside_frame_sync) {
        measure(before, Phase::FrameFenceBegin, 0, original, fence, sync_to_gpu);
    } else {
        errno = before;
        original(fence, sync_to_gpu);
    }
}

extern "C" void _ZNK19FRenderCommandFence4WaitEb(const void* fence, bool game_tasks) {
    const int before = errno;
    static const auto original = resolve<void (*)(const void*, bool)>(__func__);
    if (inside_frame_sync) {
        measure(before, Phase::FrameFenceWait, 0, original, fence, game_tasks);
    } else {
        errno = before;
        original(fence, game_tasks);
    }
}

extern "C" void _ZN6UWorld26EnsureCollisionTreeIsBuiltEv(void* world) {
    const int before = errno;
    static const auto original = resolve<void (*)(void*)>(__func__);
    measure(before, Phase::CollisionTree, 0, original, world);
}

extern "C" void _ZN16FPhysScene_PhysX10StartFrameEv(void* scene) {
    const int before = errno;
    static const auto original = resolve<void (*)(void*)>(__func__);
    measure(before, Phase::PhysicsStart, 0, original, scene);
}

extern "C" void _ZN16FPhysScene_PhysX8EndFrameEP19ULineBatchComponent(void* scene, void* lines) {
    const int before = errno;
    static const auto original = resolve<void (*)(void*, void*)>(__func__);
    measure(before, Phase::PhysicsEnd, 0, original, scene, lines);
}

extern "C" void _ZN7UEngine25ConditionalCollectGarbageEv(void* engine) {
    const int before = errno;
    static const auto original = resolve<void (*)(void*)>(__func__);
    measure(before, Phase::WorldGc, 0, original, engine);
}

extern "C" void _Z23IncrementalPurgeGarbagebf(bool bounded, float seconds) {
    const int before = errno;
    static const auto original = resolve<void (*)(bool, float)>(__func__);
    measure(before, Phase::GcPurge, bounded, original, bounded, seconds);
}

extern "C" void _ZN5physx16PxVehicleUpdatesEfRKNS_6PxVec3ERKNS_43PxVehicleDrivableSurfaceToTireFrictionPairsEjPPNS_15PxVehicleWheelsEPNS_25PxVehicleWheelQueryResultEPNS_29PxVehicleConcurrentUpdateDataE(
    float step, const void* gravity, const void* friction, unsigned count, void** vehicles,
    void* wheels, void* concurrent) {
    const int before = errno;
    using Update = void (*)(float, const void*, const void*, unsigned, void**, void*, void*);
    static const auto original = resolve_plugin<Update>(__func__, __builtin_return_address(0));
    measure(before, Phase::VehicleUpdate, 0, original, step, gravity, friction, count, vehicles, wheels, concurrent);
}

extern "C" void _ZN6UWorld19FlushLevelStreamingE24EFlushLevelStreamingType(void* world, std::uint8_t kind) {
    const int before = errno;
    static const auto original = resolve<void (*)(void*, std::uint8_t)>(__func__);
    measure(before, Phase::FlushStreaming, 0, original, world, kind);
}
