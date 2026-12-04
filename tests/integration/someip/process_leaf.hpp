#pragma once
#include "local_owner_transport.hpp"
#include "owner_wire.hpp"
#include "transport_trace.hpp"
#include <filesystem>
#include <functional>
#include <memory>

namespace stratadrive::someip::test {
// One Zone-side adapter for its child ECU processes. Only the simulation fixture
// opens the private vCAN segments and supplies physical sensor/actuator IO.
class ProcessLeaves {
  public:
    using Emit = std::function<void(const remote::OwnerMessage &)>;
    ProcessLeaves(const std::filesystem::path &folder, const std::string &tag, unsigned zone,
                  transport::TransportTrace &trace);
    ~ProcessLeaves();
    void receive(const remote::OwnerMessage &message);
    void service(std::array<transport::LeafLink, 5> &links, const Emit &emit, bool corrupt);
    void quiesce();
    void replace_dead(const std::filesystem::path &folder, const std::string &tag, const std::string &name);
    bool replacement_ready();
    void resume_replacement();
    void observe_protection(std::array<transport::LeafLink, 5> &links);
    void protect(std::uint32_t epoch);
    std::uint64_t fault(unsigned index) const;
    std::uint64_t commands(unsigned leaf) const;

  private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
int run_process_leaf(const std::filesystem::path &folder, const std::string &tag, unsigned index);
} // namespace stratadrive::someip::test
