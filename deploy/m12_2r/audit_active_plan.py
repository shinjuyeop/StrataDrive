"""Join live native planning, Central requests and physically applied CAN parents."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from audit_integrated import frame, nx_wire, require


def rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def audit(run):
    mode = (run / "planner-authority-profile.txt").read_text().strip()
    require(mode in ("classical", "learned"), "unsupported Active profile")
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    transport = {row["frame"]: row for row in json.loads((run / "trial/shadow-transport.json").read_text())}
    references = {}
    counts = Counter()
    for row in rows(run / "nx/live-plan.jsonl"):
        reference = row.get("active_reference")
        if not row.get("active_offered") or not reference:
            if row.get("supervisor"):
                counts[f'native_selection_{row["supervisor"][0]}'] += 1
            continue
        epoch, _, pose, release, expiry, decision, sequence, model, scene, scene_end, force = reference[:11]
        if "active_pose_ordered" in row:
            require(row["active_pose_ordered"] and row["active_pose_frame"] >= reference[1],
                    "Active plan was exported before its original pose")
        if "native_metric_ack" in row:
            frame_number, source, admitted, receipt = row["native_metric_ack"]
            wire = transport[frame_number]
            verdict = wire["nx_metric"]
            require(admitted is True and verdict["accepted"] is True and
                    (frame_number, source) == (verdict["frame"], verdict["source_ns"]) and
                    frame_number == row["scene"][2] and
                    wire["nx_metric_end_ns"] == receipt <= release and
                    verdict["expires_ns"] - source == scene_end - scene,
                    "Active reference lacks original native metric admission")
        require(row["run"] == binding["run"] and epoch == int(binding["application"]) and
                row["timely_selection"][:1] == ([2] if model else [1]) and
                row["pose"][3] == pose and row["scene"][-1] == scene and row["force"][2] == force and
                release <= row["ready"] <= decision <= row["observed"] < expiry and
                (decision <= release + 10_000_000 if row.get("reactive_release") else
                 row["ready"] <= release + 10_000_000 <= decision) and
                release == row["slot"] and expiry == min(scene_end, release + 80_000_000) and
                scene_end - scene == 200_000_000 and (not model or mode == "learned"),
                "native Active reference changed before export")
        require((sequence, model) not in references, "duplicate native Active reference")
        references[(sequence, model)] = (decision, expiry)

    accepted = {}
    selected = None
    with (run / "nx/central-1.events.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] == "carla-ai-plan":
                require(selected is None, "overlapping Central Active selection")
                selected = int(row["value"]), int(row["deadline"])
            elif row["event"] == "carla-ai-request":
                root, expiry = int(row["value"]), int(row["deadline"])
                original = references.get(selected)
                require(original is not None and original[0] <= root <= int(row["ns"]) < expiry <= original[1] and
                        root not in accepted, "Central Active request authority")
                accepted[root] = (selected, expiry)
                selected = None
    require(selected is None, "incomplete Central Active selection")

    first = last = None
    previous_frame = None
    moving_since = longest_moving_span = 0
    peak_speed = 0.
    for row in rows(run / "trial/trace.jsonl"):
        receipt = row["receipt"]
        original = receipt["original_actual"]
        applied = original["admitted_actual"]
        if not applied["normal"]:
            moving_since = 0
            continue
        command_sources = []
        for role, raw in enumerate(original["native"]["commands"]):
            command = nx_wire(raw, int(role == 2), role + 2, 5)
            command.get("IQQQI")
            frame(command, role, False)
            require(command.get("B") == 1, "missing CAN command parent")
            _, _, root, deadline = command.get("IIQQ")
            if root in accepted:
                selection, expires = accepted[root]
                require(deadline <= expires, "Active command exceeds the Central deadline")
                command_sources.append(selection[1])
        if len(command_sources) != 3:
            require(not first or applied["torque_nm"] <= 0,
                    "propulsion after Active engagement without three witnessed parents")
            moving_since = 0
            continue
        wall = int(receipt["wall_applied_ns"])
        first = first or wall
        last = wall
        authority = "learned" if all(command_sources) else "classical" if not any(command_sources) else "mixed"
        counts[authority] += 1
        speed = abs(receipt["physics"]["body_forward_velocity_m_s"])
        peak_speed = max(peak_speed, speed)
        physical_frame = int(receipt["frame"])
        if speed > .05:
            counts[f"{authority}_moving"] += 1
        if speed > .05 and authority == mode:
            if not moving_since or previous_frame != physical_frame - 1:
                moving_since = wall
            longest_moving_span = max(longest_moving_span, wall - moving_since)
        else:
            moving_since = 0
        previous_frame = physical_frame
    return dict(mode=mode, references_offered=len(references), requests_accepted=len(accepted),
                physical=counts, applied_wall_span_s=(last-first)/1e9 if first else 0.,
                longest_moving_span_s=longest_moving_span/1e9, peak_active_speed_m_s=peak_speed,
                demonstrated=counts[f"{mode}_moving"] > 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    try:
        result = audit(args.run)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        result = dict(demonstrated=False, audit_error=str(exc))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["demonstrated"] else 1)
