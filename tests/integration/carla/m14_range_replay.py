"""Offline M14 sight-distance study from S01 obstacle trials. No driving authority."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from audit_m11_localization import p95
from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH, array, bbox_geometry, iou, read_pixels, rotation
from evidence_io import json_rows, read_json


def surface(image, box, pitch, limit=80.):
    """Apply the production 9x9 pixel sampling and first-depth-cluster rule offline."""
    left, top, right, bottom = box
    if not (0 <= left < right <= WIDTH and 0 <= top < bottom <= HEIGHT):
        raise ValueError('invalid box')
    fractions = (np.arange(9)+.5)/9
    cols = np.unique((left+(right-left)*(.35+.30*fractions)).astype(int))
    rows = np.unique((top+(bottom-top)*(.40+.35*fractions)).astype(int))
    u, v = (a.ravel() for a in np.meshgrid(cols, rows))
    b, g, r = image[v, u, :3].astype(float).T
    depth = (r+256*g+65536*b)*1000/16777215
    def distance(axial, col, row):
        x = axial*(math.cos(pitch)-math.sin(pitch)*(HEIGHT/2-row-.5)/FOCAL)
        return np.hypot(x, axial*(WIDTH/2-col-.5)/FOCAL)
    ranges = distance(depth, u, v)
    idx = np.flatnonzero((depth > 0) & (depth < 999.9) & (ranges >= 2) & (ranges <= limit))
    idx = idx[np.argsort(depth[idx])]
    breaks = np.flatnonzero(np.diff(depth[idx]) > .25+.01*depth[idx[:-1]])+1
    for group in np.split(idx, breaks):
        if len(group) >= 20:
            k = len(group)//2
            return float(distance(depth[group[k]], np.partition(u[group], k)[k], np.partition(v[group], k)[k]))
    return None


def summarize(rows):
    longest = streak = success = 0
    errors = []
    confirmation = None
    for row in rows:
        error = row['error_m']
        if error is not None:
            errors.append(error)
        if error is None or error > .5:
            streak += 1
            longest = max(longest, streak)
            success = 0
        else:
            streak = 0
            success += 1
            if success == 4 and confirmation is None:
                confirmation = row['range_m']
    return dict(samples=len(rows), rgb_matches=sum(r['rgb'] for r in rows),
                measured=len(errors), p95_abs_error_m=p95(errors) if errors else None,
                max_abs_error_m=max(errors, default=None), within_half_m=sum(e <= .5 for e in errors),
                max_consecutive_misses_or_over_half_m=longest, first_four_at_m=confirmation)


def evaluate(trial):
    config = read_json(trial/'metric-config.json')
    name, = config['targets']
    category = {'stopped-car': 2, 'pedestrian': 0}[name]
    profile = config['profile']
    if (profile['camera_width'], profile['camera_height'], profile['camera_fov_deg']) != (WIDTH, HEIGHT, 90):
        raise ValueError('unsupported calibration')
    errors = []
    count = 0
    for pair, image in zip(json_rows(trial/'metric-pairs.jsonl'), json_rows(trial/'metric-gt.jsonl'), strict=True):
        frame = pair['frame']
        if (image['frame'] != frame or pair['rgb']['frame'] != frame or pair['depth']['frame'] != frame
                or pair['depth']['source_ns'] != pair['source_ns'] or pair['rgb']['source_ns'] != pair['source_ns']
                or (count and frame != previous+10) or image['rgb_pose'] != image['depth_pose']):
            raise ValueError('unsynchronized evidence')
        previous = frame
        count += 1
        pose = image['rgb_pose']
        camera = np.array(pose['location']), rotation(*pose['rotation'])
        truth = bbox_geometry(config['targets'][name], image['targets'][name], camera, require_metric_range=False)
        if not truth or not 25 < truth['range_m'] <= 80:
            continue
        if errors and frame != errors[-1]['frame']+10:
            raise ValueError('discontinuous approach')
        # Choose by RGB score alone. Use the projected target only for scoring.
        detection = max((d for d in pair['detections'] if d['class_id'] == category),
                        key=lambda d: d['score'], default=None)
        match = bool(detection and iou(detection['box'], truth['box']) >= .30)
        estimate = None
        if match:
            estimate = surface(array(read_pixels(trial, pair['depth'])), detection['box'],
                               math.radians(profile['camera_pitch_deg']))
        errors.append(dict(frame=frame, range_m=float(truth['range_m']), rgb=match,
                           error_m=None if estimate is None else abs(float(truth['range_m'])-estimate)))
    if count != 450 or not errors or errors[0]['range_m'] < 79 or errors[-1]['range_m'] > 26:
        raise ValueError('incomplete approach')
    return dict(target=name, full_approach=summarize(errors),
                bands=[dict(near_m=a, far_m=b, **summarize([r for r in errors if a < r['range_m'] <= b]))
                       for a, b in [(60, 80), (40, 60), (25, 40)]],
                sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in [trial/'metric-config.json', trial/'metric-pairs.jsonl', trial/'metric-gt.jsonl']})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', type=Path, nargs='+')
    args = parser.parse_args()
    print(json.dumps([evaluate(p) for p in args.trials], indent=2, allow_nan=False))
