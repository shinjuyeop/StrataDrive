#pragma once
#include "wall_bridge.hpp"
#include <memory>
#include <string>

namespace stratadrive::m12 {
class WallJournal {
  public:
    WallJournal(const std::string &path, const m7_native::WallBridge &identity);
    ~WallJournal();
    // Acquisition never waits for storage. Saturation/truncation closes the run.
    void observe(const m7_native::SharedReceipt *receipt, const m7_native::WallApplied *applied,
                 const m7_native::SharedProof &state);
    std::uint64_t durable_frame() const;
    void finish();

  private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
} // namespace stratadrive::m12
