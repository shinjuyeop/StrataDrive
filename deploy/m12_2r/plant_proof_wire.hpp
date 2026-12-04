#pragma once
#include "plant_link.hpp"
#include "wall_bridge.hpp"
namespace stratadrive::m12 {
inline void transfer_packet(Encoder &e, m7_native::SharedPacket &p) {
    demand(p.size <= sizeof(p.bytes), "Plant owner packet length");
    e.integer(p.size);
    e.bytes.insert(e.bytes.end(), p.bytes, p.bytes + p.size);
}
inline void transfer_packet(Decoder &d, m7_native::SharedPacket &p) {
    d.integer(p.size);
    demand(p.size <= sizeof(p.bytes) && p.size <= d.bytes.size(), "truncated Plant owner packet");
    std::copy_n(d.bytes.begin(), p.size, p.bytes);
    d.bytes = d.bytes.subspan(p.size);
}
template <class IO> void motion(IO &io, m7_native::SharedProof &p) {
    for (auto v : {&p.observed, &p.enable, &p.normal, &p.service, &p.credit_mask, &p.release_mask})
        io.integer(*v);
    for (auto &a : p.actual)
        transfer_packet(io, a);
    for (auto &a : p.commands)
        transfer_packet(io, a);
    for (auto &a : p.release)
        transfer_packet(io, a);
    for (auto &a : p.credit)
        transfer_packet(io, a);
    transfer_packet(io, p.permission);
}
} // namespace stratadrive::m12
