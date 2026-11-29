"""Inspect current-image person proposals in the existing six views at the right border."""
import argparse
from collections import Counter
import json
from pathlib import Path

from endurance_recording_v1 import RawReader
from quality_shadow_v1 import detector, predict
from quality_views import box_observations


def iou(a, b):
    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0, min(a[3], b[3]) - max(a[1], b[1])
    )
    return intersection / (
        (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    )


def inspect(folder):
    report = json.loads((folder / "result.json").read_bytes())
    images = {im["frame"]: im for im in report["raw"]}
    rows = report["inference"]
    if any(d["class_id"] != 0 for row in rows for d in row["detections"]):
        raise ValueError("this comparison expects the single-pedestrian scene")
    unusual = {i for i, row in enumerate(rows) if len(row["detections"]) != 1}
    selected = sorted(
        {j for i in unusual for j in (i - 1, i, i + 1) if 0 <= j < len(rows)}
    )
    reader = RawReader(folder)
    records = []
    try:
        edge = "quality_edge_consensus_sha256" in report["quality_binding"]
        with detector([0, 1, 3, 5, 7, 9], True, True, True, True, edge) as (
            model,
            spec,
        ):
            if spec != report["quality_binding"]:
                raise ValueError("different detector")
            for i in selected:
                r = rows[i]
                f = r["renderer_frame"]
                boxes = predict(model, reader.read(images[f]))["detections"]
                if boxes != r["detections"]:
                    raise ValueError(f"changed final boxes at frame {f}")
                proposals = []
                for view, rect, flip in model.views.windows:
                    raw = model.views.outputs[rect, bool(flip)]
                    obs, _ = box_observations(raw, rect, flip, view)
                    # The clipped person reaches the rightmost 2% and spans at least
                    # a fifth of image height in this recorded scenario.
                    proposals.extend(
                        a
                        for a in obs
                        if a[2] == 0 and a[6] >= 0.98 * 640 and a[7] - a[5] >= 0.2 * 384
                    )
                best = max((a[3] for a in proposals), default=0)
                pairs = [
                    min(a[3], b[3])
                    for j, a in enumerate(proposals)
                    for b in proposals[j + 1 :]
                    if a[0] != b[0] and iou(a[4:], b[4:]) >= 0.55
                ]
                records.append(
                    dict(
                        frame=f,
                        final_boxes=len(boxes),
                        best_score=best,
                        best_score_supported_by_two_views=max(pairs, default=0),
                        full_view_best=max(
                            (a[3] for a in proposals if a[0] == 0), default=0
                        ),
                        final_pair_iou=iou(boxes[0]["box"], boxes[1]["box"])
                        if len(boxes) == 2
                        else None,
                    )
                )
    finally:
        reader.close()
    missed = [r for r in records if r["final_boxes"] == 0]
    return dict(
        frames_replayed=len(records),
        final_counts=dict(Counter(r["final_boxes"] for r in records)),
        empty_with_raw_person=sum(r["best_score"] > 0 for r in missed),
        empty_with_two_views_at_060=sum(
            r["best_score_supported_by_two_views"] >= 0.6 for r in missed
        ),
        frames=records,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    a.output.write_text(json.dumps(inspect(a.folder), indent=2, allow_nan=False) + "\n")
