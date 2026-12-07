"""Verify read-only NX decisions against the same session's durable physical frames."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3

from audit_camera_shadow import distribution
from clock_profile import Profile


def audit(run, plateau_ms=None):
    def read(relative):
        return json.loads((run / relative).read_bytes())

    trial = read("trial/result.json")
    binding = trial["binding"]
    records = [json.loads(line) for line in (run / "nx/live-plan.jsonl").read_text().splitlines()]
    clock = Profile(run)
    uri = (run / "trial/native-ev.sqlite").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        frames = {f: (sim, wall) for f, sim, wall in db.execute("SELECT frame,end,acquired FROM receipt")}
    source_wall = {sim: wall for sim, wall in frames.values()}
    normal = set()
    with (run / "trial/trace.jsonl").open() as stream:
        for line in stream:
            receipt = json.loads(line)["receipt"]
            if receipt["original_actual"]["admitted_actual"]["normal"]:
                normal.add(int(receipt["frame"]))
    decisions, timely, errors = Counter(), Counter(), Counter()
    intervals, stage, scene_age = [], [], []
    classical = learned = normal_selected = late_learned_fallback = 0
    last_slot = None
    first_protection = None
    for item in records:
        slot = item["slot"]
        if last_slot is not None:
            intervals.append(slot - last_slot)
        last_slot = slot
        if item["authority"] != "shadow" or item["run"] not in (None, binding["run"]):
            errors["session or authority"] += 1
        if not slot <= item["provider"] <= item["received"] <= item["ready"] <= item["native_decision"] <= item["observed"]:
            errors["native wall order"] += 1
        pose, scene, force = (item[k] for k in ("pose", "scene", "force"))
        for source in (pose, scene, item.get("capture_pose")):
            if not source:
                continue
            epoch, domain, frame, stamp = source
            if (epoch != int(binding["session"]) or epoch != item["epoch"] or domain != 0x4D31324E5857414C
                    or frame not in frames or clock.source(frames[frame][1]) != stamp or stamp > slot):
                errors["original physical source"] += 1
        if scene:
            ack = item["host_ack"]
            if (not ack or ack[:3] != [scene[2], frames[scene[2]][0], True] or ack[3] > slot
                    or scene != item.get("capture_pose") or not slot < item["scene_expiry"] <= scene[3] + 200_000_000):
                errors["original admitted scene"] += 1
            scene_age.append((item["observed"] - scene[3]) / 1e6)
        if force:
            seq, source, expiry, profile, *bounds = item["raw_force"]
            if (force != [item["epoch"], seq, source, expiry, *bounds, profile]
                    or not source <= slot < expiry or slot-source > 70_000_000):
                errors["original force"] += 1
        classical += bool(item["classical"])
        learned += item["learned_status"] == 10
        selection = item["supervisor"]
        if selection:
            decisions[selection[0]] += 1
            if selection[0] == 3 and first_protection is None:
                first_protection = dict(slot=slot, reason=selection[1], pose=pose, scene=scene, force=force)
                originals = item.get("raw_pose_sources")
                if pose and originals and all(stamp in source_wall for stamp in originals):
                    decision = item["native_decision"]
                    first_protection["pose_ages_at_decision_ms"] = {
                        name: (decision - clock.source(source_wall[stamp])) / 1e6
                        for name, stamp in zip(("imu", "gnss", "wheel"), originals, strict=True)
                    }
                first_protection["scene_remaining_at_decision_ms"] = (
                    (item["scene_expiry"] - item["native_decision"]) / 1e6 if scene else None
                )
        output = item["timely_selection"]
        if selection and selection[0] in (1, 2) and item.get("classical_ready") is not None:
            selected_ready = item["classical_ready"] if selection[0] == 1 else item["learned_ready"]
            if selection[0] == 1 and selected_ready <= slot + 10_000_000 < item["learned_ready"]:
                late_learned_fallback += 1
            if selected_ready != item["ready"] or selected_ready > slot + 10_000_000:
                errors["selected candidate readiness"] += 1
        if output:
            timely[output[0]] += 1
            valid = (output == selection and scene and force and pose and item["ready"] <= slot+10_000_000
                     and item["observed"] < min(item["scene_expiry"], force[3], slot+50_000_000))
            if not valid:
                errors["timely admission"] += 1
            if valid and output[0] in (1, 2) and pose[2] in normal and scene[2] in normal:
                normal_selected += 1
        stage.append((item["observed"] - slot)/1e6)
    if any(dt <= 0 or dt % 50_000_000 for dt in intervals):
        errors["off-grid release"] += 1
    delivery = read("shadow-delivery.json")
    covered = delivery["longest_covered_normal_0_5mps_band_s"]
    demonstrated = bool(not errors and classical and learned and normal_selected)
    continuous = None if plateau_ms is None else bool(
        demonstrated and delivery["complete"] and covered * 1000 >= plateau_ms)
    return dict(normal_camera_coverage_s=covered, continuous_plateau_proven=continuous, releases=len(records), release_intervals_ns=Counter(intervals),
                source_errors=errors, classical_candidates=classical, learned_accepted=learned,
                supervisor_authority=decisions, timely_authority=timely,
                timely_normal_choices_with_normal_exposures=normal_selected,
                classical_selections_with_late_learned=late_learned_fallback,
                first_protection=first_protection, release_to_output_ms=distribution(stage),
                source_to_output_ms=distribution(scene_age),
                demonstrated=demonstrated)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run", type=Path)
    cli.add_argument("--plateau-ms", type=int)
    args = cli.parse_args()
    try:
        evidence = audit(args.run, args.plateau_ms)
    except (OSError, ValueError, KeyError) as exc:
        evidence = dict(demonstrated=False, continuous_plateau_proven=False, audit_error=str(exc))
    print(json.dumps(evidence, indent=2))
    raise SystemExit(0 if evidence["demonstrated"] and evidence["continuous_plateau_proven"] is not False else 1)
