"""Describe captured Host and NX streams separately. No new acceptance verdict."""
import argparse
import csv
import json
from pathlib import Path
from statistics import fmean

from audit_camera_shadow import distribution
from audit_load import resource_peaks
from continuous_performance import resources


def throttle_counts(path):
    # Package counters are repeated across CPUs. Never add those copies.
    first, last = {}, {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            key, value = row["cpu"], row["package_throttle_count"]
            if not value.isdecimal():
                continue
            value = int(value)
            if value < last.get(key, value):
                raise ValueError("package counter reset")
            if key in first:
                last[key] = value
            else:
                first[key] = value
    return {key: value - first[key] for key, value in last.items()}


def transport(pairs):
    if not pairs:
        raise ValueError("empty transport")
    sizes, ack = [], []
    previous = None
    for row in pairs:
        stamp = row["source_ns"]
        if previous is not None and stamp <= previous:
            raise ValueError("unordered camera source")
        previous = stamp
        if min(row["rgb_bytes"], row["depth_bytes"]) <= 0 or row["start_to_ack_ns"] < 0:
            raise ValueError("invalid transport sample")
        sizes.append(row["rgb_bytes"] + row["depth_bytes"])
        ack.append(row["start_to_ack_ns"] / 1e6)
    return dict(pairs=len(pairs), mean_bytes=fmean(sizes), payload_bytes=distribution(sizes),
                start_to_ack_ms=distribution(ack))


def report(run):
    def read(name):
        return json.loads((run / name).read_bytes())

    bounded = read("bounded-verdict.json")
    tick = read("integrated-audit.json")["physics"]["tick_interval_ms"]
    writer = read("trial/native-wire.bin.writer.json")
    return dict(run=run.name, board=resource_peaks(run / "nx/tegrastats.log", include_means=True),
                host=resources(run / "resources.csv"),
                host_package_delta_by_cpu=throttle_counts(run / "host-cpu.csv"),
                writer={k: writer[k] for k in ("queue_capacity", "highwater", "max_write_ns")},
                camera=transport(read("trial/shadow-transport.json")),
                intervals_ms=tick, skipped=bounded["physical"]["skipped"],
                root_to_apply_upper_ms=bounded["source_latency"]["root_to_apply_upper_ms"],
                owner_4ms_misses={k: v["owner"]["target_4ms_misses"]
                                  for k, v in bounded["watches"].items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("runs", type=Path, nargs="+")
    print(json.dumps([report(run) for run in cli.parse_args().runs], indent=2))
