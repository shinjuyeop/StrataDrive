"""Compare verified model outputs on the same live camera exposures and parked fixture boxes."""

import argparse
from collections import Counter
import math
import hashlib
import json
from pathlib import Path


def exposures(trial):
    rows = [
        json.loads(line)
        for line in (trial / "shadow-pairs.jsonl").read_text().splitlines()
    ]
    identities = [(r["frame"], r["source_ns"]) for r in rows]
    if not rows or any(
        a[0] >= b[0] or a[1] >= b[1] for a, b in zip(identities, identities[1:])
    ):
        raise ValueError("empty or unordered shadow evidence")
    return rows


def replay(args):
    from m12_1b_transport import send_pairs

    def pairs():
        for row in exposures(args.trial):
            pair = []
            for name in ("rgb", "depth"):
                raw = (args.trial / f"{row['frame']}-{name}.bgra").read_bytes()
                digest = hashlib.sha256(raw).digest()
                if digest.hex() != row[name + "_sha256"]:
                    raise ValueError("shadow replay integrity")
                pair.append((raw, digest))
            yield "live-replay", row["frame"], row["source_ns"], pair, None

    args.width, args.height, args.mode = 960, 576, 2
    send_pairs(args, pairs())


def score(trial, predictions):
    from physical_ai.perception.model_diagnostics_v1 import strict_matching

    rows = exposures(trial)
    data = json.loads(predictions.read_bytes())
    counts = {"under_20m": Counter(), "20m_and_over": Counter()}
    extras = Counter()
    missing_truth = 0
    models = {d["model_sha256"] for d in data}
    if len(models) != 1:
        raise ValueError("expected one model")
    zoom_modes = {"shadow_zoom_ns" in d for d in data}
    if len(zoom_modes) != 1:
        raise ValueError("mixed inference profiles")
    for row, result in zip(rows, data, strict=True):
        if (row["frame"], row["source_ns"]) != (result["frame"], result["source_ns"]):
            raise ValueError("unmatched exposure")
        if row["gt"] is None:
            missing_truth += 1
            continue
        objects = [dict(box=gt["box_px"], **gt) for gt in row["gt"].values()]
        detections = [
            dict(class_id=k, score=s, box=b) for k, s, b in result["detections"]
        ]
        _, assigned, used = strict_matching(detections, objects)
        for i, gt in enumerate(objects):
            counts["under_20m" if gt["nearest_axial_m"] < 20 else "20m_and_over"][
                "matched" if i in used else "missed"
            ] += 1
        extras.update(
            detections[i]["class_id"] for i, j in assigned.items() if j is None
        )
    return dict(
        model_sha256=models.pop(),
        center_zoom=zoom_modes.pop(),
        frames=len(rows),
        by_fixture_distance=counts,
        missing_truth_frames=missing_truth,
        unmatched_predictions_by_class=extras,
    )


def timing(trial):
    images = exposures(trial)
    indices = {r["frame"]: r for r in images}
    observations = [
        json.loads(line)
        for line in (trial / "shadow-observations.jsonl").read_text().splitlines()
    ]
    scenes = {row["frame"]: row for row in observations}
    if len(scenes) != len(observations) or scenes.keys() - indices.keys():
        raise ValueError("duplicate or unknown scene")
    motion = Counter()
    latencies = []
    joined = set()
    with (trial / "trace.jsonl").open() as stream:
        for line in stream:
            receipt = json.loads(line)["receipt"]
            frame = int(receipt["frame"])
            if frame not in indices:
                continue
            row = indices[frame]
            if (str(receipt["run"]), int(receipt["actor"])) != (
                str(row["run"]),
                row["ego"],
            ):
                raise ValueError("receipt from another ego or run")
            if (
                abs(round(receipt["simulation_end_seconds"] * 1e9) - row["source_ns"])
                > 100
            ):
                raise ValueError("exposure and physical frame source disagree")
            joined.add(frame)
            normal = bool(receipt["original_actual"].get("native", {}).get("normal"))
            moving = abs(receipt["physics"]["body_forward_velocity_m_s"]) > 0.05
            motion["normal"] += normal
            motion["normal_moving"] += normal and moving
            if frame in scenes:
                scene = scenes[frame]
                if (row["source_ns"], row["run"]) != (scene["source_ns"], scene["run"]):
                    raise ValueError("unmatched scene source")
                elapsed = scene["consumed_ns"] - int(
                    receipt["physics_acquisition_end_ns"]
                )
                if elapsed < 0:
                    raise ValueError("scene precedes physical acquisition")
                latencies.append(elapsed / 1e6)
    return dict(
        frames=len(images),
        matched_physical=len(joined),
        observations=len(scenes),
        fresh=sum(r["fresh"] for r in observations),
        motion_at_exposure=motion,
        frame_gaps=[
            (a["frame"], b["frame"])
            for a, b in zip(images, images[1:])
            if b["frame"] - a["frame"] != 10
        ],
        physical_acquisition_end_to_consume_p95_ms=(
            sorted(latencies)[math.ceil(0.95 * len(latencies)) - 1]
            if latencies
            else None
        ),
    )


def delivery(trial):
    sensor_errors = []
    try:
        sensors = json.loads((trial / "sensors.json").read_bytes())
        sensor_errors = sensors["errors"]
        requested = sensors["config"]["frames"]
        infer = sensors["config"]["mode"] == "infer"
        report = timing(trial)
        counts = sensors["counts"]
        checks = {
            "sensor_worker": not sensors["errors"],
            "requested_pairs": report["frames"] == counts["paired"] == requested,
            "cadence": not report["frame_gaps"],
            "no_queue_loss": not (counts["incomplete"] or counts["queue_full"]),
            "matched_physics": report["matched_physical"] == requested,
            "consumed": report["observations"] == (requested if infer else 0),
        }
        return dict(complete=all(checks.values()), checks=checks, **report)
    except (OSError, ValueError, KeyError) as error:
        return dict(complete=False, errors=[*sensor_errors, str(error)])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    ops = cli.add_subparsers(dest="op", required=True)
    send = ops.add_parser("replay")
    for name in ("trial", "library", "output"):
        send.add_argument(name, type=Path)
    send.add_argument("bind")
    send.add_argument("target")
    send.add_argument("port", type=int)
    audit = ops.add_parser("score")
    audit.add_argument("trial", type=Path)
    audit.add_argument("predictions", type=Path, nargs="+")
    times = ops.add_parser("timing")
    times.add_argument("trial", type=Path)
    check = ops.add_parser("delivery")
    check.add_argument("trial", type=Path)
    args = cli.parse_args()
    if args.op == "replay":
        replay(args)
    elif args.op == "delivery":
        report = delivery(args.trial)
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if report["complete"] else 1)
    elif args.op == "timing":
        print(json.dumps(timing(args.trial), indent=2))
    else:
        print(json.dumps([score(args.trial, p) for p in args.predictions], indent=2))
