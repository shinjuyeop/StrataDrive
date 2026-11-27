"""Check the fixed Host power cap against the actual native and physics clocks."""
import argparse
import csv
import gzip
import json
from pathlib import Path


def verify(trial, capture, samples):
    events = [json.loads(line) for line in (trial / "power.jsonl").read_text().splitlines()]
    if [event["event"] for event in events] != ["OWNER", "APPLIED", "RESTORED"]:
        raise ValueError("incomplete power lease")
    _, applied, restored = events
    native = json.loads((capture / "native.json").read_bytes())
    stop = json.loads((capture / "result.json").read_bytes())["gpu_irq_after_stop"]["end_ns"]
    with gzip.open(capture / "trace.jsonl.gz", "rt") as stream:
        receipts = [json.loads(line)["receipt"] for line in stream]
    start = native["initial"]
    first = int(receipts[0]["physics_acquisition_begin_ns"])
    last = int(receipts[-1]["physics_acquisition_end_ns"])
    if not (applied["wall_ns"] <= start <= first <= last <= stop <= restored["wall_ns"]):
        raise ValueError("lease does not span native and physical operation")
    original = int(applied["original"]["max_perf_pct"])
    if original != 100 or applied["maximum_percent"] != 70 or restored["maximum_percent"] != original:
        raise ValueError("wrong cap or restoration")
    with samples.open() as stream:
        rows = [(int(r["monotonic_ns"]), int(r["max_perf_pct"])) for r in csv.DictReader(stream)]
    if not rows or rows[0][0] >= applied["wall_ns"] or rows[-1][0] < restored["wall_ns"] or rows[0][1] != original:
        raise ValueError("sampling does not cover application and restoration")
    if any(a[0] >= b[0] for a, b in zip(rows, rows[1:])):
        raise ValueError("nonmonotonic sampling")
    before = max(i for i, row in enumerate(rows) if row[0] <= start)
    after = next(i for i, row in enumerate(rows) if row[0] >= stop)
    window = rows[before:after + 1]
    if any(cap != 70 for _, cap in window) or rows[-1][1] != original:
        raise ValueError("unexpected cap readback")
    return dict(applied_ns=applied["wall_ns"], native_start_ns=start,
                first_acquisition_begin_ns=first, last_acquisition_end_ns=last,
                post_stop_ns=stop, restored_ns=restored["wall_ns"],
                physical_receipts=len(receipts), cap_percent=70,
                verified_samples=len(window), max_sample_gap_ns=max(
                    b[0] - a[0] for a, b in zip(window, window[1:])),
                restored_percent=rows[-1][1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("trial", "capture", "samples"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.trial, args.capture, args.samples), indent=2))
