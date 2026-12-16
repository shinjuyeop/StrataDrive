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
    streak, longest = Counter(), Counter()
    depth_errors = {"under_20m": [], "20m_and_over": []}
    previous = None
    models = {d["model_sha256"] for d in data}
    if len(models) != 1:
        raise ValueError("expected one model")
    zoom_modes = {"shadow_zoom_ns" in d for d in data}
    if len(zoom_modes) != 1:
        raise ValueError("mixed inference profiles")
    for row, result in zip(rows, data, strict=True):
        if (row["frame"], row["source_ns"]) != (result["frame"], result["source_ns"]):
            raise ValueError("unmatched exposure")
        if previous is not None and row["frame"] != previous + 10:
            streak.clear()
        previous = row["frame"]
        if row["gt"] is None:
            streak.clear()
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
        names = list(row["gt"])
        for name in set(streak) - set(names):
            del streak[name]
        for index, name in enumerate(names):
            streak[name] = 0 if index in used else streak[name] + 1
            longest[name] = max(streak[name], longest[name])
        # The fixture label is the axial distance to the nearest box face.
        # Only compare matched detections with their own archived depth exposure.
        depth_path = trial / f"{row['frame']}-depth.bgra"
        if depth_path.exists():
            from central.world_model.shadow_camera_input import surface_point
            import numpy as np
            raw = depth_path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != row["depth_sha256"]:
                raise ValueError("archived depth SHA mismatch")
            pixels = np.frombuffer(raw, np.uint8).reshape(row["height"], row["width"], 4)
            for i, j in assigned.items():
                if j is not None:
                    point = surface_point(pixels, detections[i]["box"], row["fov_deg"])
                    if point is not None:
                        target = objects[j]["nearest_axial_m"]
                        depth_errors["under_20m" if target < 20 else "20m_and_over"].append(abs(point[0]-target))
        extras.update(
            detections[i]["class_id"] for i, j in assigned.items() if j is None
        )
    return dict(
        model_sha256=models.pop(),
        center_zoom=zoom_modes.pop(),
        frames=len(rows),
        by_fixture_distance=counts,
        missing_truth_frames=missing_truth,
        longest_consecutive_misses=dict(longest),
        matched_axial_error_to_box_face_m={k: dict(n=len(v), error=distribution(v)) for k,v in depth_errors.items()},
        unmatched_predictions_by_class=extras,
    )


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {name: ordered[math.ceil(q * len(ordered)) - 1]
            for name, q in (("p50", .5), ("p95", .95), ("p99", .99), ("max", 1))}


def verify_preparation(prepared, binding, identity, images):
    ids = prepared["sensor_ids"]
    if (set(ids) != {"rgb", "depth"} or len(set(ids.values())) != 2 or
            set(ids.values()).intersection(identity[k] for k in ("ego", "rgb_sensor", "depth_sensor")) or
            not 0 < prepared["first"] <= prepared["last"] < prepared["cleared"] < int(binding["frame"]) or
            not 0 < prepared["pairs"] <= prepared["points"] == prepared["last"] - prepared["first"] + 1 or
            any(row["frame"] <= int(binding["frame"]) or
                any(row[key] != identity[key] for key in ("run", "session", "ego", "rgb_sensor", "depth_sensor"))
                for row in images)):
        raise ValueError("invalid pre-bind camera isolation")


