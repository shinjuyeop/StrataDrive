"""Partition Classical release-to-submit time, including the first joint PLAN."""
import argparse
import json
from pathlib import Path

from audit_active_plan import milliseconds, rows
from audit_integrated import require
from audit_learned_worker import preparation_timing, reader_distribution


def analyze(plans):
    paths = []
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
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(rows(args.plans)), indent=2, allow_nan=False))
