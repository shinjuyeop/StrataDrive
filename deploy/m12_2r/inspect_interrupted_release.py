"""Inspect the first Host brake in an interrupted streaming trial from the original spools."""
import argparse
import csv
from contextlib import ExitStack
import json
from pathlib import Path
import sqlite3
import struct

from audit_integrated import HEADER, admitted, proof_bytes, records, sent_observations
from clock_profile import Profile
from timing_contract import MS, PERIOD, packet_limits


def receipts(directory, binding):
    with ExitStack() as files:
        index = files.enter_context((directory / "receipt.idx").open("rb"))
        data = files.enter_context((directory / "receipt").open("rb"))
        solver = solver_index = None
        ordinal = 0
        previous = int(binding["frame"])
        while entry := index.read(16):
            offset, size = struct.unpack("=QQ", entry)
            if offset != data.tell() or not 0 < size <= 1048576:
                raise ValueError("receipt index")
            row = json.loads(data.read(size))
            if (any(row[k] != binding[k] for k in ("run", "actor", "session"))
                    or row["physics_generation"] != binding["physics"]["generation"]
                    or int(row["frame"]) != previous + 1):
                raise ValueError("receipt scope or frame")
            if row.pop("rear_means_from_solver", False):
                if solver is None:
                    solver = files.enter_context((directory / "solver").open("rb"))
                    solver_index = files.enter_context((directory / "solver.idx").open("rb"))
                solver_index.seek(ordinal * 16)
                offset, size = struct.unpack("=QQ", solver_index.read(16))
                # SolverJournal::Entry, ABI 2, containing 320 M7SolverStep slots.
                if size != 35896 or offset != ordinal * size:
                    raise ValueError("solver spool index")
                solver.seek(offset)
                raw = solver.read(size)
                if len(raw) != size:
                    raise ValueError("incomplete solver evidence")
                frame,ticket,abi,begins,ends,sleeping,wheels,count,overflow = struct.unpack_from("=QQ7I",raw)
                work = row["solver_work"]
                if (frame,ticket,abi,begins,ends,sleeping,wheels,count,overflow) != (
                        int(row["frame"]),int(row["ticket"]),2,1,1,work["sleeping"],4,work["count"],0):
                    raise ValueError("solver receipt identity")
                means = []
                for i in range(count):
                    left,right = struct.unpack_from("=ff",raw,48+i*112+40)
                    means.append((left+right)/2)
                work["rear_mean_rad_s"] = means
            yield row
            ordinal += 1
            previous += 1


def wire_window(path, binding, wanted):
    result = {}
    for (kind, seq), _, raw in records(path, binding):
        if kind == 4 and seq in wanted:
            result[seq] = raw
            if len(result) == len(wanted):
                break
    return result


