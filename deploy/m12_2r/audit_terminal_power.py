"""Check shutdown decisions against original protected receipts and NX Actual bytes."""
import csv
import struct
from typing import NamedTuple

from audit_integrated import HEADER, records


class Acquisition(NamedTuple):
    epoch: int
    frame: int
    source: int
    dependency: int


class DriveHv(NamedTuple):
    acquisition: Acquisition
    voltage: float
    ready: bool
    fault: bool


class Circuit(NamedTuple):
    acquisition: Acquisition
    voltage: float | None
    current: float | None
    contacts: int | None


def electrical_samples(raw):
    """Decode the two electrical channels in one original OwnerSensors Actual."""
    offset = HEADER.size + 40  # frame, bounds, calibration and Host service time

    def optional(fmt):
        nonlocal offset
        present, = struct.unpack_from(">Q", raw, offset)
        offset += 8
        if present == 0:
            return None
        if present != 1:
            raise ValueError("invalid sensor presence")
        value = struct.unpack_from(fmt, raw, offset)
        offset += struct.calcsize(fmt)
        return value

    for fmt in (">3Qd", ">3Qd", ">3Qd", ">d4Q"):
        optional(fmt)
    drive = None
    hv = optional(">d6Q")
    if hv is not None:
        voltage, ready, fault, *stamp = hv
        if ready > 1 or fault > 1 or stamp[0] != 7:
            raise ValueError("invalid Drive HV flags or epoch")
        drive = DriveHv(Acquisition(*stamp), voltage, bool(ready), bool(fault))
    identity = optional(">4Q")
    if identity is None:
        return drive, None
    optional(">d")  # pack voltage
    bus, current, contacts = optional(">d"), optional(">d"), optional(">3Q")
    if identity[0] != 7 or (contacts and any(bit > 1 for bit in contacts)):
        raise ValueError("invalid Power model identity or contacts")
    bits = sum(b << i for i, b in enumerate(contacts)) if contacts is not None else None
    return drive, Circuit(Acquisition(*identity), bus[0] if bus else None,
                          current[0] if current else None, bits)


def wire_power(raw):
    _, sample = electrical_samples(raw)
    if sample is None or None in (sample.current, sample.voltage, sample.contacts):
        return None
    return ((sample.acquisition.frame, sample.acquisition.source),
            (sample.current, sample.voltage, sample.contacts))


def audit(run, protected, binding):
    path = run / "trial/native-terminal-power.csv"
    if not path.exists():
        return dict(verified=False, reason="terminal controller decisions unavailable")
    with path.open() as stream:
        decisions = list(csv.DictReader(stream))
    by_frame = {int(r["frame"]): r for r in protected}
    with (run / "trial/native-ev-sources.csv").open() as stream:
        roots = {int(r["frame"]): r for r in csv.DictReader(stream)}
    observed = {}
    for (kind, _), _, raw in records(run / "nx/carla-wire.bin", binding):
        if kind != 3:
            continue
        sample = wire_power(raw)
        if sample:
            key, value = sample
            if observed.setdefault(key, value) != value:
                raise ValueError("mutated Power acquisition")
    phases = []
    dwell_start = last_source = 0
    observed_dwell = 0
    valid = True
    previous_tick = 0
    for d in decisions:
        tick, frame, source, dep, phase = (int(d[k]) for k in
            ("tick", "frame", "source", "dependency", "phase"))
        valid &= tick > previous_tick
        previous_tick = tick
        measured = None
        if frame:
            measured = (float(d["current_a"]), float(d["bus_v"]), int(d["contact_bits"]))
            receipt, root = by_frame[frame], roots[frame]
            valid &= (source == int(receipt["physics_acquisition_begin_ns"]) and
                      dep == min(int(root["begin_wheel"]), int(root["admitted_lower"])) and
                      observed.get((frame, source)) == measured and
                      dep <= source <= tick)
        fresh = (measured is not None and tick-source <= 50_000_000 and
                 tick-dep <= 70_000_000 and abs(measured[0]) <= 5)
        if not fresh:
            dwell_start = last_source = 0
        elif not dwell_start or not last_source <= source <= last_source + 50_000_000:
            dwell_start = last_source = source
        else:
            last_source = source
        if not phases or phases[-1]["phase"] != phase:
            phases.append(dict(phase=phase, tick_ns=tick, frame=frame, current_a=measured[0] if measured else None,
                               bus_v=measured[1] if measured else None, contact_bits=measured[2] if measured else None))
            if phase == 9:  # OpenContactors
                observed_dwell = last_source - dwell_start
                valid &= fresh and observed_dwell >= 20_000_000
            if phase in (10, 1):  # Discharging, Off
                valid &= bool(fresh and measured[2] == 0 and (phase != 1 or measured[1] <= 30))
    expected = [8, 9, 10, 1]
    final_frame = protected[-1]
    final = observed.get((int(final_frame["frame"]), int(final_frame["physics_acquisition_begin_ns"])))
    feedback_loss = run / "trial/native-terminal-feedback-loss.txt"
    withheld = int(feedback_loss.read_text()) if feedback_loss.is_file() else 0
    phase_order = [p["phase"] for p in phases]
    has_blocked = any(row["blocked"] == "1" for row in decisions)
    final_open = final is not None and final[2] == 0 and 0 <= final[1] <= 30
    verified_block = (withheld > 0 and phase_order == [8] and has_blocked and
                      all(row["frame"] == "0" for row in decisions) and decisions[-1]["blocked"] == "1" and
                      final is not None and final[1] > 30 and final[2] == 3 and
                      all(int(r["coil_bits"]) == 3 for r in protected))
    return dict(verified=bool(valid and not withheld and phase_order == expected and final_open and
                              decisions[-1]["blocked"] == "0"),
                verified_observation_loss_block=bool(valid and verified_block), withheld_receipts=withheld,
                final_feedback=dict(current_a=final[0], bus_v=final[1], contact_bits=final[2]) if final else None,
                final_shutdown_blocked=bool(int(decisions[-1]["blocked"])) if decisions else None,
                phases=phases, observed_low_current_span_ms=observed_dwell/1e6)
