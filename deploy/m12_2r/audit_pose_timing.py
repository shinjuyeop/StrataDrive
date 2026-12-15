"""Compare the Host pose sender with the sealed physical journal, by frame.

All differences are in Host CLOCK_MONOTONIC. A send is local UDP submission,
not delivery to Central. Batched packets mark only the newest frame.
"""
import argparse
from collections import Counter
import csv
from itertools import chain
import json
from pathlib import Path
import sqlite3
import struct

from audit_camera_shadow import distribution


def settled_timing(path, db, receipts):
    """Match every local packet and its consumption to the sealed native journal."""
    owner, = db.execute("SELECT run, session, actor FROM session")
    packet = struct.Struct("=36sI6Q32sQ")
    publish, delivery, processing = [], [], []
    last = None
    with path.open("rb") as stream:
        for n, end, acquired, omega in db.execute(
                "SELECT frame, end, acquired_end, omega FROM receipt ORDER BY frame"):
            raw = stream.read(packet.size)
            if len(raw) != packet.size:
                raise ValueError("missing settled pose packet")
            run, version, session, actor, frame, stamp, source, sent, wheels, read = packet.unpack(raw)
            if (version != 1 or (run.decode("ascii"), session, actor) != owner or
                    (frame, stamp, source, wheels) != (n, end, acquired, omega)):
                raise ValueError("settled pose differs from EV journal")
            if ((last is not None and n != last + 1) or
                    not 0 < acquired <= sent <= read <= receipts.get(n, 0)):
                raise ValueError("settled pose order or consumption mismatch")
            last = n
            publish.append((sent - acquired) / 1e6)
            delivery.append((read - sent) / 1e6)
            processing.append((receipts[n] - read) / 1e6)
        if last is None or stream.read(1) or len(receipts) != len(publish):
            raise ValueError("settled pose extent mismatch")
    return dict(matched=len(publish), acquisition_to_publish_ms=distribution(publish),
                publish_to_read_ms=distribution(delivery), read_to_consumed_ms=distribution(processing))


def reader_timing(path, frames, receipts):
    """Reconcile each consumed prefix with a completed positional read."""
    durations = {k: [] for k in ("wait", "index", "read_decode", "thread_cpu")}
    empty_index = []
    slowest_empty = None
    last = previous = empty = pending = reads = 0
    first = min(frames)
    with path.open(newline="") as stream:
        source = csv.DictReader(stream)
        current = next(source, None)
        for following in chain(source, [None]):
            if current is None:
                raise ValueError("empty pose reader timing")
            row, current = current, following
            after, size, wait, begin, index, end, cpu = (
                int(row[k]) for k in ("after", "rows", "wait_ns", "begin_ns", "index_ns", "end_ns", "cpu_ns"))
            if not (previous <= wait <= begin <= index <= end and cpu >= 0 and 0 <= size <= 16):
                raise ValueError("invalid pose read timing or extent")
            if after != last or (last and receipts[last] > wait):
                raise ValueError("pose reader skipped or reused a consumed frame")
            previous = end
            if not size:
                empty += 1
                # A poll can return no rows while the next frame is acquired.
                # Keep its elapsed time separate from successful prefix reads.
                empty_index.append((index - begin) / 1e6)
                if slowest_empty is None or index - begin > slowest_empty["index_ns"]:
                    slowest_empty = dict(after=after, begin_ns=begin, index_ns=index - begin,
                                         end_ns=end, read_cpu_ns=cpu)
                continue
            reads += 1
            for key, ns in (("wait", begin - wait), ("index", index - begin),
                            ("read_decode", end - index), ("thread_cpu", cpu)):
                durations[key].append(ns / 1e6)
            start = after + 1 if after else first
            for number in range(start, start + size):
                if number not in frames or frames[number][2] > index:
                    raise ValueError("read before physical acquisition")
            # An IMU or expected GNSS sample can still be pending. Only
            # receipts logged in this iteration have actually been consumed.
            at = receipts.get(start)
            if at is None or (following and at > int(following["wait_ns"])):
                pending += 1
                continue
            if at < end:
                raise ValueError("pose consumed before read completion")
            for number in range(start, start + size):
                if receipts.get(number) != at:
                    break
                last = number
            if last != start + size - 1:
                pending += 1
    if (last - first + 1 if last else 0) != len(receipts):
        raise ValueError("unmatched pose read")
    return dict(nonempty_reads=reads, empty_reads=empty, partial_reads=pending,
                empty_index_ms=distribution(empty_index), slowest_empty=slowest_empty,
                latency_ms={k: distribution(v) for k, v in durations.items()})


def gc_timing(path, frames, slowest):
    """Report collector overlap, without attributing all concurrent work to GC."""
    durations = {i: [] for i in range(3)}
    first, last = frames[min(frames)][2], frames[max(frames)][2]
    overlap = 0
    if slowest:
        start = frames[slowest["max_frame"]][2]
        stop = start + round(slowest["max"] * 1e6)
    previous = 0
    pending = None
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            generation, at = int(row["generation"]), int(row["wall_ns"])
            if generation not in durations or at < previous:
                raise ValueError("invalid GC timing")
            if row["phase"] == "start" and pending is None:
                pending = generation
            elif row["phase"] == "stop" and pending == generation:
                # The sender remains alive through trace export. Keep those
                # later collections out of the physical run distribution.
                if at >= first and previous <= last:
                    durations[generation].append((at - previous) / 1e6)
                if slowest:
                    overlap += max(0, min(stop, at) - max(start, previous))
                pending = None
            else:
                raise ValueError("unmatched GC timing")
            previous = at
    if pending is not None:
        raise ValueError("unfinished GC timing")
    return dict(during_acquisition_ms={str(k): dict(samples=len(v), **distribution(v))
                                  for k, v in durations.items() if v},
                slowest_send_overlap_ms=overlap / 1e6 if slowest else None)


def audit(trial):
    report = trial / "result.json"
    settled = trial / "pose-settled.bin"
    if report.is_file():
        source = json.loads(report.read_text()).get("pose_source")
        if source not in (None, "settled-plant-v1") or (source is not None) != settled.is_file():
            raise ValueError("settled pose source and evidence disagree")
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
    result = dict(physical_frames=len(frames), counts=dict(counts), acquisition_to_event_ms=summary,
                  missing_receipts=len(frames) - len(receipts),
                  missing_imu=len(frames) - len(samples["imu"]),
                  frames_without_distinct_send=len(frames) - len(samples["sent"]))
    if (trial / "pose-gc.csv").exists():
        result["gc"] = gc_timing(trial / "pose-gc.csv", frames, summary.get("sent"))
    if (trial / "pose-reader.csv").exists():
        result["reader"] = reader_timing(trial / "pose-reader.csv", frames, receipts)
    if settled.exists():
        if "reader" in result:
            raise ValueError("ambiguous live pose source")
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            result["settled"] = settled_timing(settled, db, receipts)
        finally:
            db.close()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    print(json.dumps(audit(parser.parse_args().trial), indent=2, allow_nan=False))
