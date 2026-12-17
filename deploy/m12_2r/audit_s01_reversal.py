"""Score a recorded three-exposure vehicle reversal against the physical actor.

This reproduces the association tests on saved measurements, not an inference
or a closed-loop replay. Scoring is the only consumer of the target geometry.
"""
import argparse
import json
import math
from pathlib import Path

from audit_m11_metric_world import iou
from audit_s01_follow import projected_box
from audit_s01_obstacle import car_geometry, require


def residual(prior, current):
    dt = (current["source_ns"] - prior["source_ns"]) * 1e-9
    predicted = [x + v * dt for x, v in zip(prior["world_m"], prior["world_velocity"], strict=True)]
    return math.dist(predicted, current["world_m"])


def score(tracks):
    a, b, c = tracks
    require(a["class_id"] == c["class_id"] and {a["class_id"], b["class_id"]} == {2, 7}
            and len({t["id"] for t in tracks}) == 3, "not distinct vehicle labels and identities")
    require(all(t["status"] == 1 and t["observations"] >= 3 and t["world_velocity"][0] >= .4
                for t in (a, b)), "no measured motion")
    for old, new in ((a, b), (b, c), (a, c)):
        require(0 < new["source_ns"] - old["source_ns"] <= 150_000_000 and
                new["source_ns"] < old["expires_ns"], "expired association")
    overlaps = [iou(p["box"], q["box"]) for p, q in ((a, b), (b, c), (a, c))]
    errors = [residual(p, q) for p, q in ((a, b), (b, c), (a, c))]
    require(min(overlaps[0], overlaps[2]) >= .90 and max(errors) <= .15, "inconsistent surface")
    return dict(frames=[t["frame"] for t in tracks], classes=[t["class_id"] for t in tracks],
                iou_ab_bc_ac=overlaps, residual_m_ab_bc_ac=errors,
                direct_return=overlaps[1] >= .90, observed_return_count=c["observations"])


def audit(run, first):
    trial = json.loads((run / "trial/result.json").read_bytes())
    target = trial["obstacle"]["target"]
    require(trial["binding"]["fixture_lead_actor"] == str(target["id"]), "wrong target")
    samples = []
    car_geometry(run, lead_log=samples)
    physical = {s["frame"]: s for s in samples}
    packets = json.loads((run / "trial/shadow-transport.json").read_bytes())
    images = [q for q in packets if first <= q["frame"] <= first + 14]
    require([q["frame"] for q in images] == [first, first+7, first+14], "broken cadence")
    tracks, overlap = [], []
    for q in images:
        frame = q["frame"]
        scene = q["nx_metric"]
        require(scene["accepted"] and scene["status"] == 0 and scene["corridor"]["status"] == 1
                and scene["frame"] == frame and scene["source_ns"] == q["source_ns"], "wrong scene")
        # Old lost tracks were appended after association. Only current
        # detections may participate in the single-surface test.
        track, = [t for t in scene["tracks"] if t["frame"] == frame]
        (label, confidence, box), = q["detections"]
        require(track["class_id"] == label and track["observations"] and track["status"] != 2
                and confidence >= .60 and iou(box, track["box"]) > .99
                and track["source_ns"] == q["source_ns"], "unsupported track")
        overlap.append(iou(projected_box(physical[frame], target["vertices"]), box))
        tracks.append(track)
    require(min(overlap) >= .30, "different physical lead")
    return dict(run=trial["binding"]["run"], lead=target["id"], physical_iou=overlap, **score(tracks))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("first", type=int)
    print(json.dumps(audit(**vars(parser.parse_args())), indent=2, allow_nan=False))
