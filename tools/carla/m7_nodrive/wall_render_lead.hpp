#pragma once

#include "UnrealEngine.h"
#include <array>
#include <dlfcn.h>

namespace M12WallRenderLead {
// Each UE sync retains its own pair of fences and waits on its prior fence
// before that fence can be reused. Rotate only during the wall-physics run.
constexpr unsigned FrameLead = 4;
using SpareFences = std::array<FFrameEndSync, FrameLead - 1>;
static SpareFences* Spares = nullptr;
static unsigned Next = 0;

static void* Select(void* Stock) {
    if (!Spares)
        Spares = new SpareFences{};
    const unsigned Slot = Next;
    Next = (Next + 1) % FrameLead;
    return Slot ? &(*Spares)[Slot - 1] : Stock;
}

static void Reset() {
    delete Spares;
    Spares = nullptr;
    Next = 0;
}

static void PhysicsComplete() {
    using Register = void (*)(void* (*)(void*), void (*)());
    static const Register Arm = [] {
        auto Entry = reinterpret_cast<Register>(dlsym(RTLD_DEFAULT, "StrataM12RenderLead"));
        if (!Entry)
            UE_LOG(LogTemp, Fatal, TEXT("M12 render lead requires its frame-sync preload"));
        return Entry;
    }();
    Arm(&Select, &Reset);
}
}  // namespace M12WallRenderLead
