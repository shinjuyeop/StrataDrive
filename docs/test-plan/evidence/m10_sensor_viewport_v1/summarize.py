"""Summarize actual timely pedestrian packets and detector work from one 30s trial."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median


def summarize(run, received):
    cap = run / "capture"
    report = json.loads((cap / "paired/renderer/result.json").read_bytes())
    wire = json.loads(received.read_bytes())
    rows = {r["renderer_frame"]: r for r in report["inference"]}
    start = json.loads((cap / "native.json").read_bytes())["initial"]
    duration = report["endurance_seconds"]
    stop = start + duration * 10**9
    times = [
        f["received_ns"]
        for f in wire["frames"]
        if f["timing"] == "time_eligible"
        and any(d["class_id"] == 0 for d in rows[f["renderer_frame"]]["detections"])
    ]
    if (
        not times
        or times != sorted(set(times))
        or not start <= times[0] <= times[-1] < stop
    ):
        raise ValueError("missing or unordered native pedestrian receipts")
    bounds = [start, *times, stop]
    workloads = {}
    for name, slow in (("under_5ms", False), ("at_least_5ms", True)):
        group = [
            r for r in rows.values() if (r["stages_ms"]["small_car_crops"] >= 5) == slow
        ]
        if group:
            workloads[name] = dict(
                frames=len(group),
                worker_median_ms=median(
                    (r["end_ns"] - r["begin_ns"]) / 1e6 for r in group
                ),
                batch_and_postprocess_median_ms=median(
                    r["stages_ms"]["full_and_multiview"] for r in group
                ),
            )
    return dict(
        duration_s=duration,
        class_instances=dict(
            Counter(d["class_id"] for r in rows.values() for d in r["detections"])
        ),
        native_timely_pedestrian_packets=len(times),
        mean_timely_pedestrian_hz=len(times) / duration,
        timely_packets_per_5s=[
            sum(lo <= t < lo + 5_000_000_000 for t in times)
            for lo in range(start, stop, 5_000_000_000)
        ],
        longest_gap_including_window_edges_ms=max(
            b - a for a, b in zip(bounds, bounds[1:])
        )
        / 1e6,
        small_car_crop_stage_groups=workloads,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "received", "output"):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    args.output.write_text(
        json.dumps(summarize(args.run, args.received), indent=2) + "\n"
    )
