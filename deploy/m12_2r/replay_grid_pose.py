"""Replay one three-slot input boundary from the original localization stream.

Optionally replay the native Classical gate for recorded empty scenes.
Neither replay establishes live admission, authority or physical motion.
"""
import argparse
import json
import math
from pathlib import Path
import subprocess

from audit_active_plan import rows
from audit_integrated import require
from audit_pose_pipeline import fixed_slot_receipts, stages
from audit_m11_classical import replay_input
from live_planning import (PLAN_SLOT_NS, PendingPoses, admitted_snapshot, late_grid_pose,
                           ordered_grid_pose, project_live_pose)
from nx_metric_shadow import NativeMetricShadow


def replay(run, sequence, executable, classical=None, route=None, *, ordered_tap=False):
    nx, trial = run / "nx", run / "trial"
    if ordered_tap and not (trial / "result.json").exists():
        # A Host post-processing failure can leave an incomplete events array.
        # Only read the complete binding at its start, never infer an exit.
        with (trial / "events.json").open() as stream:
            line = stream.readline()
        require(line.startswith("["), "missing initial binding")
        event, end = json.JSONDecoder().raw_decode(line, 1)
        require(event["op"] == "bind" and event["response"]["ok"] and
                line[end:].strip() in (",", "]"), "unverified initial binding")
        binding = event["response"]
    else:
        binding = json.loads((trial / "result.json").read_text())["binding"]
    return replay_inputs(nx, trial, binding, sequence, executable, classical, route, ordered_tap=ordered_tap)


