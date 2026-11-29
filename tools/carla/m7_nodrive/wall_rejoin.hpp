#pragma once
// Include after the matching local wall_bridge.hpp. The legacy mapped file
// retains its exact size. Only the paired recovery trial maps this extension.
namespace stratadrive::m7_native {
struct WallRejoinBridge {
    WallBridge original;
    WallSignal next;
    std::uint64_t request_ns=0, barrier_ns=0, committed_ns=0;
};
}
