#pragma once
// Include after the matching local wall_bridge.hpp. The legacy mapped file
// retains its exact size. Only the paired recovery trial maps this extension.
namespace stratadrive::m7_native {
struct WallRejoinBridge {
    WallBridge original;
    WallSignal next;
    std::uint64_t request_ns=0, barrier_ns=0, committed_ns=0;
};
// The normal, protected and stationary selections are transferred together,
// under a single release/acquire, for this explicitly registered Host ABI.
struct SharedStopProof {
    SharedProof motion;
    SharedPacket requests[3],results[3];
};
struct WallStopBridge {
    WallRejoinBridge recovery;
    SharedLatest<SharedStopProof> proof;
};
}