def replay_inputs(nx, trial, binding, sequence, executable, classical=None, route=None, *, ordered_tap=False):
    owner, session = binding["run"], int(binding["session"])
    actor, epoch = int(binding["actor"]), int(binding["application"])
    events, _, _ = stages(nx / "pose-pipeline.csv")
    # A preceding ordered release depends on its own predecessor. Keep the
    # complete chain for the receipt audit, and replay only the three inputs.
    window = []
    for row in rows(nx / "live-plan.jsonl"):
        if row["learned_sequence"] > sequence + 1:
            break
        if row["learned_sequence"] < sequence and not row.get("grid_successor"):
            window.clear()
        window.append(row)
    before, current, after = window[-3:]
    require(current["learned_sequence"] == sequence, "missing replay sequence")
    original = [before, current, after]
    slot, n = current["slot"], current["pose"][2]
    require(all(r["run"] == owner and r["epoch"] == epoch and r["slot"] == slot + i * PLAN_SLOT_NS
                for i, r in enumerate(original, -1)), "grid owner or period mismatch")
    gap = before["pose"] is None
    advanced = not gap and before["scene"] != current["scene"]
    unchanged = not gap and not advanced and current["scene"] == after["scene"]
    if gap:
        require(before["scene"] is None and current["scene"] == after["scene"] and
                before["original_pose"][2] == n - 1 and
                all(r[key] == current[key] for r in (before, after)
                    for key in ("raw_scene", "raw_scene_times", "native_metric_ack")),
                "changed scene or wrong missing input")
    if unchanged:
        require(all(r["capture_pose"] == r["scene"] and
                    all(r[key] == current[key] for key in
                        ("raw_scene", "raw_scene_times", "native_metric_ack", "scene_expiry"))
                    for r in original), "unbound deferred pose or changed scene evidence")
    first = None if gap else n - 2
    require([r["pose"] and r["pose"][2] for r in original] == [first, n, n] and
            current["latest_loc_frame"] == n and (not advanced or current["scene"] == after["scene"]) and
            current["classical_reason"] == 0 and
            current.get("pair_input_frame", n) == n and not current.get("pose_deferral"),
            "expected a skipped pose then a repeated pose")
    fixed_slot_receipts(window, events)
    ack = current["native_metric_ack"]
    require(ack and ack[2] and ack[3] <= slot and current["scene"][2] == ack[0], "scene admission mismatch")
    boundary = current["raw_scene"][2:] != ack[:2]
    if advanced:
        require(not boundary and current["native_metric_ack"] == after["native_metric_ack"] and
                current["capture_pose"] == current["scene"] and before["scene"][2] < ack[0] < n,
                "unbound new release scene")
    if boundary:
        # A later PAIR completed between release and lookup. Only the
        # predecessor's scene was available to this release.
        newer = after["native_metric_ack"]
        require(before["native_metric_ack"] == ack and before["raw_scene"][2:] == ack[:2] and
                current["scene_expiry"] == before["scene_expiry"] and
                current["capture_pose"] == before["capture_pose"] and
                current["raw_scene"] == after["raw_scene"] and
                current["raw_scene_times"] == after["raw_scene_times"] and
                newer and newer[2] and newer[:2] == current["raw_scene"][2:] and newer[0] > ack[0] and
                slot < newer[3] <= current["native_submit_ns"] and not current.get("pair_input_frame") and
                not (current["active_offered"] and current["active_reference"]),
                "wrong release-time scene")
    if "pair_input_frame" in current:
        pair = next((w for w in json.loads((trial / "shadow-transport.json").read_text())
                     if w["frame"] == after["scene"][2]), None)
        require(pair and ack[0] < pair["frame"] and ack[1] < pair["source_ns"] and
                current["original_pose"][2] == n and
                current["received"] < pair["nx_metric_end_ns"] and
                pair["nx_metric_end_ns"] - pair["nx_metric_ns"] <= current["native_submit_ns"] and
                after["native_metric_ack"] == [pair["frame"], pair["source_ns"], True, pair["nx_metric_end_ns"]],
                "unbound overlapping PAIR")
    frames = {j: (e["receipt"]["source_ns"], owner, session, epoch, actor, e["receipt"]["end_ns"])
              for j, e in events.items() if "receipt" in e and j <= n}
    pending = PendingPoses()
    poses = {}
    wanted = {n - 1, n}
    if classical:
        wanted.add(n - 2)
        wanted.update(r["scene"][2] for r in original if r["scene"])
    excluded_fixes = []
    metric = NativeMetricShadow(executable)
    try:
        for meta in rows(trial / "localization-sensors.jsonl"):
            require((meta["run"], int(meta["session"]), int(meta["ego"])) == (owner, session, actor),
                    "localization owner mismatch")
            for sample in meta["poses"]:
                j, stamp = sample[:2]
                if j <= metric.last_pose:
                    continue
                if ordered_tap and sample[3] is not None and j in frames and "sent" in events[j]:
                    # Direct publication can precede a fix present at the later camera barrier.
                    # Retain only a fix used by the original published pose.
                    last_fix = events[j]["sent"]["gnss_ns"]
                    if last_fix != frames[j][0]:
                        require(0 < last_fix < frames[j][0], "unexpected GNSS source")
                        sample = [*sample[:3], None, sample[4]]
                        excluded_fixes.append(j)
                metric.push(dict(meta, poses=[sample]))
                if j in wanted:
                    snap = metric.snapshot()
                    require(snap and snap[0]["pose"]["stamp"][2:] == [j, stamp], "wrong native pose")
                    if j in (n - 1, n):
                        require(events[j]["first_snapshot"]["source_ns"] == stamp, "unmatched pose source")
                        pending.remember(snap)
                    if classical:
                        poses[j] = project_live_pose(snap, frames, epoch, slot)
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
    scene = dict(stamp=current["raw_scene"], status=1, times=current["raw_scene_times"])
    context = dict(snap[0], scene=scene, capture_pose=dict(stamp=current["raw_scene"])), snap[1], snap[2]
    if boundary:
        earlier = dict(scene=dict(stamp=before["raw_scene"], status=1), capture_pose=None), snap[1], snap[2]
        context = admitted_snapshot(context, earlier, ack)
    require(context[0]["scene"]["stamp"][2:] == ack[:2], "unbound release scene")
    projected = project_live_pose(context, frames, epoch, slot)
    require(projected and projected["stamp"] == current["pose"] and
            projected["sources"] == current["pose_sources_ns"], "original source mismatch")
    sent = events[n - 1]["sent"]["end_ns"]
    udp = events[n]["udp"]["begin_ns"]
    published = events[n]["sent"]["end_ns"]
    if gap:
        cached, samples, identity = pending.items[n - 1]
        missed = dict(cached, scene=scene), samples, identity
        previous = late_grid_pose(missed, frames, epoch, before["slot"], ack, (n - 1, sent), before["received"])
        require(previous and project_live_pose(missed, frames, epoch, before["slot"]) is None,
                "receipt does not explain empty slot")
    else:
        carry = before.get("grid_successor")
        if ordered_tap and carry is None:
            from live_planning import late_successor
            carry = late_successor(before["pose"], before["latest_loc_frame"], frames, before["slot"],
                                   (n - 1, sent), before["received"])
        if unchanged:
            require(carry == n - 1, "unbound deferred pose")
        previous = (epoch, before["slot"], n - 2, before["scene"][2], carry)
    options = {}
    if ordered_tap:
        options = dict(reference=before.get("active_reference") if before.get("active_offered") else None,
                       request=current.get("controller_request"))
    chosen = ordered_grid_pose(context, pending, frames, epoch, slot, previous,
                               (n, udp, (n - 1, sent)), (n, published), current["received"],
                               pair_frame=current.get("pair_input_frame"), ack=ack, **options)
    pose = project_live_pose(chosen, frames, epoch, slot)
    require(pose and pose["stamp"][2] == n - 1, "no intervening pose eligible")
    changed = dict(current, pose=pose["stamp"], original_pose=chosen[0]["pose"]["stamp"],
                   raw_pose_sources=chosen[0]["pose"]["sources"], pose_sources_ns=pose["sources"], grid_successor=n)
    audit = fixed_slot_receipts([*window[:-2], changed, after], events)
    result = dict(run=owner, sequence=sequence, original=[first, n, n], replay=[first, n - 1, n],
                scene_frames=[r["scene"] and r["scene"][2] for r in original], sources_ns=pose["sources"],
                offered_before_slot_ns=slot - sent, successor_udp_after_slot_ns=udp - slot,
                successor_publication_after_slot_ns=published - slot,
                imu_margin_at_recorded_decision_ns=pose["sources"][0] + 20_000_000 - current["native_decision"],
                input_audit=audit, scope="localization_and_input_selection_only")
    if ordered_tap:
        result["excluded_camera_fix_frames"] = excluded_fixes
    if "pair_input_frame" in current:
        result["pair_input_frame"] = current["pair_input_frame"]
    if boundary:
        result["metric_advance"] = dict(raw_frame=newer[0], admitted_frame=ack[0], after_slot_ns=newer[3]-slot)
    if advanced:
        result["scene_advance"] = dict(admitted_frame=ack[0], before_slot_ns=slot-ack[3])
    if gap:
        result["late_receipt_ns"] = frames[n - 1][5] - before["slot"]
    if classical:
        require(poses[n - 1] == pose, "selected pose differs from native localization")
        # The missed slot had no candidate. Never create one for the replay.
        decisions = original[1:] if gap else original
        result["classical"] = replay_gate(trial, decisions, poses, snap, frames, classical, route)
        result["scope"] = "input_selection_and_offline_classical_gate"
    return result


