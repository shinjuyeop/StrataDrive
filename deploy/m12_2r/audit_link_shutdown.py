"""Read-only post-run reconciliation after loss of the private S01 Plant link.

This consumes Host evidence on the observer. It cannot send a command, complete
the disconnected Plant session or stand in for a live Power Actual or EndAck.
"""
import argparse
from contextlib import closing
import csv
import hashlib
import json
import math
from pathlib import Path
import platform
import sqlite3
import struct

from audit_integrated import HEADER, records
from audit_wall import require

FILES = ("nx/carla-wire.bin", "trial/result.json", "trial/native-injection.csv",
         "trial/native-first-boundary.csv", "trial/native-ev-sources.csv",
         "trial/native-ev.sqlite", "trial/native-terminal-power.csv", "fault-audit.json")
MS = 1_000_000


def manifest(root):
    hashes = {}
    for name in FILES:
        digest = hashlib.sha256()
        with (root / name).open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
        hashes[name] = digest.hexdigest()
    return hashes


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def check_tail(decisions, acquisitions, start, last, selected):
    """Require a measured, uninterrupted shutdown through the final settlement."""
    phases = []
    prior_tick = prior_source = dwell_start = 0
    frame = 0
    for d in decisions:
        tick, current, source, dep, phase = (int(d[k]) for k in
            ("tick", "frame", "source", "dependency", "phase"))
        require(0 <= tick - selected <= 10 * MS if not prior_tick else tick - prior_tick == 10 * MS,
                "terminal decision gap")
        prior_tick = tick
        require(d["blocked"] == "0", "blocked shutdown")
        if not current:
            require(not frame and phase == 8 and source == dep == 0 and
                    d["contact_bits"] == "-1" and not d["current_a"] and not d["bus_v"],
                    "missing measurement after shutdown began")
        else:
            require(start < current <= last and (not frame or current == frame + 1),
                    "duplicate, reversed or missing terminal sample")
            frame = current
            acquired, dependency, coils = acquisitions[frame]
            require(source == acquired and dep == dependency and 0 < dep <= source <= tick and
                    tick - dep <= 70 * MS and tick - source <= 50 * MS and
                    (not prior_source or 0 < source - prior_source <= 50 * MS),
                    "terminal source or dependency mismatch")
            amps, volts = float(d["current_a"]), float(d["bus_v"])
            contacts = int(d["contact_bits"])
            require(math.isfinite(volts) and volts >= 0 and 0 <= contacts <= 7 and
                    math.isfinite(amps), "invalid Power sample")
            if abs(amps) > 5:
                dwell_start = 0
            elif not dwell_start:
                dwell_start = source
            prior_source = source
            if phase == 9:
                require(dwell_start and source - dwell_start >= 20 * MS, "opening without dwell")
            if phase in (10, 1):
                require(dwell_start and contacts == 0 and coils & 7 == 0, "contacts not open")
            if phase == 1:
                require(volts <= 30, "bus above off threshold")
        if not phases or phases[-1]["phase"] != phase:
            phases.append(dict(phase=phase, frame=current, tick=tick))
            if phase == 9:
                phases[-1]["dwell_ns"] = source - dwell_start
    require([p["phase"] for p in phases] == [8, 9, 10, 1] and frame == last,
            "incomplete terminal sequence")
    return dict(phases=phases, frame=frame, current_a=amps, bus_v=volts, contacts=contacts,
                samples=len(decisions), last_source=source)


def physical_receipts(root, expected):
    """Check the original link interruption and complete physical journal."""
    require(manifest(root) == expected, "evidence differs from Host manifest")
    trial = root / "trial"
    result = json.loads((trial / "result.json").read_text())
    binding = result["binding"]
    origin = int(binding["frame"])
    last = origin + int(result["completed_physics"])
    fault = json.loads((root / "fault-audit.json").read_text())
    injection, = rows(trial / "native-injection.csv")
    boundary, = rows(trial / "native-first-boundary.csv")
    start = int(injection["frame"])
    selected = int(boundary["at_ns"])
    require(fault["passed"] and fault["fault"] == injection["fault"] == "link" and
            fault["host_plant_exit"] == 1 and fault["s01_link"]["last_normal"] == start and
            start == int(boundary["last_frame"]) and boundary["predicate"] == "Plant_trip" and
            int(injection["injected_ns"]) == fault["injection_ns"] <=
            int(injection["detected_ns"]) == fault["detection_ns"] <= selected ==
            fault["authority_closed_and_protect_selected_ns"] and
            fault["protected_physics"] == last - start > 0, "unverified link loss")
    latest = max(struct.unpack_from(">Q", raw, HEADER.size)[0]
                 for (kind, _), _, raw in records(root / FILES[0], binding) if kind == 3)
    require(origin < latest <= start, "not a lost Plant stream")
    roots = rows(trial / "native-ev-sources.csv")
    require(len(roots) == last - origin, "incomplete dependency history")
    path = (trial / "native-ev.sqlite").resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        session, = db.execute("SELECT run,session,actor,generation,step,abi,drained FROM session")
        require(session == (binding["run"], int(binding["session"]), int(binding["actor"]),
                            int(binding["physics"]["generation"]), 10 * MS, 3, 1),
                "session scope or journal not drained")
        for table in ("receipt", "settlement"):
            require(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == len(roots),
                    "incomplete journal")
        query = """SELECT r.frame, r.acquired, r.coils, r.sleeping, r.torque, r.pressure
                   FROM receipt r JOIN settlement s ON r.frame=s.frame AND r.end=s.end
                   ORDER BY r.frame"""
        acquisitions = {}
        previous = 0
        for i, (root_row, receipt) in enumerate(zip(roots, db.execute(query), strict=True), origin + 1):
            frame, source, coils, sleeping, torque, pressure = receipt
            require(i == frame == int(root_row["frame"]) and source > previous, "receipt order")
            if frame > start:
                wheel = int(root_row["begin_wheel"])
                require(wheel == previous and torque == 0, "invalid protective receipt")
                acquisitions[frame] = (source, min(wheel, int(root_row["admitted_lower"])), coils)
            previous = source
        require(sleeping == 1 and pressure >= 1e6 and coils & 7 == 0, "no final physical hold")
    return binding, acquisitions, start, last, selected, latest


def audit(root, expected):
    binding, acquisitions, start, last, selected, latest = physical_receipts(root, expected)
    tail = check_tail(rows(root / "trial/native-terminal-power.csv"), acquisitions, start, last, selected)
    return dict(scope="post-run Host evidence only", observer=platform.machine(), run=binding["run"],
                last_plant_actual=latest, injected=start, original_end_ack=False,
                live_power_verified=False, shutdown=tail, sha256=expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--manifest", action="store_true")
    group.add_argument("--verify", type=Path)
    args = parser.parse_args()
    output = manifest(args.run) if args.manifest else audit(args.run, json.loads(args.verify.read_text()))
    print(json.dumps(output, indent=2, sort_keys=True, allow_nan=False))