def timing(trial):
    images = exposures(trial)
    sensors = trial / "sensors.json"
    config = json.loads(sensors.read_bytes()) if sensors.is_file() else {"config": {}}
    period = config["config"].get("period_frames", 10)
    result = trial / "result.json"
    if result.is_file():
        report = json.loads(result.read_bytes())
        if "prebind_route_cameras" in report:
            verify_preparation(report["prebind_route_cameras"], report["binding"], config["identity"], images)
    if type(period) is not int or period not in (6, 7, 8, 9, 10):
        raise ValueError("unknown camera frame period")
    indices = {r["frame"]: r for r in images}
    observations = [
        json.loads(line)
        for line in (trial / "shadow-observations.jsonl").read_text().splitlines()
    ]
    scenes = {row["frame"]: row for row in observations}
    if len(scenes) != len(observations) or scenes.keys() - indices.keys():
        raise ValueError("duplicate or unknown scene")
    # Merge actual validity intervals, using the original physical acquisition for expiry.
    # A later result cannot cover a preceding gap. Native metric rejection also ends supply.
    coverage = []
    for scene in observations:
        acquired = scene.get("physics_acquired_end_ns")
        t = scene["consumed_ns"]
        if not scene["fresh"] or not scene.get("nx_metric_admitted", True) or acquired is None:
            if coverage:
                coverage[-1][1] = min(coverage[-1][1], t)
            continue
        end = acquired + 200_000_000
        if coverage and t <= coverage[-1][1]:
            coverage[-1][1] = max(coverage[-1][1], end)
        else:
            coverage.append([t, end])
    block = 0
    band_start = None
    longest_band = 0
    motion = Counter()
    latencies = []
    joined = set()
    first = last = None
    normal_expected = normal_received = 0
    source_valid = 0
    gaps, uncovered = [], []
    previous_valid = None
    phase = images[0]["frame"] % period
    with (trial / "trace.jsonl").open() as stream:
        for line in stream:
            receipt = json.loads(line)["receipt"]
            frame = int(receipt["frame"])
            if first is None:
                first = frame
            if last is not None and frame != last + 1:
                raise ValueError("nonconsecutive physical frames")
            last = frame
            normal = bool(receipt["original_actual"].get("native", {}).get("normal"))
            apply = int(receipt["wall_applied_ns"])
            while block < len(coverage) and apply >= coverage[block][1]:
                block += 1
                band_start = None
            speed = receipt["physics"]["body_forward_velocity_m_s"]
            if normal and abs(speed - .5) <= .05 and block < len(coverage) and apply >= coverage[block][0]:
                if band_start is None:
                    band_start = apply
                longest_band = max(longest_band, apply - band_start)
            else:
                band_start = None
            if normal and frame % period == phase:
                normal_expected += 1
                normal_received += frame in scenes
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
                # A source still alive at consumption is distinct from a result
                # admitted by the stricter 100 ms real-time ingress.
                acquired = int(receipt["physics_acquisition_end_ns"])
                source_valid += elapsed < 200_000_000
                if scene["fresh"] and scene.get("nx_metric_admitted", True):
                    if scene.get("physics_acquired_end_ns") not in (None, acquired):
                        raise ValueError("physical receipt disagrees with ingestion")
                    if previous_valid:
                        gaps.append((scene["consumed_ns"] - previous_valid[0]) / 1e6)
                        uncovered.append(max(0, scene["consumed_ns"] - previous_valid[1]) / 1e6)
                    previous_valid = scene["consumed_ns"], acquired + 200_000_000
    if first is None:
        raise ValueError("no physical receipts")
    expected = (last - phase) // period - (first - 1 - phase) // period
    return dict(
        frames=len(images),
        camera_period_frames=period,
        matched_physical=len(joined),
        scheduled_over_run=expected,
        longest_covered_normal_0_5mps_band_s=longest_band / 1e9,
        nx_metric_admitted=sum(bool(s.get("nx_metric_admitted")) for s in observations),
        scheduled_during_normal=normal_expected,
        consumed_during_normal_exposures=normal_received,
        physics_to_consume_ms=distribution(latencies),
        within_100ms=sum(ms <= 100 for ms in latencies),
        within_scene_lifetime=source_valid,
        maximum_valid_supply_gap_ms=max(gaps, default=None),
        maximum_uncovered_between_valid_scenes_ms=max(uncovered, default=None),
        observations=len(scenes),
        fresh=sum(r["fresh"] for r in observations),
        motion_at_exposure=motion,
        frame_gaps=[
            (a["frame"], b["frame"])
            for a, b in zip(images, images[1:])
            if b["frame"] - a["frame"] != period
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
        if requested == "run":
            requested = report["scheduled_over_run"]
        counts = sensors["counts"]
        checks = {
            "sensor_worker": not sensors["errors"],
            "requested_pairs": report["frames"] == counts["paired"] == requested,
            "cadence": not report["frame_gaps"],
            "no_queue_loss": not (counts["incomplete"] or counts["queue_full"] or sensors.get("unmatched")),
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
