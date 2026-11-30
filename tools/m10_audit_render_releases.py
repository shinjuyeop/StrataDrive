"""Replay the visual evidence that had reached native before each controller release."""

import argparse
from bisect import bisect_right
from collections import Counter
import csv
import json
from pathlib import Path

from m10_native_read_freshness import indexed, timing


def audit(run, wire):
    capture = run / "capture"
    read = lambda path: json.loads((capture / path).read_bytes())
    server = json.loads((run / "server.json").read_bytes())
    if not server.get("visual_witness"):
        raise ValueError("requires native controller release observation")
    with (capture / "native-perception.jsonl").open() as f:
        states = indexed([json.loads(line)["perception"] for line in f], "observed_wall_ns")
    loss = read("native-source-protection.json")["source_fault_ns"] if server.get("source_loss_protection") else 0
    handover=capture/"native-rejoin.json"
    committed=read("native-rejoin.json")["committed_ns"] if handover.exists() and (capture/"native-rejoined-stop.json").exists() else 0
    state_times = sorted(states)
    with (capture / "native-state-path.csv").open() as f:
        path = {int(r["service_begin_ns"]): int(r["proof_publish_ns"]) for r in csv.DictReader(f)}
    with (capture / "native.csv").open() as f:
        armed = {int(r["now"]): int(r["armed"]) for r in csv.DictReader(f)}
    renderer = read("paired/renderer/result.json")
    mapped = indexed(renderer["mapped"], "renderer_frame")
    boxes = indexed(renderer["inference"], "renderer_frame")
    comparisons=indexed(read("paired/source.json")["live_visual_comparisons"],"renderer_frame")
    packets = wire["frames"]
    arrivals = [p["received_ns"] for p in packets]
    if arrivals != sorted(set(arrivals)):
        raise ValueError("reordered native reads")
    start = read("native.json")["initial"]
    stop = start + renderer["endurance_seconds"] * 1_000_000_000
    reasons, fresh = Counter(), []
    last_begin = 0
    total = 0
    with (capture / "native-render-releases.csv").open() as f:
        for index, row in enumerate(csv.DictReader(f), 1):
            begin, end = int(row["service_begin_ns"]), int(row["checked_ns"])
            if (int(row["sequence"]) != index or not last_begin < begin <= end <= path[begin]
                    or armed[begin] != int(row["armed"])):
                raise ValueError("controller release is outside original native service")
            last_begin = begin
            si = bisect_right(state_times, begin) - 1
            poll = state_times[si] if si >= 0 else 0
            if committed and poll<committed<=begin:poll=0
            pi = bisect_right(arrivals, begin) - 1
            packet = packets[pi] if pi >= 0 else None
            frame = packet["renderer_frame"] if packet else 0
            if int(row["state_poll_ns"]) != poll or int(row["renderer_frame"]) != frame:
                raise ValueError("release used another state poll or detection")
            if not start <= begin <= end < stop:
                continue
            expected = "no_packet"
            if packet:
                expected = packet["timing"]
                visual=int(row.get("visual_received_ns",packet["visual_received_ns"]))
                if visual:
                    comparison=comparisons[frame]
                    if not (packet["sampled"] and comparison["sent"] and comparison["outcome"]=="matched"
                            and comparison["compared_ns"]<=visual<=begin):
                        raise ValueError("release lacks earlier independently matched visual receipt")
                if expected == "time_eligible":
                    expected = ("retired_epoch" if packet.get("epoch",42)!=(43 if committed and begin>=committed else 42) else
                                "visual_unverified" if not visual else
                                timing(dict(states[poll], observed_wall_ns=end), boxes[frame], mapped[frame], server.get("scene_age_ms",100)*1_000_000))
            if packet and loss and loss <= begin:
                expected = "transport_unavailable"
            if row["outcome"] != expected:
                raise ValueError(f"release {index}: recorded {row['outcome']}, reconstructed {expected}")
            total += 1
            reasons[expected] += 1
            if expected == "time_eligible":
                fresh.append(dict(release=index, renderer_frame=frame, armed=bool(armed[begin]),
                                  service_begin_ns=begin, checked_ns=end,
                                  acquisition_age_ms=(end-boxes[frame]["original_acquisition_ns"])/1e6,
                                  detections=packet["detections"]))
    if not total:
        raise ValueError("no controller releases in live window")
    return dict(scope="Witness and deadline checks at original controller releases. Native stop admissions are audited separately.",
                releases=total, outcomes=dict(reasons), timely_releases=len(fresh),
                armed_nonempty_releases=sum(v["armed"] and v["detections"]>0 for v in fresh),
                unique_timely_frames=len({v["renderer_frame"] for v in fresh}), fresh=fresh)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "wire", "output"):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    result = audit(args.run, json.loads(args.wire.read_bytes()))
    with args.output.open("x") as f:
        json.dump(result, f, allow_nan=False, indent=2)
        f.write("\n")
