"""Partition Classical release-to-submit time, including the first joint PLAN."""
import argparse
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(rows(args.plans)), indent=2, allow_nan=False))
