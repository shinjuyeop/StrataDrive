"""Summarize the actual camera, detector and native timing for one sealed M10 trial."""
import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median

NS_PER_MS = 1_000_000


def distribution(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "median_ms": median(ordered) / NS_PER_MS,
        "p95_ms": ordered[ceil(.95 * len(ordered)) - 1] / NS_PER_MS,
        "max_ms": ordered[-1] / NS_PER_MS,
        "under_100ms": sum(value < 100 * NS_PER_MS for value in ordered),
    }


def measure(renderer, packets):
    rows = renderer["inference"]
    if len(rows) < 2 or any("error" in row for row in rows):
        raise ValueError("missing or failed inference")
    intervals = [b["original_acquisition_ns"] - a["original_acquisition_ns"]
                 for a, b in zip(rows, rows[1:])]
    arrivals = {p["renderer_frame"]: p["received_ns"] for p in packets["frames"]}

    # Optimistic continuity bound. Missing witnesses or closed gates can shorten it.
    spans = []
    for row in rows:
        begin = arrivals.get(row["renderer_frame"])
        end = row["original_acquisition_ns"] + 200 * NS_PER_MS
        if begin is None or end <= begin:
            continue
        if spans and begin <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([begin, end])

    def stage(start, finish):
        return distribution(row[finish] - row[start] for row in rows)

    report = {
        "acquisition_to_callback": stage("original_acquisition_ns", "callback_ns"),
        "callback_to_submit": stage("callback_ns", "worker_offer_ns"),
        "submit_to_worker": stage("worker_offer_ns", "begin_ns"),
        "submit_to_completion": stage("worker_offer_ns", "end_ns"),
        "worker_to_boxes": stage("begin_ns", "end_ns"),
        "acquisition_to_boxes": stage("original_acquisition_ns", "end_ns"),
        "acquisition_interval": distribution(intervals),
        "age_only_uninterrupted_upper_bound_ms": max((b - a) / NS_PER_MS for a, b in spans)
            if spans else 0,
        "availability_intervals": len(spans),
    }
    sent = [row["box_send_begin_ns"] - row["end_ns"] for row in rows
            if row.get("box_transport") == "sent" and "box_send_begin_ns" in row]
    if sent:
        report["box_completion_to_send"] = distribution(sent)
    detection_stages = {}
    for row in rows:
        for name, value in row.get("stages_ms", {}).items():
            detection_stages.setdefault(name, []).append(value * NS_PER_MS)
    report["detection_stages"] = {
        name: distribution(values) for name, values in detection_stages.items()
    }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("renderer", type=Path)
    parser.add_argument("wire", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(json.loads(args.renderer.read_bytes()),
                             json.loads(args.wire.read_bytes())), indent=2))
