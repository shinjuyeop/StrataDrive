"""Reconcile consecutive S01 misses with both neighbours, without changing authority."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from audit_s01_follow import projected_box
from audit_s01_obstacle import car_geometry, require


def receipts(path, frames):
    times = {}
    with path.open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] == "receipt" and int(row["frame"]) in frames:
                frame = int(row["frame"])
                require(frame not in times, "duplicate receipt")
                times[frame] = int(row["source_ns"])
    require(times.keys() == set(frames), "missing receipt")
    return times


def authority(plans, run_id, scene, receipt_ns):
    # A planner offer may be shorter than the original scene. A new clock
    # origin, another run or a later deadline cannot renew that authority.
    frame, source = scene["frame"], scene["source_ns"]
    deadline = receipt_ns + scene["expires_ns"] - source
    ends = []
    for r in plans:
        if not r.get("scene") or r["scene"][2] != frame or not r.get("active_reference"):
            continue
        ref = r["active_reference"]
        require(r["run"] == run_id and r["raw_scene"][2:] == [frame, source]
                and r["scene"][3] == receipt_ns and r["scene_expiry"] == deadline
                and ref[8:10] == [receipt_ns, deadline], "scene identity or clock changed")
        require(receipt_ns <= ref[3] < ref[4] <= deadline, "invalid offer interval")
        if r["active_offered"]:
            ends.append(ref[4])
    require(ends, "no offer from preceding observation")
    return deadline, max(ends)


def gap_packets(trial, miss, count):
    require(count >= 1, "expected a positive miss count")
    frames = range(miss - 7, miss + 7 * (count + 1), 7)
    packets = [p for p in json.loads((trial / "shadow-transport.json").read_bytes())
               if frames[0] <= p["frame"] <= frames[-1]]
    require(len(packets) == count + 2 and all(p["frame"] == frame for p, frame in zip(packets, frames)),
            "broken S01 cadence")
    require(packets[0]["detections"] and packets[-1]["detections"], "gap not bracketed by detections")
    for empty in packets[1:-1]:
        require(not empty["detections"] and empty["nx_metric"]["detector_empty"], "not consecutive misses")
        for kind in ("rgb", "depth"):
            raw = (trial / "loss-pairs" / f"{empty['frame']}-{kind}.bgra").read_bytes()
            require(len(raw) == 960*576*4 and hashlib.sha256(raw).hexdigest() == empty[kind+"_sha256"],
                    "capture digest mismatch")
    return packets


def audit(run, miss, *, count=1):
    trial = run / "trial"
    meta = json.loads((trial / "result.json").read_bytes())
    target = meta["obstacle"]["target"]
    require(str(target["id"]) == meta["binding"]["fixture_lead_actor"], "wrong lead")
    packets = gap_packets(trial, miss, count)
    frames = [p["frame"] for p in packets]
    previous, following = packets[0], packets[-1]

    # Compare only NX monotonic times. Simulation supplies the duration.
    sources = receipts(run / "nx/pose-pipeline.csv", frames)
    with (run / "nx/live-plan.jsonl").open() as plans:
        deadline, offer_end = authority(map(json.loads, plans), meta["binding"]["run"],
                                        previous["nx_metric"], sources[frames[0]])
    from audit_m11_metric_world import iou

    samples = []
    car_geometry(run, lead_log=samples)
    physical = {s["frame"]: s for s in samples}
    rows = []
    for p in packets:
        scene, frame = p["nx_metric"], p["frame"]
        require(scene["accepted"] and scene["frame"] == frame and scene["source_ns"] == p["source_ns"]
                and p["model_sha256"] == previous["model_sha256"], "different scene or model")
        require(sources[frame] <= p["nx_begin_ns"] <= p["nx_inference_end_ns"] <= p["nx_metric_end_ns"],
                "NX stage order")
        gt = projected_box(physical[frame], target["vertices"])
        rows.append(dict(frame=frame, simulation_ns=p["source_ns"], sampling=p["sampling_step"],
                         boxes=[dict(label=c, score=s, box=b, lead_iou=iou(gt, b))
                                for c, s, b in p["detections"]],
                         tracks=[{k: t[k] for k in ("id", "class_id", "status", "reason", "range_m", "observations")}
                                 for t in scene["tracks"] if t["frame"] == frame],
                         host_send_ms=p["send_ns"]/1e6, host_ack_ms=p["start_to_ack_ns"]/1e6,
                         nx_inference_ms=p["inference_stages_ns"][-1]/1e6,
                         nx_metric_age_ms=(p["nx_metric_end_ns"] - sources[frame])/1e6,
                         prior_scene_remaining_ms=(deadline - p["nx_metric_end_ns"])/1e6))
    return dict(run=meta["binding"]["run"], lead=target["id"], frames=rows,
                original_scene_ms=(deadline - sources[frames[0]])/1e6,
                last_offer_end_ns=offer_end, scene_end_ns=deadline,
                next_metric_before_offer_end=following["nx_metric_end_ns"] < offer_end)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("miss", type=int)
    parser.add_argument("--count", type=int, default=1, help="consecutive empty observations starting at miss")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.miss, count=args.count), allow_nan=False, indent=2))
