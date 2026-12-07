"""Decompose first delivery of each physical frame using the original wire and bounded clock."""
import argparse
from collections import defaultdict
import csv
import json
import sqlite3
import struct
from pathlib import Path

from audit_camera_shadow import distribution
from audit_integrated import HEADER, records
from clock_profile import Profile


def measure(run):
    trial = run / "trial"
    clock = Profile(run)
    binding = json.loads((trial / "result.json").read_bytes())["binding"]
    stages = defaultdict(list)

    def add(key, ns):
        stages[key].append(ns / 1e6)

    with sqlite3.connect(
        (trial / "native-ev.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    ) as db:
        physics = {}
        prior_end = None
        for frame, begin, end, applied in db.execute(
            "SELECT frame,acquired,acquired_end,applied FROM receipt ORDER BY frame"
        ):
            physics[frame] = begin, end
            add("applied_to_acquisition_begin", begin - applied)
            add("acquisition_window", end - begin)
            if prior_end is not None:
                add("physical_supply_interval", end - prior_end)
            prior_end = end
    first_sent = {}
    for (kind, seq), stamp, raw in records(trial / "native-wire.bin", binding):
        if kind == 3:
            (frame,) = struct.unpack_from(">Q", raw, HEADER.size)
            if frame not in first_sent:
                first_sent[frame] = (seq, stamp)
    leaves = {}
    with (run / "nx/carla-sensors.csv").open() as stream:
        for row in csv.DictReader(stream):
            frame = int(row["frame"])
            at, end = physics[frame]
            seq, sent = first_sent[frame]
            arrived = int(row["received_ns"])
            lower, upper = clock.bounds(sent)
            add("acquisition_end_to_host_wire", sent - end)
            add("host_wire_to_nx_decode_min", max(0, arrived - upper))
            add("host_wire_to_nx_decode_max", arrived - lower)
            leaves[clock.source(at)] = arrived
    for role, key in [("drive", "wheel"), ("power", "hv"), ("bms", "battery")]:
        seen = set()
        with (run / f"nx/rear-1-{role}.carla-input.csv").open() as stream:
            for row in csv.DictReader(stream):
                source = int(row[key])
                if source not in leaves or source in seen:
                    continue
                seen.add(source)
                add(
                    "nx_decode_to_first_recorded_" + role,
                    int(row["release_ns"]) - leaves[source],
                )
    observations = trial / "shadow-observations.jsonl"
    if observations.exists():
        for line in observations.open():
            r = json.loads(line)
            acquired = physics[r["frame"]][1]
            add(
                "acquisition_to_first_camera_callback",
                r["first_callback_ns"] - acquired,
            )
            add("camera_pair_wait", r["pair_callback_ns"] - r["first_callback_ns"])
            add("camera_pair_to_consumption", r["consumed_ns"] - r["pair_callback_ns"])
    return {k: dict(samples=len(v), **distribution(v)) for k, v in stages.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(measure(parser.parse_args().run), indent=2))
