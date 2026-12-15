"""Replay one three-slot input boundary from the original localization stream.

This tests the fixed-grid input selector only. Preserve the recorded scene
and observation times. No plan, authority or physical outcome is credited.
"""
import argparse
import json
from pathlib import Path

from audit_active_plan import rows
from audit_integrated import require
from audit_pose_pipeline import fixed_slot_receipts, stages
from live_planning import PLAN_SLOT_NS, PendingPoses, ordered_grid_pose, project_live_pose
from nx_metric_shadow import NativeMetricShadow


def replay(run, sequence, executable):
    nx, trial = run / "nx", run / "trial"
    binding = json.loads((trial / "result.json").read_text())["binding"]
    return replay_inputs(nx, trial, binding, sequence, executable)


def replay_inputs(nx, trial, binding, sequence, executable):
    owner, session = binding["run"], int(binding["session"])
    actor, epoch = int(binding["actor"]), int(binding["application"])
    events, _, _ = stages(nx / "pose-pipeline.csv")
    before, current, after = [r for r in rows(nx / "live-plan.jsonl")
                              if sequence - 1 <= r["learned_sequence"] <= sequence + 1]
    original = [before, current, after]
    slot, n = current["slot"], current["pose"][2]
    require(all(r["run"] == owner and r["epoch"] == epoch and r["slot"] == slot + i * PLAN_SLOT_NS
                for i, r in enumerate(original, -1)), "grid owner or period mismatch")
    require([r["pose"][2] for r in original] == [n - 2, n, n] and
            current["latest_loc_frame"] == n and before["scene"] == current["scene"] and
            current["scene"] != after["scene"] and current["classical_reason"] == 0 and
            not current.get("pair_input_frame") and not current.get("pose_deferral"),
            "expected a skipped pose then a repeated pose across a scene change")
    fixed_slot_receipts(original, events)
    ack = current["native_metric_ack"]
    require(ack and ack[2] and ack[3] <= slot and current["raw_scene"][2:] == ack[:2] and
            current["scene"][2] == ack[0], "scene admission mismatch")
    frames = {j: (e["receipt"]["source_ns"], owner, session, epoch, actor, e["receipt"]["end_ns"])
              for j, e in events.items() if "receipt" in e and j <= n}
    pending = PendingPoses()
    metric = NativeMetricShadow(executable)
    try:
        for meta in rows(trial / "localization-sensors.jsonl"):
            require((meta["run"], int(meta["session"]), int(meta["ego"])) == (owner, session, actor),
                    "localization owner mismatch")
            for sample in meta["poses"]:
                j, stamp = sample[:2]
                if j <= metric.last_pose:
                    continue
                metric.push(dict(meta, poses=[sample]))
                if j in (n - 1, n):
                    snap = metric.snapshot()
                    require(snap and snap[0]["pose"]["stamp"][2:] == [j, stamp] and
                            events[j]["first_snapshot"]["source_ns"] == stamp, "wrong native pose")
                    pending.remember(snap)
                if j == n:
                    break
            if metric.last_pose == n:
                break
        require(metric.last_pose == n and n - 1 in pending.items and n in pending.items,
                "missing native localizations")
    finally:
        metric.close()

    # The original valid Classical candidate establishes scene availability.
    # Only its stamp is used. Do not simulate tracks or a new admission.
    context = dict(snap[0], scene=dict(stamp=current["raw_scene"], status=1)), snap[1], snap[2]
    projected = project_live_pose(context, frames, epoch, slot)
    require(projected and projected["stamp"] == current["pose"] and
            projected["sources"] == current["pose_sources_ns"], "original source mismatch")
    sent = events[n - 1]["sent"]["end_ns"]
    udp = events[n]["udp"]["begin_ns"]
    previous = (epoch, before["slot"], n - 2, before["scene"][2])
    chosen = ordered_grid_pose(context, pending, frames, epoch, slot, previous,
                               (n, udp, (n - 1, sent)), current["received"])
    pose = project_live_pose(chosen, frames, epoch, slot)
    require(pose and pose["stamp"][2] == n - 1, "no intervening pose eligible")
    changed = dict(current, pose=pose["stamp"], pose_sources_ns=pose["sources"], grid_successor=n)
    audit = fixed_slot_receipts([before, changed, after], events)
    return dict(run=owner, sequence=sequence, original=[n - 2, n, n], replay=[n - 2, n - 1, n],
                scene_frames=[r["scene"][2] for r in original], sources_ns=pose["sources"],
                offered_before_slot_ns=slot - sent, successor_udp_after_slot_ns=udp - slot,
                imu_margin_at_recorded_decision_ns=pose["sources"][0] + 20_000_000 - current["native_decision"],
                input_audit=audit, scope="localization_and_input_selection_only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("sequence", type=int)
    parser.add_argument("--metric-executable", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(replay(args.run, args.sequence, args.metric_executable), indent=2, allow_nan=False))
