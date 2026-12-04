"""Send sealed CARLA RGB/Depth records through the independently forwarded lanes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import gzip
import json
from pathlib import Path
import socket
import time

from m12_1b_transport import Codec
from vision import hash_bytes, sample_clock, send_capture
from wire import Capture, ClockBounds, PERCEPTION_AGE_NS, Session


def records(folder, count, *, select_frames=None):
    config = json.loads((folder / "metric-config.json").read_text())
    with (folder / "metric-pairs.jsonl").open() as stream:
        rows = [row for line in stream if "rgb" in (row := json.loads(line)) and "depth" in row]
    if not 0 < count <= len(rows):
        raise ValueError("insufficient sealed pairs")
    indices = [len(rows) // 2] if count == 1 else [i * (len(rows) - 1) // (count - 1) for i in range(count)]
    for idx in indices:
        row = rows[idx]
        if select_frames is not None and row["frame"] not in select_frames:
            continue
        stamp = Capture(config["episode"], config["ego"], row["rgb_sensor"], row["depth_sensor"],
                        row["frame"], row["source_ns"], row["barrier_frame"], row["barrier_source_ns"],
                        row["source_ns"] + PERCEPTION_AGE_NS, row["rgb_wall_ns"], row["depth_wall_ns"],
                        row["revision"], row["source_clock"])
        frames = []
        for kind in ("rgb", "depth"):
            entry = row[kind]
            if (entry["frame"], entry["source_ns"]) != (stamp.frame, stamp.source_ns):
                raise ValueError("sealed source metadata mismatch")
            with gzip.open(folder / entry["path"], "rb") as data:
                raw = data.read(2560 * 1536 * 4 + 1)
            if hash_bytes(raw) != entry["sha256"]:
                raise ValueError("sealed source byte hash mismatch")
            frames.append(raw)
        yield stamp, frames, row["detections"]


def connect(port):
    conn = socket.create_connection(("127.0.0.1", port), timeout=5)
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return conn


def clock_run(lane, count):
    rows = sample_clock(lane, min(count, 4))
    for _ in range(count - len(rows)):
        time.sleep(.35)
        rows.extend(sample_clock(lane, 1))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("vision_port", type=int)
    parser.add_argument("clock_port", type=int)
    parser.add_argument("library", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--clock-count", type=int, default=12)
    args = parser.parse_args()
    with args.output.open("x") as report, connect(args.clock_port) as clock, connect(args.vision_port) as video:
        clock_lane = Session(clock, args.run, "clock", 5)
        lane = Session(video, args.run, "vision", 5)
        with ThreadPoolExecutor(max_workers=1) as pool, Codec(args.library) as codec:
            observer = pool.submit(clock_run, clock_lane, 2 * args.clock_count)
            rows = [dict(send_capture(lane, codec, stamp, *planes), reference=reference)
                    for stamp, planes, reference in records(args.archive, args.count)]
            samples = observer.result()
        best = min(samples, key=lambda row: row["upper_ns"] - row["lower_ns"])
        interval = ClockBounds(best["lower_ns"], best["upper_ns"])
        result = dict(frames=rows, clock_samples=samples, best_clock_bounds=asdict(interval))
        json.dump(result, report, allow_nan=False)
        report.write("\n")


if __name__ == "__main__":
    main()
