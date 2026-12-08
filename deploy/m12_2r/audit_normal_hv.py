"""Compare Drive HV with the simultaneously received circuit observation during normal CARLA physics."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import struct

from audit_drive_input import diagnose
from audit_integrated import HEADER, records
from audit_terminal_power import electrical_samples
from clock_profile import Profile
from command_supply import receipts


def compare(drive, circuit):
    if drive is None or circuit is None or circuit.voltage is None or circuit.contacts is None:
        return "missing"
    ready = (circuit.contacts & 3) == 3 and circuit.voltage >= 300
    if circuit.voltage != drive.voltage or ready != drive.ready:
        return "different_value"
    if drive.acquisition == circuit.acquisition:
        return "same_voltage_ready_and_origin"
    return "different_origin"


def boundary_order(drive_fault, host_bounds):
    low, high = host_bounds
    if drive_fault < low:
        return "drive_fault_before_host_boundary"
    if drive_fault > high:
        return "host_boundary_before_drive_fault"
    return "clock_bounds_overlap"


def held_fault(run, frames, wire_samples):
    fault = diagnose(run)
    snapshot = json.loads((run / "nx/rear-1-drive.carla-drive-fault.json").read_bytes())
    raw = snapshot.get("held_hv") if snapshot else None
    frame = raw["sequence"] if raw else None
    rejected = fault.get("first_rejected_inputs", [])
    result = dict(drive_fault=fault["fault"], rejected_inputs=rejected, held_frame=frame,
                  paired_normal_frame=frame in wire_samples)
    if fault["observed_ns"] is None:
        return result
    observed = fault["observed_ns"]
    clock = Profile(run)
    boundary = None
    path = run / "trial/native-first-boundary.csv"
    if path.exists():
        with path.open() as stream:
            boundary = next(csv.DictReader(stream), None)
    if boundary is not None:
        low, high = clock.bounds(int(boundary["at_ns"]))
        result["host_first_boundary"] = boundary["predicate"]
        result["order"] = boundary_order(observed, (low, high))
        result["host_boundary_minus_drive_fault_bounds_ns"] = [low - observed, high - observed]
    if frame not in wire_samples or "hv_dependency" not in rejected:
        return result
    drive, circuit = wire_samples[frame]
    if (drive is None or raw["epoch"] != drive.acquisition.epoch or
            raw["source_ns"] != clock.source(drive.acquisition.source) or
            raw["dependency_ns"] != clock.source(drive.acquisition.dependency) or
            raw["voltage_v"] != drive.voltage or raw["inverter_ready"] != drive.ready or
            raw["local_fault"] != drive.fault):
        raise ValueError("held Drive snapshot differs from NX wire")
    result.update(ages_ns=fault["ages_ns"], limiting_sources=fault["limiting_host_sources"],
                  circuit_comparison=compare(drive, circuit),
                  original_receipt_frames=fault["matched_original_receipt_frames"])
    if circuit is not None:
        result["circuit_dependency_age_at_fault_ns"] = observed - clock.source(circuit.acquisition.dependency)
    if frame + 1 in frames:
        following = frames[frame + 1]
        low, high = clock.bounds(following["acquired_end"])
        result["next_acquisition_end_minus_fault_bounds_ns"] = [low - observed, high - observed]
        result["next_release_to_first_pump_ns"] = following["pump"] - following["release"]
        result["next_plant_receipt_minus_fault_ns"] = fault.get("next_plant_receipt_after_fault_ns")
    return result


def audit(run):
    trial = run / "trial"
    result = json.loads((trial / "result.json").read_bytes())
    binding = result["binding"]
    frames = {}
    normal = set()
    for row in receipts(run, binding):
        frame = int(row["frame"])
        frames[frame] = dict(applied=int(row["wall_applied_ns"]),
                             acquired=int(row["physics_acquisition_begin_ns"]),
                             acquired_end=int(row["physics_acquisition_end_ns"]),
                             release=int(row["wall_release_ns"]), pump=int(row["wall_first_due_pump_ns"]))
        if row["original_actual"]["admitted_actual"]["normal"]:
            normal.add(frame)
    if len(frames) != result["completed_physics"]:
        raise ValueError("incomplete physical receipts")
    with (trial / "native-ev-sources.csv").open() as stream:
        roots = {}
        for row in csv.DictReader(stream):
            frame = int(row["frame"])
            if frame in roots:
                raise ValueError("duplicate EV provenance frame")
            roots[frame] = {k: int(v) for k, v in row.items() if k != "frame"}
    samples = {}
    counts = Counter()
    for (kind, _), _, raw in records(run / "nx/carla-wire.bin", binding):
        if kind != 3:
            continue
        frame, = struct.unpack_from(">Q", raw, HEADER.size)
        if frame not in normal:
            continue
        pair = electrical_samples(raw)
        if frame in samples and pair != samples[frame]:
            raise ValueError(f"electrical observation changed within settled frame {frame}")
        samples[frame] = pair
        counts[compare(*pair)] += 1
    limiting = Counter()
    for frame, (drive, _) in samples.items():
        root = roots[frame]
        sources = {k: root[k] for k in ("matched_original", "begin_wheel")}
        if root["coil"]:
            sources["coil"] = root["coil"]
        else:
            sources["applied_without_coil_source"] = frames[frame]["applied"]
        if (not sources["matched_original"] or frame - 1 not in frames or
                sources["begin_wheel"] != frames[frame - 1]["acquired"] or
                min(sources.values()) != root["ev_dependency"]):
            raise ValueError(f"invalid physical EV lineage at normal frame {frame}")
        if drive is not None and (drive.acquisition.frame != frame or
                                  drive.acquisition.source != frames[frame]["acquired"] or
                                  drive.acquisition.dependency != root["ev_dependency"]):
            raise ValueError(f"Drive HV differs from its original settlement at frame {frame}")
        limiting["+".join(k for k, stamp in sources.items() if stamp == root["ev_dependency"])] += 1
    verdict = json.loads((run / "runtime-verdict.json").read_bytes())
    if len(normal) != result["normal"] or ("normal" in verdict and len(normal) != verdict["normal"]):
        raise ValueError("normal receipt count differs from run summary")
    return dict(run=run.name, binding_run=binding["run"], normal_frames=len(normal),
                received_normal_frames=len(samples), missing_normal_frames=sorted(normal - samples.keys()),
                packet_counts=dict(counts), frame_counts=dict(Counter(compare(*p) for p in samples.values())),
                oldest_sources_by_frame=dict(limiting), drive=held_fault(run, frames, samples),
                band_ms=verdict.get("band_ms"), joint=verdict["joint"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run", type=Path)
    print(json.dumps(audit(cli.parse_args().run), indent=2))
