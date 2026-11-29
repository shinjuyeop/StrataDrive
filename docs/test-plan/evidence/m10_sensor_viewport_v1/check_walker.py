"""Offline pinhole check of original walker landmarks against measured person boxes."""
import argparse
import json
import math
from pathlib import Path

from m10_audit_wall_visual_samples import original_visuals
from physical_ai.perception.scene_capture_v1 import inverse, matrix, multiply


TORSO_HEAD = ("crl_hips__C", "crl_spine01__C", "crl_Head__C")
LANDMARKS = TORSO_HEAD + tuple(
    f"crl_{joint}__{side}"
    for joint in ("shoulder", "foreArm", "hand", "leg", "foot")
    for side in ("L", "R")
)


def project(mesh, camera, fov, width, height):
    transform = mesh["world_transform_cm_xyzw_scale"]
    world_from_mesh = matrix([cm / 100 for cm in transform[:3]], transform[3:7])
    cam_from_mesh = multiply(inverse(camera), world_from_mesh)
    bones = {row["name"]: row for row in mesh["bones"]}
    focal = width / (2 * math.tan(math.radians(fov) / 2))
    points = {}
    for name in LANDMARKS:
        local_cm = bones[name]["component_transform_cm_xyzw_scale"][:3]
        local = [
            v * scale / 100 for v, scale in zip(local_cm, transform[7:], strict=True)
        ] + [1]
        depth, right, up = [
            sum(a * b for a, b in zip(row, local)) for row in cam_from_mesh[:3]
        ]
        if depth > 0:
            u, v = width / 2 + focal * right / depth, height / 2 - focal * up / depth
            if 0 <= u < width and 0 <= v < height:
                points[name] = [u, v]
    return points


def check(run, visual, wire):
    cap = run / "capture"
    read = lambda path: json.loads(path.read_bytes())
    renderer = read(cap / "paired/renderer/result.json")
    catalog = read(cap / "paired/catalog.json")["catalog"]
    (walker,) = [
        a["id"] for a in catalog["actors"] if a["blueprint"].startswith("walker.")
    ]
    attrs = renderer["session"]["calibration"]["attributes"]
    width, height = int(attrs["image_size_x"]), int(attrs["image_size_y"])
    ticks = {r["renderer_frame"]: r for r in renderer["ticks"]}
    detections = {r["renderer_frame"]: r for r in renderer["inference"]}
    verdicts = {r["renderer_frame"]: r for r in read(wire)["frames"]}
    stop = read(cap / "result.json")["gpu_irq_after_stop"]["end_ns"]
    events = original_visuals(
        read(cap / "events.json"),
        read(run / "server.json")["deferred_wall_samples"],
        stop,
    )
    originals = {}
    for event, sample in events:
        if sample:
            receipt = event["response"]["receipt"]
            key = (int(receipt["frame"]), receipt["ticket"])
            if key in originals and originals[key] != sample:
                raise ValueError("ambiguous physical pose for this ticket")
            originals[key] = sample
    rows = []
    for linked in read(visual)["frames"]:
        f = linked["renderer_frame"]
        sample = originals[linked["physical_frame"], linked["ticket"]]
        (actor,) = [
            a for a in sample["actors"] if a["actor"] == walker and a["present"]
        ]
        (mesh,) = [m for m in actor["components"] if m.get("bones") and m["visible"]]
        t, row = ticks[f], detections[f]
        if not (
            linked["scene_sha256"] == t["scene_sha256"] == row["scene_sha256"]
            and linked["physical_frame"] == t["physical_frame"] == row["physical_frame"]
        ):
            raise ValueError("different scene or exposure")
        points = project(
            mesh, t["camera_world_matrix"], float(attrs["fov"]), width, height
        )
        boxes = [d["box"] for d in row["detections"] if d["class_id"] == 0]

        def covered_points(box):
            x, y, right, bottom = box
            return {
                name
                for name, (u, v) in points.items()
                if x <= u * 640 / width <= right and y <= v * 384 / height <= bottom
            }

        covered = [covered_points(box) for box in boxes]
        rows.append(
            dict(
                frame=f,
                physical_frame=linked["physical_frame"],
                points_px=points,
                max_joints_in_one_box=max(map(len, covered), default=0),
                torso_head_in_one_box=any(
                    set(TORSO_HEAD) <= names for names in covered
                ),
                native_timing=verdicts.get(f, {}).get("timing", "unread"),
            )
        )
    return dict(
        sampled=len(rows),
        torso_head_visible=sum(set(TORSO_HEAD) <= r["points_px"].keys() for r in rows),
        torso_head_in_person_box=sum(r["torso_head_in_one_box"] for r in rows),
        at_least_two_visible=sum(len(r["points_px"]) >= 2 for r in rows),
        at_least_two_in_person_box=sum(r["max_joints_in_one_box"] >= 2 for r in rows),
        two_in_box_and_on_time=sum(
            r["max_joints_in_one_box"] >= 2 and r["native_timing"] == "time_eligible"
            for r in rows
        ),
        frames=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "visual", "wire", "output"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    a.output.write_text(
        json.dumps(check(a.run, a.visual, a.wire), indent=2, allow_nan=False) + "\n"
    )
