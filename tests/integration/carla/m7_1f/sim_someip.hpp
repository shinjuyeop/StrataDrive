#pragma once

#include "local_owner_transport.hpp"
#include "owner_wire.hpp"

#include <memory>
#include <string>

namespace stratadrive::m7_functional {
// Actual vSomeIP application ingress for the existing Zone/Leaf owners. The
// offline logical scheduler retains its causal turn; this is never used in WallRig.
class SimSomeIp {
public:
    SimSomeIp(const std::string& evidence, std::uint64_t domain, std::uint64_t start);
    ~SimSomeIp();
    void set_clock(std::uint64_t time);
    remote::OwnerMessage deliver(const remote::OwnerMessage& message);
    void to_zone(unsigned zone, transport::ZoneLink& central, transport::ZoneLink& local);
    void from_zone(unsigned zone, transport::ZoneLink& local, transport::ZoneLink& central);
private:
    class Transport;
    std::unique_ptr<Transport> transport_;
};
}
