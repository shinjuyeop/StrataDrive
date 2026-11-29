"""Compare sampled sensor pixels across two independent runs of the same scene."""
import argparse
import json
import tarfile
from collections import Counter
from pathlib import Path

import numpy as np


def distribution(values):
    return dict(
        zip(
            ("min", "median", "p95", "max"),
            map(float, np.percentile(values, (0, 50, 95, 100))),
        )
    )


def load_run(result, archives):
    report = json.loads(result.read_bytes())
    catalog = json.loads((result.parents[1] / "catalog.json").read_bytes())["catalog"]
    actors = sorted(catalog["actors"], key=lambda a: a["id"])
    ticks = {r["renderer_frame"]: r for r in report["ticks"]}
    rows = {r["path"]: r for r in report["raw"]}
    poses, images, frames = [], [], []
    for name in sorted({r["archive"] for r in rows.values()}):
        archive = archives / name
        if not archive.exists():
            archive = archives / (name + ".gz")
        with tarfile.open(archive, "r|*") as reader:
            for member in reader:
                row = rows.pop(member.name)
                data = reader.extractfile(member).read()
                pixels = np.frombuffer(data, np.uint8).reshape(
                    row["height"], row["width"], 4
                )
                sample = pixels[8::16, 8::16, 2::-1].copy()
                frame = row["frame"]
                if frame not in ticks:
                    continue
                tick = ticks[frame]
                if sorted(r["source_actor_id"] for r in tick["clone_readback"]) != [
                    a["id"] for a in actors
                ]:
                    raise ValueError("camera tick has unmatched actors")
                matrices = [tick["camera_world_matrix"]] + [
                    r["actual_transform_matrix"]
                    for r in sorted(
                        tick["clone_readback"], key=lambda a: a["source_actor_id"]
                    )
                ]
                poses.append(matrices)
                images.append(sample)
                frames.append(frame)
    if rows:
        raise ValueError("missing image members")
    detections = Counter(
        d["class_id"] for row in report["inference"] for d in row["detections"]
    )
    return (
        np.asarray(poses),
        np.asarray(images),
        frames,
        dict(
            map_sha256=catalog["xodr_sha256"],
            actors=[a["blueprint"] for a in actors],
            calibration=report["session"]["calibration_sha256"],
            mapped_samples=len(images),
            frames_with_boxes=sum(
                bool(row["detections"]) for row in report["inference"]
            ),
            detections_by_class=dict(detections),
            sampled_rgb_mean=distribution([v.mean() for v in images]),
            sampled_rgb_std=distribution([v.std() for v in images]),
        ),
    )


def compare(baseline, candidate):
    pose, pixels, frames, before = baseline
    opt_pose, opt_pixels, opt_frames, after = candidate
    if (
        any(before[k] != after[k] for k in ("calibration", "map_sha256", "actors"))
        or pose.shape[1:] != opt_pose.shape[1:]
    ):
        raise ValueError("incompatible cameras or actor counts")
    errors, distance, rotation, worst = [], [], [], None
    for frame, matrix, sample in zip(opt_frames, opt_pose, opt_pixels):
        delta = np.abs(pose - matrix)
        translation = np.linalg.norm(delta[:, :, :3, 3], axis=-1).max(axis=1)
        orientation = delta[:, :, :3, :3].max(axis=(1, 2, 3))
        i = int(np.argmin(translation + orientation))
        distance.append(translation[i])
        rotation.append(orientation[i])
        if translation[i] > 0.02 or orientation[i] > 0.002:
            continue
        mae = float(np.abs(pixels[i].astype(np.int16) - sample).mean())
        errors.append(mae)
        if worst is None or mae > worst["mean_absolute_error"]:
            worst = dict(
                baseline_frame=frames[i], candidate_frame=frame, mean_absolute_error=mae
            )
    return dict(
        baseline=before,
        candidate=after,
        matched_pairs=len(errors),
        max_actor_or_camera_translation_m=distribution(distance),
        max_rotation_matrix_element_error=distribution(rotation),
        matched_sample_rgb_mae_0_to_255=distribution(errors) if errors else None,
        worst_pair=worst,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "baseline_result",
        "baseline_archives",
        "candidate_result",
        "candidate_archives",
        "output",
    ):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    report = compare(
        load_run(a.baseline_result, a.baseline_archives),
        load_run(a.candidate_result, a.candidate_archives),
    )
    a.output.write_text(json.dumps(report, indent=2) + "\n")
