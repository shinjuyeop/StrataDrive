"""Compare the Host pose sender with the sealed physical journal, by frame.

All differences are in Host CLOCK_MONOTONIC. A send is local UDP submission,
not delivery to Central. Batched packets mark only the newest frame.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sqlite3

from audit_camera_shadow import distribution


def audit(trial):
    path = (trial / "native-ev.sqlite").resolve(strict=True)
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        frames = {n: (source, applied, acquired) for n, source, applied, acquired in db.execute(
            "SELECT frame, end, applied, acquired_end FROM receipt ORDER BY frame")}
    finally:
        db.close()
    if not frames:
        raise ValueError("empty physical journal")

    receipts = {}
    samples = {name: {} for name in ("imu", "gnss", "receipt", "sent")}
    counts = Counter()
    with (trial / "pose-timing.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            event = row["event"]
            number, stamp, start, end = (int(row[k]) for k in ("frame", "source_ns", "begin_ns", "end_ns"))
            if event not in (*samples, "blocked") or number not in frames or start > end:
                raise ValueError("unexpected pose timing event")
            source, applied, acquired = frames[number]
            if abs(source - stamp) > (1 if event in ("imu", "gnss") else 0):
                raise ValueError("physical timestamp mismatch")
            counts[event] += 1
            if event == "blocked":
                continue
            if number in samples[event]:
                raise ValueError("duplicate pose timing event")
            if event == "receipt":
                if acquired != start:
                    raise ValueError("physical acquisition mismatch")
                receipts[number] = end
            if event == "sent" and receipts.get(number) != start:
                raise ValueError("unmatched pose send")
            latency = (start if event in ("imu", "gnss") else end) - acquired
            if latency < 0 or acquired < applied:
                raise ValueError("pose time regression")
            samples[event][number] = latency / 1e6
    summary = {}
    for event, values in samples.items():
        if values:
            summary[event] = dict(distribution(values.values()), max_frame=max(values, key=values.get))
    return dict(physical_frames=len(frames), counts=dict(counts), acquisition_to_event_ms=summary,
                missing_receipts=len(frames) - len(receipts),
                missing_imu=len(frames) - len(samples["imu"]),
                frames_without_distinct_send=len(frames) - len(samples["sent"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    print(json.dumps(audit(parser.parse_args().trial), indent=2, allow_nan=False))
