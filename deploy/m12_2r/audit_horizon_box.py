"""Inspect S01's first 2K detection and compare its camera grid with full depth."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from measure_horizon import lines, require


def samples(box):
    x, y, right, bottom = box
    require(0 <= x < right <= 2560 and 0 <= y < bottom <= 1536, "camera bounds")
    xs = {int(x + (right-x)*(.35 + (j+.5)/9*.30)) for j in range(9)}
    ys = {int(y + (bottom-y)*(.40 + (i+.5)/9*.35)) for i in range(9)}
    return len(xs)*len(ys)


def full_depth(raw, box, *, limit=1024):
    require(len(raw) == 4*2560*1536, "depth layout")
    grid = samples(box)
    x, y, right, bottom = box
    inside = max(0, math.floor(right)-math.ceil(x))*max(0, math.floor(bottom)-math.ceil(y))
    area = (math.ceil(right)-int(x))*(math.ceil(bottom)-int(y))
    if area > limit:
        return dict(pixels=area, eligible=False)
    pitch = math.radians(-5)
    ranges = []
    for v in range(int(y), math.ceil(bottom)):
        for u in range(int(x), math.ceil(right)):
            offset = 4*(v*2560+u)
            axial = int.from_bytes(raw[offset:offset+3], 'big')*1000/16777215
            if not 0 < axial < 999.9:
                return dict(pixels=area, eligible=False, invalid=True)
            forward = axial*(math.cos(pitch)-math.sin(pitch)*(768-v-.5)/1280)
            lateral = axial*(1280-u-.5)/1280
            ranges.append(math.hypot(forward, lateral))
    return dict(pixels=area, interior=inside, nearest_m=min(ranges), farthest_m=max(ranges),
                eligible=grid < 20 and inside >= 20 and min(ranges) > 80)


def first_gap(trial, packets, *, lost=False):
    match = next(((p, q) for p, q in zip(packets, packets[1:])
                  if p["detections"] and not q["detections"] and
                  (not lost or any(t["reason"] == 4 and t["status"] == 2 and t["frame"] == p["frame"]
                                   for t in q["nx_metric"]["tracks"]))), None)
    if match is None:
        return None
    prev, current = match
    frame = current["frame"]
    age = (current["source_ns"] - prev["source_ns"])*1e-9
    require(frame > prev["frame"] and age > 0, "invalid gap ordering")
    result = dict(frame=frame, previous=prev["frame"], age_s=age,
                  tracks=[t["reason"] for t in current["nx_metric"]["tracks"]])
    paths = list(trial.glob(f"*/{frame}-depth.bgra"))
    if not paths or len(prev["detections"]) != 1 or age > .15:
        return result
    label, _, box = prev["detections"][0]
    if label not in (0, 2, 7):
        return result
    speed = 3 if label == 0 else 8
    pad = math.ceil(1280*speed*age/80)+1
    left, top, right, bottom = box
    expanded = [int(left)-pad, int(top)-pad, math.ceil(right)+pad, math.ceil(bottom)+pad]
    raw = paths[0].read_bytes()
    pair, = (p for p in lines(trial/'shadow-pairs.jsonl') if p['frame'] == frame)
    require(pair["source_ns"] == current["source_ns"] and
            hashlib.sha256(raw).hexdigest() == current["depth_sha256"] == pair["depth_sha256"],
            "gap depth mismatch")
    result.update(margin_px=pad, depth_sha256=pair["depth_sha256"])
    if expanded[0] < 0 or expanded[1] < 0 or expanded[2] > 2560 or expanded[3] > 1536:
        return dict(result, out_of_view=True)
    region = full_depth(raw, expanded, limit=32768)
    region.pop("eligible")
    return dict(result, region=region)


def audit(trial):
    packets = json.loads((trial/'shadow-transport.json').read_bytes())
    require(packets, 'no transport samples')
    first = next((p for p in packets if p['detections']), None)
    if first is None:
        return dict(frame=None, boxes=[], retained=False, track_reasons=[])
    frame = first['frame']
    pair, = (p for p in lines(trial/'shadow-pairs.jsonl') if p['frame'] == frame)
    require((pair['width'], pair['height'], pair['fov_deg']) == (2560, 1536, 90)
            and pair['sampling'] == 'horizon-half-v1' and pair['source_ns'] == first['source_ns'],
            'Horizon camera')
    result = dict(frame=frame, boxes=[], retained=False, gap=first_gap(trial, packets),
                  lost_gap=first_gap(trial, packets, lost=True))
    raw = None
    for folder in ('first-detection', 'detection-pairs', 'slowest-pairs'):
        path = trial/folder/f'{frame}-depth.bgra'
        if path.exists():
            raw = path.read_bytes()
            require(hashlib.sha256(raw).hexdigest() == first['depth_sha256'] == pair['depth_sha256'],
                    'depth digest')
            result.update(retained=True, depth_sha256=pair['depth_sha256'])
            break
    for label, score, box in first['detections']:
        item = dict(label=label, score=score, box=box, unique_samples=samples(box))
        if raw is not None:
            item['full'] = full_depth(raw, box)
        result['boxes'].append(item)
    metric = first['nx_metric']
    result.update(reason=metric['reason'], track_reasons=[t['reason'] for t in metric['tracks']])
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    print(json.dumps(audit(parser.parse_args().trial), indent=2, allow_nan=False))
