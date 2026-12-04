"""Audit streamed Plant coverage and optional active-camera provenance."""

import argparse
from collections import defaultdict, deque
import csv
import gzip
import json
import math
import statistics
from pathlib import Path


def rows(path):
    with (gzip.open(path, "rt") if path.suffix == ".gz" else path.open()) as stream:
        yield from map(json.loads, stream)


def milliseconds(values):
    sample = sorted(values)
    if not sample:
        return None
    return {
        "count": len(sample),
        "mean": statistics.mean(sample) / 1e6,
        **{f"p{p}": sample[math.ceil(len(sample) * p / 100) - 1] / 1e6 for p in (50, 95, 99)},
        "max": sample[-1] / 1e6,
    }


def coverage(run, trace):
    with (run / "plant-stream.csv").open() as stream:
        timings = list(csv.DictReader(stream))
    committed = [row["receipt_frame"] for row in trace if row.get("receipt_frame")]
    ledger = run / "ev-ledger"
    receipts = sorted(int(p.stem.split("-")[1]) for p in ledger.glob("receipt-*.work"))
    boundaries = sorted(int(p.stem.split("-")[1]) for p in ledger.glob("boundary-*.bin"))
    published = [int(row["frame"]) for row in timings]
    if not committed or published != committed or receipts != committed:
        raise ValueError("Plant publication, original receipt or physical interval coverage")
    if boundaries not in (committed, committed + [committed[-1] + 1]):
        raise ValueError("Plant Actuation boundary coverage")
    samples = [int(row["samples"]) for row in timings]
    if any(not 9 <= count <= 11 for count in samples):
        raise ValueError("Plant integration grid")
    for suffix in ("commit", "ack"):
        settled = sorted(int(p.stem.split("-")[1]) for p in ledger.glob(f"ev-*.{suffix}"))
        if settled != committed:
            raise ValueError(f"durable Plant {suffix} coverage")
    wall_ns = trace[-1]["wall_end_ns"] - trace[0]["wall_begin_ns"]
    sim_ns = trace[-1]["native"]["now_ns"] - trace[0]["native"]["now_ns"]
    result = {
        "physical_intervals": len(committed),
        "actuation_boundaries": len(boundaries),
        "plant_batches": len(published),
        "plant_samples": sum(samples),
        "simulation_per_wall": sim_ns / wall_ns,
    }
    for name in ("prepare_ns", "settle_ns", "persist_ns"):
        result[name.removesuffix("_ns") + "_ms"] = milliseconds(int(r[name]) for r in timings)
    if "revisions" in timings[0]:
        result["actuation_revisions"] = sum(int(r["revisions"]) for r in timings)
    for name in timings[0]:
        if name.endswith("_fsync_ns"):
            result[name.removesuffix("_ns") + "_ms"] = milliseconds(int(r[name]) for r in timings)
    for name in ("intent_io", "receipt_io"):
        samples = [r[name] for r in trace if name in r]
        if samples:
            result[name + "_ms"] = {k.removesuffix("_ns"): milliseconds(r[k] for r in samples)
                                     for k in samples[0]}
    result["host_actuation_ready_ms"] = milliseconds(
        r["host_actuation_ready_ns"] for r in trace if "host_actuation_ready_ns" in r)
    result["physical_advance_ms"] = milliseconds(
        r["wall_receipt_ns"] - r["wall_advance_begin_ns"] for r in trace if r.get("receipt_frame"))
    return result


def camera(trial, trace, target):
    pairs = {r["frame"]: r for r in rows(trial / "metric-pairs.jsonl")}
    records = {}
    summary = None
    for record in rows(trial / "vision-active.jsonl"):
        if "frame" not in record:
            if summary is not None or "offered" not in record:
                raise ValueError("unexpected active-camera summary")
            summary = record
            continue
        frame, source = record["frame"], record["source_ns"]
        pair = pairs[frame]
        capture = record["capture"]
        if (
            frame in records
            or pair["source_ns"] != source
            or (capture["frame"], capture["source_ns"], capture["authority"]) != (frame, source, "sensor-only")
            or capture["expires_ns"] != source + 100_000_000
            or any(pair[field] != capture[field] for field in ("barrier_frame", "rgb_sensor", "depth_sensor"))
            or any(pair[kind]["sha256"] != record[f"{kind}_sha256"] for kind in ("rgb", "depth"))
        ):
            raise ValueError(f"Camera capture source or digest mismatch at frame {frame}")
        records[frame] = record
    if summary is None or summary["completed"] != len(records):
        raise ValueError("incomplete active-camera trace")
    accepted = {}
    claims = 0
    for row in rows(target):
        if "camera_claim" not in row:
            continue
        claims += 1
        frame = row["camera_admitted"]
        if frame is None:
            continue
        record = records[frame]
        if (
            frame in accepted
            or frame != row["camera_claim"]
            or row["clock"] != record["capture"]["clock"]
            or not record["capture"]["barrier_ns"] <= row["source_ns"] < record["capture"]["expires_ns"]
        ):
            raise ValueError(f"Camera ingress freshness or identity at frame {frame}")
        accepted[frame] = row["source_ns"]
    consumed = set()
    for row in trace:
        sample = row["native"].get("classical")
        scene = sample and sample["scene"]
        if scene and scene["status"] != 2:
            _, _, frame, source = scene["stamp"]
            if (frame not in accepted or scene["times"][:2] != [accepted[frame], source + 200_000_000]
                    or source != records[frame]["source_ns"]):
                raise ValueError(f"Planner scene does not bind to admitted camera frame {frame}")
            consumed.add(frame)
    return {
        "captured_pairs": len(pairs),
        "completed": len(records),
        "capture_summary": summary,
        "claims": claims,
        "admitted": len(accepted),
        "used_by_classical_planner": len(consumed),
        "admission_sim_age_ms": milliseconds(t - records[f]["source_ns"] for f, t in accepted.items()),
        "result_host_age_ms": milliseconds(r["host_age_ns"] for r in records.values()),
        "inference_total_ms": milliseconds(r["nx"]["infer_stages_ns"][-1] for r in records.values()),
    }


