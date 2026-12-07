"""Join per-stage measurements and optional monotonic NX tegrastats for a CARLA shadow run."""

import argparse
from bisect import bisect_right
import csv
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from audit_camera_shadow import delivery, distribution


def resources(path):
    grouped = defaultdict(lambda: defaultdict(list))
    if path.exists():
        with path.open() as stream:
            for row in csv.DictReader(stream):
                for key in ("cpu_percent", "rss_bytes"):
                    if row[key]:
                        grouped[row["role"]][key].append(float(row[key]))
    return {
        role: {key: distribution(values) for key, values in cols.items()}
        for role, cols in grouped.items()
    }


def performance(run, telemetry=()):
    trial = run / "trial"
    audit = delivery(trial)
    out = dict(
        delivery=audit,
        host_processes=resources(run / "resources.csv"),
        nx_processes=resources(run / "nx/resources.csv"),
    )
    out["camera"] = json.loads((trial / "sensors.json").read_bytes())["counts"]
    path = trial / "shadow-transport.json"
    if not path.exists():
        return out
    stages = defaultdict(list)
    data = json.loads(path.read_bytes())
    for row in data:
        for name, ns in (
            ("compress", sum(row["compress_ns"])),
            ("socket_send", row["send_ns"]),
            ("nx_receive_and_restore", row["rx_to_pair_ns"]),
            ("restore_rgb", row["restore_ns"][0]),
            ("restore_depth", row["restore_ns"][1]),
            ("inference", row["inference_stages_ns"][1]),
            ("model_pipeline", row["inference_stages_ns"][-1]),
            ("verified_ack", row["start_to_ack_ns"]),
        ):
            stages[name].append(ns / 1e6)
        if len(row["inference_stages_ns"]) == 4:
            stages["preprocess"].append(row["inference_stages_ns"][0] / 1e6)
            stages["postprocess"].append(row["inference_stages_ns"][2] / 1e6)
        if "nx_metric_ns" in row:
            stages["nx_metric"].append(row["nx_metric_ns"] / 1e6)
    scenes = [r["nx_metric"] for r in data if "nx_metric" in r]
    if scenes:
        out["native_scenes"] = dict(
            processed=len(scenes),
            accepted=sum(s.get("accepted", False) for s in scenes),
            within_original_source_lifetime=sum(
                s.get("accepted", False)
                and s["source_ns"] <= s["now_ns"] < s["expires_ns"]
                for s in scenes
            ),
        )
    if scenes:
        # Map the actual Host consumption to the most recent completed physical
        # source on this run. Never compare timestamps from two clock domains.
        with sqlite3.connect(
            (trial / "native-ev.sqlite").resolve().as_uri() + "?mode=ro", uri=True
        ) as db:
            physics = list(
                db.execute("SELECT acquired_end,end FROM receipt ORDER BY acquired_end")
            )
        acquired_ends = [r[0] for r in physics]
        by_frame = {r["frame"]: r["nx_metric"] for r in data}
        at_consumption = 0
    for line in (trial / "shadow-observations.jsonl").read_text().splitlines():
        observation = json.loads(line)
        if scenes:
            scene = by_frame[observation["frame"]]
            i = bisect_right(acquired_ends, observation["consumed_ns"]) - 1
            if (
                i >= 0
                and scene.get("accepted")
                and scene["frame"] == observation["frame"]
            ):
                at_consumption += (
                    scene["source_ns"] <= physics[i][1] < scene["expires_ns"]
                )
        acquired = observation.get("physics_acquired_end_ns")
        if acquired is not None:
            stages["physical_to_pair_callback"].append(
                (observation["pair_callback_ns"] - acquired) / 1e6
            )
    if scenes:
        out["native_scenes"]["within_source_lifetime_at_host_consumption"] = (
            at_consumption
        )
    out["stages_ms"] = {k: distribution(v) for k, v in stages.items()}
    if not data or "nx_begin_ns" not in data[0]:
        return out
    start, end = (
        data[0]["nx_begin_ns"],
        data[-1].get("nx_metric_end_ns", data[-1]["nx_result_ns"]),
    )
    samples = defaultdict(list)
    timestamps = []
    for log in telemetry:
        for line in log.read_text().splitlines():
            row = json.loads(line)
            if not start <= row["ns"] <= end:
                continue
            timestamps.append(row["ns"])
            raw = row["raw"]
            for key, expr in (
                ("gpu_pct", r"GR3D_FREQ (\d+)%"),
                ("ram_mb", r"RAM (\d+)/"),
                ("power_mw", r"VDD_IN (\d+)mW"),
                ("junction_c", r"\btj@([0-9.]+)C"),
            ):
                if match := re.search(expr, raw):
                    samples[key].append(float(match[1]))
            if cpu := re.search(r"CPU \[([^\]]+)\]", raw):
                online = [int(x) for x in re.findall(r"(\d+)%", cpu[1])]
                if online:
                    samples["online_cpu_mean_pct"].append(sum(online) / len(online))
    out["board"] = dict(
        samples=len(timestamps),
        span_s=(end - start) / 1e9,
        first_offset_ms=(min(timestamps) - start) / 1e6 if timestamps else None,
        last_offset_ms=(end - max(timestamps)) / 1e6 if timestamps else None,
        **{k: distribution(v) for k, v in samples.items()},
    )
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run", type=Path)
    cli.add_argument("tegrastats", type=Path, nargs="*")
    args = cli.parse_args()
    print(json.dumps(performance(args.run, args.tegrastats), indent=2))
