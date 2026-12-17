"""Partition Classical release-to-submit time, including the first joint PLAN."""
import argparse
import csv
import json
from pathlib import Path

from audit_active_plan import milliseconds, rows
from audit_integrated import require
from audit_learned_worker import preparation_timing, reader_distribution


def history_timing(trace):
    """Count overlapping process GC time without treating it as reader CPU time."""
    samples = trace["samples"]
    start, end = samples["begin"][0], samples["end"][0]
    overlap = previous = 0
    require(isinstance(trace["collections"], list), "missing collection events")
    for event in trace["collections"]:
        require(isinstance(event, (list, tuple)) and len(event) == 3 and
                all(type(v) is int for v in event), "invalid collection event")
        a, b, generation = event
        require(previous <= a <= b and a < end and b > start and 0 <= generation <= 2,
                "unrelated collection event")
        overlap += min(end, b) - max(start, a)
        previous = b
    row = {"gc_overlap": overlap}
    require(("decoded" in trace) == ("plan_read" in samples), "missing or unexpected PLAN decode")
    if "decoded" in trace:
        decoded = trace["decoded"]
        require(isinstance(decoded, (list, tuple)) and len(decoded) == 2 and
                all(type(v) is int for v in decoded), "invalid decode counter")
        for i, suffix in enumerate(("_elapsed", "_cpu")):
            a, b = samples["plan_read"][i], samples["snapshot"][i]
            require(a <= decoded[i] <= b, "decode outside native PLAN")
            row["decode"+suffix] = decoded[i]-a
            row["after_decode"+suffix] = b-decoded[i]
    return row


def analyze(plans):
    paths = []
    history = []
    previous = 0
    for plan in plans:
        slot, received, submitted = (plan[k] for k in ("slot", "received", "native_submit_ns"))
        joint = plan["joint_snapshot"]
        require(type(joint) is bool and all(type(x) is int for x in (slot, received, submitted))
                and previous < slot <= received <= submitted and (joint or slot == received),
                "inconsistent Classical release")
        previous = slot
        # Only the joint path can start before the tap reader's received stamp.
        trace = plan["classical_preparation"]
        reader = preparation_timing(dict(received=slot, native_submit_ns=submitted,
                                         preparation_timing=trace, latest_loc_frame=plan["latest_loc_frame"]))
        if "collections" in trace or "decoded" in trace:
            require("collections" in trace, "incomplete history timing")
            history.append(history_timing(trace))
        if "reused" in reader["elapsed_ns"]:
            reader["source"] = "reused"
        if joint:
            require(trace["samples"]["snapshot"][0] <= received and reader["source"] in ("pose", "native"),
                    "missing joint lookup")
        paths.append(dict(slot=slot, joint=joint, received=received, reader=reader,
                          receive_to_native_ns=submitted-slot))
    require(paths, "empty planning log")
    report = reader_distribution(paths)
    report["slot_to_submit_ms"] = milliseconds([p["receive_to_native_ns"] for p in paths])
    slowest = report["slowest"]
    slowest["slot_to_submit_ns"] = slowest.pop("receive_to_native_ns")
    report["joint"] = sum(p["joint"] for p in paths)
    if history:
        require(len(history) == len(paths), "mixed history timing")
        report["history_ms"] = {key: milliseconds([r[key] for r in history if key in r])
                                for key in sorted(set().union(*history))}
        report["during_gc"] = sum(r["gc_overlap"] > 0 for r in history)
    return report


def final_join(plans, pipeline):
    """Check for a gap even at zero scheduling cost, on the NX clock only."""
    require(len(plans) >= 2, "missing predecessor")
    prior, last = plans[-2:]
    end = last["prior_offer_expiry_ns"]
    require(prior["active_offered"] and prior["active_reference"][4] == end == prior["scene_expiry"]
            and prior["scene"][:2] == last["scene"][:2]
            and prior["scene"][2] < last["scene"][2], "expected consecutive offers at scene boundary")
    frame, source, accepted, ready = last["native_metric_ack"]
    require(accepted and [frame, source] == last["raw_scene"][2:] and frame == last["scene"][2]
            and prior["slot"] < ready <= last["slot"] <= last["native_decision"], "metric ACK mismatch")
    n = last["pose"][2]
    sent = {}
    for row in pipeline:
        k = int(row["frame"])
        if row["event"] == "sent" and k in (n-1, n):
            require(k not in sent, "ambiguous pose")
            sent[k] = tuple(int(row[name]) for name in ("imu_ns", "source_ns", "end_ns"))
    require(len(sent) == 2, "missing adjacent pose")
    imu, prev_source, prev_send = sent[n-1]
    current, pose, send = sent[n]
    require(0 < imu == prev_source <= prev_send <= ready and imu < current == pose <= send
            and current == last["pose_sources_ns"][0] == last["pose"][3] <= last["slot"]
            and last["pose"][:2] == last["scene"][:2], "unmatched IMU or pose")
    # The IMU has 20 ms from acquisition. A release commits to the full 10 ms decision window.
    latest = imu + 20_000_000 - 10_000_000
    return dict(frame=frame, last_pose=n, previous_imu_ns=imu, next_imu_ns=current,
                ready_ns=ready, prior_expiry_ns=end, last_possible_release_ns=latest,
                ready_after_imu_window_ns=ready-latest, next_imu_after_expiry_ns=current-end,
                source_gap_ns=current-imu, ready_to_slot_ns=last["slot"]-ready,
                decision_after_expiry_ns=last["native_decision"]-end,
                no_overlap=ready > latest and current >= end)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", type=Path)
    parser.add_argument("--pose-pipeline", type=Path, help="check the final scene transition against NX IMU timing")
    args = parser.parse_args()
    plans = list(rows(args.plans))
    report = analyze(plans)
    if args.pose_pipeline:
        with args.pose_pipeline.open() as pipeline:
            report["final_join"] = final_join(plans, csv.DictReader(pipeline))
    print(json.dumps(report, indent=2, allow_nan=False))
