// Opt-in VulkanRHI scope timing, independent of the game-thread timing journal.
#pragma once
#include <cstdlib>
#include <cstdio>
#include <cstdint>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

namespace {
uint64_t StrataClockNs(clockid_t Clock) {
    timespec Now{};
    return clock_gettime(Clock, &Now) == 0
        ? uint64_t(Now.tv_sec) * 1000000000 + uint64_t(Now.tv_nsec) : 0;
}

struct StrataVulkanScope {
    const char* Name;
    uint64_t Begin = 0;
    uint64_t Cpu = 0;

    explicit StrataVulkanScope(const char* Phase) : Name(Phase) {
        static const bool Enabled = std::getenv("STRATADRIVE_M12_VULKAN_TIMING") != nullptr;
        if (Enabled) {
            Begin = StrataClockNs(CLOCK_MONOTONIC);
            Cpu = StrataClockNs(CLOCK_THREAD_CPUTIME_ID);
        }
    }

    ~StrataVulkanScope() {
        if (!Begin)
            return;
        const uint64_t End = StrataClockNs(CLOCK_MONOTONIC);
        if (End < Begin + 250000)
            return;
        const uint64_t CpuEnd = StrataClockNs(CLOCK_THREAD_CPUTIME_ID);
        static thread_local const long Tid = syscall(SYS_gettid);
        std::fprintf(stderr, "M12_VULKAN %s %ld %llu %llu %llu\n", Name, Tid,
                     static_cast<unsigned long long>(Begin), static_cast<unsigned long long>(End),
                     static_cast<unsigned long long>(CpuEnd - Cpu));
    }
};
}  // namespace
