#pragma once
#include "async_leaf_owner.hpp"
#include <bit>
#include <cmath>
#include <limits>
#include <span>
#include <stdexcept>
#include <tuple>
#include <vector>

namespace stratadrive::simulation::plant_wire {
inline auto fields(battery::ModelIdentity &x) { return std::tie(x.epoch, x.sequence, x.source_time_ns); }
inline auto fields(battery::ElectricalPair &x) { return std::tie(x.voltage_v, x.current_a); }
inline auto fields(battery::CellExtrema &x) { return std::tie(x.minimum, x.maximum); }
template <class T> inline auto fields(battery::ModelMeasurement<T> &x) {
    return std::tie(x.value, x.identity, x.input_time_ns);
}
inline auto fields(battery::SensorSnapshot &x) {
    return std::tie(x.batch, x.available, x.soc, x.electrical, x.temperature, x.cell_voltage, x.cell_temperature);
}
inline auto fields(power::ContactorPositions &x) { return std::tie(x.positive, x.negative, x.precharge); }
inline auto fields(power::CoilCommand &x) { return std::tie(x.close, x.discharge_bus); }
inline auto fields(power::Conditions &x) {
    return std::tie(x.lv_available, x.interlock_closed, x.isolation_ok, x.charger_connected, x.power_fault);
}
inline auto fields(power::SensorSnapshot &x) {
    return std::tie(x.identity, x.input_time_ns, x.pack_voltage_v, x.bus_voltage_v, x.pack_current_a, x.contactors,
                    x.conditions);
}
inline auto fields(drive::HvFeedback &x) { return std::tie(x.bus_voltage_v, x.inverter_ready, x.local_fault); }
inline auto fields(drive::LocalSensors &x) { return std::tie(x.wheel_speed, x.hv); }
inline auto fields(steering::AngleMeasurement &x) {
    return std::tie(x.model_epoch, x.sequence, x.source_time_ns, x.angle_rad);
}
inline auto fields(brake::PressureMeasurement &x) {
    return std::tie(x.model_epoch, x.sequence, x.source_time_ns, x.pressure_pa);
}
inline auto fields(drive::TorqueMeasurement &x) {
    return std::tie(x.model_epoch, x.sequence, x.source_time_ns, x.torque_nm);
}
inline auto fields(drive::TorqueEnvelope &x) { return std::tie(x.minimum_nm, x.maximum_nm); }
inline auto fields(steering::Actuation &x) { return std::tie(x.mode, x.target_rad, x.issued_time_ns); }
inline auto fields(brake::Actuation &x) { return std::tie(x.mode, x.target_pa, x.issued_time_ns); }
inline auto fields(drive::Actuation &x) { return std::tie(x.mode, x.target_nm, x.envelope, x.issued_time_ns); }
inline auto fields(simulation::OwnerActuation &x) {
    return std::tie(x.epoch, x.source_ns, x.steering, x.brake, x.drive, x.coils);
}
inline auto fields(simulation::OwnerSensors &x) {
    return std::tie(x.source_ns, x.angle, x.pressure, x.torque, x.drive, x.power, x.battery);
}
template <class T> constexpr unsigned enum_bound() {
    if constexpr (requires(T t) { wire_enum_size(t); })
        return wire_enum_size(T{});
    if constexpr (std::is_same_v<T, brake::ActuationMode>)
        return 3;
    return 2;
}
template <class Stream, class T> void transfer(Stream &io, T &field);
template <class Stream, class T> void transfer(Stream &io, std::optional<T> &optional) {
    bool present = optional.has_value();
    transfer(io, present);
    if (!present) {
        optional.reset();
        return;
    }
    if (!optional)
        optional.emplace();
    transfer(io, *optional);
}
template <class Stream, class T, std::size_t N> void transfer(Stream &io, std::array<T, N> &data) {
    for (auto &item : data)
        transfer(io, item);
}
template <class Stream, class T> void transfer(Stream &io, T &field) {
    if constexpr (std::is_same_v<T, bool> || std::is_enum_v<T> || std::is_unsigned_v<T>) {
        auto bits = static_cast<std::uint64_t>(field);
        io.integer(bits);
        if constexpr (std::is_same_v<T, bool>) {
            if (bits > 1)
                throw std::runtime_error("plant bool");
        } else if constexpr (std::is_enum_v<T>) {
            if (bits >= enum_bound<T>())
                throw std::runtime_error("plant enum");
        } else if (bits > std::numeric_limits<T>::max())
            throw std::runtime_error("plant value range");
        field = static_cast<T>(bits);
    } else if constexpr (std::is_same_v<T, double>) {
        auto bits = std::bit_cast<std::uint64_t>(field);
        io.integer(bits);
        field = std::bit_cast<double>(bits);
        if (!std::isfinite(field))
            throw std::runtime_error("non-finite plant value");
    } else {
        std::apply([&](auto &...values) { (transfer(io, values), ...); }, fields(field));
    }
}
struct Encoder {
    std::vector<std::uint8_t> bytes;
    void integer(std::uint64_t &value) {
        for (unsigned shift = 64; shift; shift -= 8)
            bytes.push_back(static_cast<std::uint8_t>(value >> (shift - 8)));
    }
};
struct Decoder {
    std::span<const std::uint8_t> bytes;
    void integer(std::uint64_t &value) {
        if (bytes.size() < 8)
            throw std::runtime_error("short plant value");
        value = 0;
        for (auto byte : bytes.first(8))
            value = (value << 8) | byte;
        bytes = bytes.subspan(8);
    }
    void finish() const {
        if (!bytes.empty())
            throw std::runtime_error("extra plant bytes");
    }
};

} // namespace stratadrive::simulation::plant_wire