def inspect(run, target_mps):
    trial, spool = run / "trial", run / "engine-spool"
    binding = json.loads((trial / "result.json").read_text())["binding"]
    reserve = int(binding["wall_preview_reserve_ns"])
    if reserve != 2 * MS or int(binding["model_step_ns"]) != PERIOD:
        raise ValueError("unexpected timing contract")
    with (trial / "native-brake.csv").open() as stream:
        trip = int(next(csv.DictReader(stream))["selected"])
    last_normal = first_brake = None
    count = normal = 0
    band_start = None
    longest = 0
    for row in receipts(spool, binding):
        count += 1
        actual = row["original_actual"]
        stamp = int(row["wall_applied_ns"])
        if actual["admitted_actual"]["normal"]:
            if first_brake is not None:
                raise ValueError("normal authority reopened")
            last_normal = row
            normal += 1
            if abs(row["physics"]["body_forward_velocity_m_s"] - target_mps) <= 0.05:
                if band_start is None:
                    band_start = stamp
                longest = max(longest, stamp - band_start)
                continue
        if "host_protection_selected_ns" in actual and first_brake is None:
            if int(actual["host_protection_selected_ns"]) != trip:
                raise ValueError("Plant and engine protection times disagree")
            first_brake = row
        band_start = None
    if not last_normal or not first_brake:
        raise ValueError("missing normal or protected physical evidence")
    clock=Profile(run)
    candidates, wheels = [], {}
    candidate_ingress = {}
    bounds = None
    for (kind, seq), arrival, raw in records(trial / "native-wire.bin", binding):
        if arrival > trip + PERIOD:
            break
        if kind == 3:
            _, lo, hi, _, source = struct.unpack_from(">QqqQQ", raw, HEADER.size)
            if clock.bounds(source)!=(source+lo,source+hi):
                raise ValueError("wire clock source mismatch")
            bounds = lo, hi
            _, values, _ = sent_observations(raw)
            when, value = values[3]
            wheels[clock.source(when)] = value
            continue
        if arrival < trip - PERIOD:
            continue
        observed, flags, packets, _ = proof_bytes(raw)
        if not flags[1]:
            continue
        if bounds is None:
            raise ValueError("missing original clock bounds")
        lower,upper=clock.bounds(arrival)
        lo,hi=lower-arrival,upper-arrival
        commands, limits, _, _ = packet_limits(tuple(packets))
        expiry = min(limits.values())
        shape = dict(actual=packets[:3], commands=packets[3:6], release=packets[6:14],
                     credit=packets[14:21], permission=packets[-1])
        at = max(arrival + lo, observed)
        reason = None
        try:
            admitted(shape, flags, at, at, int(binding["application"]), wheels)
            if observed > arrival + hi or arrival + hi - observed > 4 * MS:
                reason = "observation outside clock or age bound"
        except ValueError as error:
            reason = str(error)
        candidates.append(dict(sequence=seq, arrival_host_ns=arrival, observed_nx_ns=observed,
                               masks=flags[2:], source_valid=reason is None, reason=reason,
                               span_at_arrival_ns=expiry - 1 - clock.bounds(arrival+PERIOD+reserve,clock.count(arrival))[1],
                               limiting=[k for k, v in limits.items() if v == expiry],
                               commands=commands))
        candidate_ingress[observed] = (candidates[-1], packets[:3], packets[-1], expiry)
    # Attest the bytes of each candidate against the independently captured NX transmission.
    wanted = {c["sequence"] for c in candidates}
    if not wanted or bounds is None:
        raise ValueError("missing normal proofs around first protection")
    board = wire_window(run / "nx/carla-wire.bin", binding, wanted)
    if set(board) != wanted or board != wire_window(trial / "native-wire.bin", binding, wanted):
        raise ValueError("missing or differing NX capture")
    ingress_path = trial / "ingress.json"
    if ingress_path.is_file():
        with ingress_path.open() as stream:
            for record in json.load(stream):
                ingress = record["ingress"]
                match = candidate_ingress.get(int(ingress["observed_ns"]))
                if match is None:
                    continue
                candidate, actual, permission, expiry = match
                at = int(ingress["at_ns"])
                if (actual != ingress["actual"] or permission != ingress["permission"] or
                        at < candidate["arrival_host_ns"] or "ue_ingress" in candidate):
                    raise ValueError("UE ingress differs from original Plant proof")
                candidate["ue_ingress"] = dict(
                    host_ns=at, accepted=ingress["accepted"],
                    span_at_ingress_ns=expiry - 1 - clock.bounds(at+PERIOD+reserve, clock.count(at))[1])
    db = (trial / "native-ev.sqlite").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(db, uri=True) as connection:
        db_scope = connection.execute("SELECT run,actor,session,generation,drained FROM session").fetchone()
        if db_scope[:4] != (binding["run"], int(binding["actor"]), int(binding["session"]),
                            int(binding["physics"]["generation"])):
            raise ValueError("WAL scope")
        wal = dict(drained=bool(db_scope[-1]),
                   receipts=connection.execute("SELECT count(*) FROM receipt").fetchone()[0],
                   settlements=connection.execute("SELECT count(*) FROM settlement").fetchone()[0])
    lower,upper=clock.bounds(trip)
    lo,hi=lower-trip,upper-trip
    result = dict(run=binding["run"], host_brake_ns=trip, nx_brake_bounds_ns=[trip + lo, trip + hi],
                  last_normal_frame=int(last_normal["frame"]), first_protected_frame=int(first_brake["frame"]),
                  last_applied_expiry_host_ns=int(last_normal["original_actual"]["admitted_actual"]["exclusive_expiry_ns"]),
                  engine_receipts=count, normal_intervals=normal, target_mps=target_mps, longest_normal_band_ns=longest,
                  wal=wal, candidates=candidates)
    fault = run / "nx/rear-1-drive.carla-drive-fault.json"
    if fault.is_file():
        observed = json.loads(fault.read_text())["observed_ns"]
        result["drive_fault_after_host_brake_bounds_ns"] = [observed - trip - hi, observed - trip - lo]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--target-mps", type=float, choices=(0.5, 1.0, 2.0), default=0.5)
    args = parser.parse_args()
    print(json.dumps(inspect(args.run, args.target_mps), indent=2))
