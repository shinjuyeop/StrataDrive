#include "speed_pi.hpp"
#include <cstdint>
#include <new>

using stratadrive::central::SpeedPI;
// Only numerical observer state is exported. These calls cannot create an ECU
// session, send a vehicle request, publish a P05 proof or apply an actuator.
extern "C" {
void *m12_speed_new(std::uint32_t epoch) {
    auto *pi = new (std::nothrow) SpeedPI;
    if (pi && pi->initialize(epoch))
        return pi;
    delete pi;
    return nullptr;
}
int m12_speed_step(void *instance, std::uint32_t epoch, std::uint64_t release, std::uint64_t frame,
                   std::uint64_t projected_source, double speed, double target, bool fresh, double *out) {
    auto value = static_cast<SpeedPI *>(instance)->step(
        release, target, stratadrive::central::SpeedSample{epoch, frame, projected_source, speed}, fresh);
    if (value.acceleration_mps2)
        *out = *value.acceleration_mps2;
    return static_cast<int>(value.reason);
}
void m12_speed_free(void *instance) { delete static_cast<SpeedPI *>(instance); }
}