def socketcan(path):
    pending = defaultdict(deque)
    delays = defaultdict(list)
    with path.open() as stream:
        for row in csv.DictReader(stream):
            stage, event = row["stage"].rsplit("-", 1)
            wall = int(row["wall_ns"])
            key = stage, row["epoch"], row["role"], row["token"]
            if event == "sent":
                pending[key].append(wall)
            elif event == "received" and pending[key]:
                delta = wall - pending[key].popleft()
                if delta < 0:
                    raise ValueError("SocketCAN trace clock order")
                delays[stage].append(delta)
            else:
                raise ValueError(f"unexpected or unmatched SocketCAN event: {row['stage']}")
    if any(pending.values()) or set(delays) != {"socketcan-command", "socketcan-feedback"}:
        raise ValueError("incomplete bidirectional SocketCAN trace")
    return {stage: milliseconds(values) for stage, values in delays.items()}


def someip(directory):
    events = []
    for app in ("central", "front", "rear"):
        with (directory / f"{app}.someip.csv").open() as stream:
            for row in csv.DictReader(stream):
                # Readiness probes (0x10) and shutdown markers carry no owner message.
                if int(row["method"]) in (0, 0x10):
                    continue
                if row["event"] == "tx-unavailable":
                    raise ValueError("SOME/IP peer became unavailable")
                if row["event"] not in ("send-begin", "rx-queued"):
                    continue
                events.append((int(row["ns"]), app, row))
    pending = defaultdict(deque)
    delays = defaultdict(list)
    identity = ("method", "bytes", "crc", "owner_epoch", "owner_token", "owner_sender", "owner_receiver")
    for stamp, app, row in sorted(events, key=lambda event: event[0]):
        sending = row["event"] == "send-begin"
        zone = ("rear" if int(row["lane"]) >= 2 else "front") if app == "central" else app
        direction = "to-zone" if (app == "central") == sending else "to-central"
        key = zone, direction, *(row[field] for field in identity)
        if sending:
            pending[key].append(stamp)
        elif pending[key]:
            delays[zone, direction, row["method"]].append(stamp - pending[key].popleft())
        else:
            raise ValueError("unmatched SOME/IP ingress")
    if any(pending.values()) or {(zone, way) for zone, way, _ in delays} != {
        (zone, way) for zone in ("front", "rear") for way in ("to-zone", "to-central")
    }:
        raise ValueError("incomplete bidirectional SOME/IP trace")
    return {f"{zone}/{way}/0x{int(method):02x}": milliseconds(values)
            for (zone, way, method), values in sorted(delays.items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--target-control", type=Path)
    parser.add_argument("--socketcan", type=Path)
    parser.add_argument("--someip-dir", type=Path)
    args = parser.parse_args()
    trial = args.run / "trial"
    trace = []
    fields = ("wall_begin_ns", "wall_end_ns", "host_actuation_ready_ns",
              "wall_receipt_ns", "wall_advance_begin_ns", "intent_io", "receipt_io")
    for row in rows(trial / "trace.jsonl.gz"):
        entry = {field: row[field] for field in fields if field in row}
        if row.get("receipt"):
            entry["receipt_frame"] = int(row["receipt"]["frame"])
        entry["native"] = {"now_ns": row["native"]["now_ns"],
                           "classical": row["native"].get("classical") if args.target_control else None}
        trace.append(entry)
    result = coverage(args.run, trace)
    if args.target_control:
        result["camera"] = camera(trial, trace, args.target_control)
    if args.socketcan:
        result["socketcan_ms"] = socketcan(args.socketcan)
    if args.someip_dir:
        result["someip_ms"] = someip(args.someip_dir)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