def replay_gate(trial, original, poses, snapshot, frames, executable, route):
    """Use only the recorded Nano960 corridor with no tracks. Never synthesize free space."""
    wire = {w["frame"]: w for w in json.loads((trial / "shadow-transport.json").read_text())}
    _, samples, owner = snapshot
    by_source = {source: j for j, (source, _) in samples.items()}
    inputs = []
    for row in original:
        number = row["scene"][2]
        w = wire[number]
        metric = w["nx_metric"]
        seen = original[0] if row is original[1] and row["raw_scene"][2] != number else row
        times = seen["raw_scene_times"]
        require(w["source_ns"] == metric["source_ns"] == seen["raw_scene"][3] and
                w["model_sha256"] == "ae8e94afe206a7323a9472a4d0be2fe4adf4b3c70e04d99d5dd3bab286c2a863" and
                metric["accepted"] and metric["detector_empty"] and not metric["tracks"] and
                not w["detections"] and row["native_metric_ack"] ==
                [metric["frame"], metric["source_ns"], True, w["nx_metric_end_ns"]] and
                metric["frame"] == number and w["nx_metric_end_ns"] <= row["slot"] and
                times[:2] == [metric["admitted_ns"], metric["expires_ns"]] and
                row["scene_expiry"] - row["scene"][3] == times[1] - metric["source_ns"],
                "missing original empty-scene approval")
        capture = poses[number]
        pose = poses[row["pose"][2]]
        require(capture and pose and capture["stamp"] == row["capture_pose"] == row["scene"] and
                math.dist(capture["state"], metric["capture_state"]) < 1e-7 and
                pose["stamp"] == row["pose"] and pose["sources"] == row["pose_sources_ns"],
                "native pose does not match recorded inputs")
        admitted = by_source[times[0]]
        require(number <= admitted <= pose["stamp"][2] and frames[admitted][5] <= row["slot"] and
                frames[number][5] <= row["slot"] and frames[pose["stamp"][2]][5] <= row["slot"],
                "missing frame at original slot")
        corridor = [metric["corridor"][key] for key in ("status", "blind_to_m", "clear_to_m",
                    "far_limit_m", "half_width_m", "ground_cells", "total_cells", "first_obstacle_m")]
        scene = dict(stamp=row["scene"], pair=owner[2:6], revision=2, status=metric["status"],
                     reason=metric["reason"], corridor=corridor, tracks=[],
                     times=[frames[admitted][0], row["scene_expiry"], *times[2:]])
        inputs.append(dict(release_ns=row["slot"], pose=pose, capture_pose=capture,
                           force=row["force"], scene=scene))

    def run(data):
        # The non-ORT replay uses the 10 ms PlanGate interval without starting a live worker.
        proc = subprocess.run([executable, route, "0.5"], input="".join(replay_input(d)+"\n" for d in data),
                              env={"STRATADRIVE_M13_WALL_ACTIVE": "learned"}, text=True,
                              capture_output=True, check=True)
        records = list(map(json.loads, proc.stdout.splitlines()))
        require(len(records) == len(original) and all(r["candidate"] for r in records), "missing Classical plan")
        return records

    baseline = run(inputs)
    for out, row in zip(baseline, original):
        candidate, actual = out["candidate"], row["classical"]
        require(actual and out["reason"] == row["classical_reason"] and candidate["expiry_ns"] == actual["expiry_ns"]
                and len(candidate["trajectory"]) == len(actual["trajectory"]) and
                all(math.dist(a, b) < 1e-7 for a, b in zip(candidate["trajectory"], actual["trajectory"])),
                "original Classical trajectory or gate did not reproduce")
    inputs[-2]["pose"] = poses[original[-2]["pose"][2] - 1]
    corrected = run(inputs)
    return dict(original_reasons=[r["reason"] for r in baseline],
                replay_reasons=[r["reason"] for r in corrected],
                target_mps=[r["candidate"]["target_mps"] for r in corrected])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("sequence", type=int)
    parser.add_argument("--metric-executable", type=Path, required=True)
    parser.add_argument("--classical-executable", type=Path, help="non-ORT m11_classical_replay")
    parser.add_argument("--route", type=Path)
    parser.add_argument("--ordered-tap", action="store_true",
                        help="join fixes to the direct pose stream and use the isolated --ordered-tap profile")
    args = parser.parse_args()
    if bool(args.route) != bool(args.classical_executable):
        parser.error("--classical-executable and --route must be specified together")
    print(json.dumps(replay(args.run, args.sequence, args.metric_executable,
                            args.classical_executable, args.route, ordered_tap=args.ordered_tap),
                     indent=2, allow_nan=False))
