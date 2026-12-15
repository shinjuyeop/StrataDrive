"""Bind the common IMU interruption to a moving Learned command and the original Host clock."""
import csv
import math

from audit_active_boundary import central_requests, command_parent
from audit_active_plan import rows as lines
from audit_integrated import require
from audit_pose_pipeline import controller, stages


def csv_rows(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def check_drops(drops, after, receipts):
    """Bound the first missing delivery by arrival and exclusion at the same callback."""
    require(after > 0 and drops and receipts, "missing requested IMU interruption")
    first = int(drops[0]["frame"])
    require(first == min(receipts) + after and first in receipts and
            first + len(drops) > max(receipts), "missing physical IMU tail")
    previous = 0
    for i, drop in enumerate(drops):
        frame = int(drop["frame"])
        arrived, dropped = int(drop["arrived_ns"]), int(drop["dropped_ns"])
        require(int(drop["callback"]) == after + i + 1 and frame == first + i and
                previous < arrived <= dropped and
                all(math.isfinite(float(drop[k])) for k in ("accel_x", "yaw_rate")),
                "nonconsecutive IMU interruption")
        receipt = receipts.get(frame)
        if receipt is not None:
            require(abs(round(receipt["simulation_end_seconds"] * 1e9) - int(drop["source_ns"])) <= 1 and
                    int(receipt["wall_applied_ns"]) <= arrived, "unbound IMU callback")
        previous = dropped
    return first, int(drops[0]["arrived_ns"]), int(drops[0]["dropped_ns"])


def evidence(run, binding, physical, after, ticks):
    trial = run / "trial"
    require((run / "planner-authority-profile.txt").read_text().strip() == "learned" and
            not (trial / "native-injection.csv").exists() and not (run / "sensor-loss.txt").exists(),
            "expected a single common-input failure in Learned Active SIL")
    receipts = {int(r["frame"]): r for r in physical}
    require(len(receipts) == len(physical) == ticks and all(
        int(r["frame"]) == int(physical[0]["frame"]) + i and
        all(str(r[k]) == str(binding[k]) for k in ("run", "actor", "session", "application"))
        for i, r in enumerate(physical)), "different or missing physical source")
    drops = list(csv_rows(trial / "imu-loss.csv"))
    first, start, end = check_drops(drops, after, receipts)
    accepted = [int(r["frame"]) for r in csv_rows(trial / "pose-timing.csv") if r["event"] == "imu"]
    require(accepted == list(range(min(receipts), first)), "unexpected IMU coverage on direct pose input")
    before = beyond = 0
    for meta in lines(trial / "localization-sensors.jsonl"):
        require(meta["run"] == binding["run"] and int(meta["ego"]) == int(binding["actor"])
                and int(meta["session"]) == int(binding["session"]), "wrong camera barrier")
        for frame, _, imu, *_ in meta["poses"]:
            if frame >= first:
                require(imu is None, "IMU still present on camera barrier")
                beyond += 1
            elif imu is not None:
                before += 1
    require(before and beyond, "missing barrier coverage across IMU interruption")
    detection, = csv_rows(trial / "native-detection.csv")
    detected = int(detection["detected_host_ns"])
    boundary, = csv_rows(trial / "native-first-boundary.csv")
    last = int(boundary["last_frame"])
    require(first <= last and last + 1 in receipts and boundary["predicate"] in ("NX_authority", "CARLA_server_trip") and
            int(boundary["at_ns"]) == detected and
            int(receipts[last + 1]["original_actual"].get("host_protection_selected_ns", 0)) == detected,
            "different protection boundary")
    if boundary["predicate"] == "CARLA_server_trip":
        # An unrelated CARLA trip is not evidence of a sensor timeout.
        failed = receipts[last + 1]
        preview = [c for c in failed["normal_gate_checks"] if c["phase"] == "preview"]
        require(preview and all(c["reason"] == "native_command_interval_or_causal" for c in preview)
                and int(receipts[last]["clock_applied_cap_ns"]) <
                int(failed["wall_release_ns"]) + int(binding["model_step_ns"]), "unrelated server trip")
    motion = receipts[first]
    roots = central_requests(run, binding)
    parents = [command_parent(raw, i, int(binding["application"]), roots)
               for i, raw in enumerate(motion["original_actual"]["native"]["commands"])]
    require(len(parents) == 3 and len({p["request_ns"] for p in parents}) == 1 and
            parents[0]["plan"][1] == 4302, "missing physical Learned 4302 authority at interruption")
    nx = run / "nx"
    frames, _, _ = stages(nx / "pose-pipeline.csv")
    _, ages = controller(csv_rows(nx / "central-1.events.csv"), frames, int(binding["application"]))
    stale = [a for a in ages if first <= a["physical_frame"] <= last and "imu" in a["stale"]]
    require(stale and max(roots) < stale[0]["check_ns"], "missing Controller IMU age rejection")
    return start, end, detected, motion, dict(first_drop=first, last_normal=last, dropped=len(drops),
            first_rejection=stale[0], rejected=len(stale),
            callbacks_before_loss=after, observed_before=before, observed_without_imu=beyond,
            plan=parents[0]["plan"], request_ns=parents[0]["request_ns"], trigger=boundary["predicate"])
