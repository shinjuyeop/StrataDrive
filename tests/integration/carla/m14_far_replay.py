"""Offline 80–120 m tests. Transfer pixels alone. Score against local geometry after inference."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from deploy.m14_camera_views import LABELS, MODEL, RESIZE
from audit_m11_metric_world import array, bbox_geometry, iou, read_pixels, rotation
from evidence_io import json_rows, read_json
from m14_obstacle import visible_surface
from m14_range_replay import summarize, surface

TARGETS = ('stopped-car', 'pedestrian')
VIEWS = ('center', 'horizon', 'dual')


def ground(root):
    """Screen raw road pixels on moving frames, including braking. Does not check for actors."""
    from m14_long_range import projection
    trial = root/'trial'
    rows = {r['frame']: r for r in json_rows(root/'audit/evaluation-only.jsonl')}
    path = trial/'metric-pairs.jsonl'
    values = []
    previous = None
    for pair in json_rows(path):
        frame = pair['frame']
        if ((previous is not None and frame != previous+10) or pair['depth']['frame'] != frame or
                pair['depth']['source_ns'] != pair['source_ns']):
            raise ValueError('missing or mismatched depth')
        previous = frame
        row = rows[frame]
        if row['speed'] < 1 or row['protection']:
            continue
        fit = projection(array(read_pixels(trial, pair['depth'])), horizon=120)
        distance = fit['contiguous']+2 if fit else 0
        values.append([frame, round(row['speed']*3.6, 4), distance, row['normal_stop']])
    if not values:
        raise ValueError('no moving exposures')
    return dict(case=root.name, samples=len(values), histogram=Counter(v[2] for v in values),
                pairs_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), values=values)


def scenes(trial):
    meta = read_json(trial/'metric-config.json')
    calibration = meta['profile']
    if [calibration[k] for k in ('camera_width', 'camera_height', 'camera_fov_deg', 'camera_pitch_deg')] != [2560, 1536, 90, -5]:
        raise ValueError('unexpected calibration')
    name, = meta['targets']
    if name not in TARGETS:
        raise ValueError('expected one stationary vehicle or pedestrian')
    target = meta['targets'][name]
    previous = None
    for item, pair in zip(json_rows(trial/'metric-gt.jsonl'), json_rows(trial/'metric-pairs.jsonl'), strict=True):
        frame = item['frame']
        pose = item['rgb_pose']
        if (pose != item['depth_pose'] or pair['frame'] != frame or
                any(pair[k]['frame'] != frame or pair[k]['source_ns'] != pair['source_ns'] for k in ('rgb', 'depth'))):
            raise ValueError('unsynchronized frame')
        camera = np.array(pose['location']), rotation(*pose['rotation'])
        actor = item['targets'][name]
        gt = bbox_geometry(target, actor, camera, require_metric_range=False)
        if not gt or not 80 < gt['range_m'] <= 120:
            continue
        if previous is not None and frame != previous+10:
            raise ValueError('interrupted approach')
        previous = frame
        visible = bool(visible_surface(trial, pair, gt['box'], camera, actor, target))
        yield name, gt, pair, visible


def crop(trial, image):
    return array(read_pixels(trial, image))[480:1056, 800:1760].copy().tobytes()


def verify_sweep(rows):
    if len(rows) != 34:
        raise ValueError('incomplete camera sweep')
    first = rows[0]
    for i, r in enumerate(rows):
        delta = np.subtract(r['actor']['pose']['location'], r['camera']['location'])
        yaw = math.radians(r['camera']['rotation'][2])
        forward = delta[0]*math.cos(yaw)+delta[1]*math.sin(yaw)
        side = delta[1]*math.cos(yaw)-delta[0]*math.sin(yaw)
        if not (r['index'] == i and r['frame'] == first['frame']+2*i and
                abs((r['elapsed']-first['elapsed'])-.1*i) < 1e-5 and
                r['actor']['pose'] == first['actor']['pose'] and math.hypot(*r['actor']['velocity_ue']) < .001 and
                abs(forward-(132-i*60/36)) < .01 and abs(side-first['lateral']) < .01 and
                abs(r['camera']['rotation'][1]+5.) < .001):
            raise ValueError('unexpected camera motion or target')


def probe_scenes(trial):
    """Audit both the held positions and the 10 Hz camera-only sequences."""
    if (trial/'exit.txt').read_text().strip() != '130':
        raise ValueError('incomplete stationary probe')
    for name in TARGETS:
        rows = list(json_rows(trial/(name+'.jsonl')))
        if not rows:
            raise ValueError('empty probe')
        sweep = 'index' in rows[0]
        if sweep:
            verify_sweep(rows)
        elif [r['distance'] for r in rows] != [82, 92, 96, 98, 99, 100, 101, 102, 103, 104, 105, 106,
                                               108, 110, 112, 114, 116, 118, 120, 122, 124]:
            raise ValueError('incomplete static sequence')
        for item in rows:
            pair, frame, pose = item['pair'], item['frame'], item['camera']
            if name != item['target'] or any(pair[k]['frame'] != frame for k in ('rgb', 'depth')):
                raise ValueError('stationary probe mismatch')
            camera = np.array(pose['location']), rotation(*pose['rotation'])
            actor, target = item['actor'], item['bbox']
            truth = bbox_geometry(target, actor, camera, require_metric_range=False)
            if truth is None:
                raise ValueError('missing stationary projection')
            visible = bool(visible_surface(trial, pair, truth['box'], camera, actor, target))
            if visible != item['visible']:
                raise ValueError('inconsistent stationary depth')
            yield name, truth, dict(pair, lateral=item['lateral'] if sweep else None), visible


def sample(trials, dest, *, probe=False):
    dest.mkdir(parents=True)
    files = []
    for trial in trials:
        for _, _, pair, _ in (probe_scenes if probe else scenes)(trial):
            pixels = crop(trial, pair['rgb'])
            name = f'{len(files):05d}.gz'
            (dest/name).write_bytes(gzip.compress(pixels, 1, mtime=0))
            files.append(dict(file=name, sha256=hashlib.sha256(pixels).hexdigest()))
    if not files:
        raise ValueError('empty input')
    (dest/'manifest.json').write_text(json.dumps(files)+'\n')


def measure(label, truth, detections, image, wide):
    best = max((d for d in detections if d['class_id'] == label), key=lambda d: d['score'], default=None)
    return measure_box(best, truth, image, wide)


def measure_box(best, truth, image, wide):
    match = bool(best and iou(best['box'], truth['box']) >= .30)
    estimate = surface(image, best['box'], math.radians(-5), limit=120, wide_support=wide) if match else None
    error = None if estimate is None else abs(float(truth['range_m'])-estimate)
    return dict(range_m=truth['range_m'], rgb=match, error_m=error)


def vehicle_label(truth, detections, image):
    """Single-target diagnostic. Select by score alone, then check against geometry."""
    best = max((d for d in detections if d['class_id'] in (2, 5, 7)), key=lambda d: d['score'], default=None)
    result = measure_box(best, truth, image, True)
    if not best:
        return 'missing'
    if not result['rgb']:
        return 'wrong_box'
    if result['error_m'] is None or result['error_m'] > .50:
        return 'wrong_range'
    return {2: 'car', 5: 'bus', 7: 'truck'}[best['class_id']]


def offsets(detection, truth, image):
    """Count range returns on translated probes, never feed these boxes to the detector."""
    left, top, right, bottom = detection['box']
    for shift in (-4, -2, 2, 4):
        delta = (right-left)*shift
        box = [left+delta, top, right+delta, bottom]
        if box[0] >= 0 and box[2] <= 2560 and iou(box, truth['box']) == 0:
            yield surface(image, box, math.radians(-5), limit=120, wide_support=True)


def score(trials, results, *, probe=False):
    data = read_json(results)
    if data['model'] != MODEL or data['library'] != RESIZE:
        raise ValueError('unexpected detector or resize library')
    views_used = ('zoom4', 'zoom6') if data['rows'] and 'zoom4' in data['rows'][0] else VIEWS
    rows = iter(data['rows'])
    reports = []
    for trial in trials:
        groups = {}
        for name, gt, pair, visible in (probe_scenes if probe else scenes)(trial):
            row = next(rows, None)
            if row is None or row['sha256'] != hashlib.sha256(crop(trial, pair['rgb'])).hexdigest():
                raise ValueError('missing or changed image')
            samples = groups.setdefault(name, [])
            key = dict(frame=pair['rgb']['frame'], range_m=gt['range_m'], visible=visible)
            key['lateral'] = pair.get('lateral')
            samples.append(key)
            if not visible:
                continue
            image = array(read_pixels(trial, pair['depth']))
            methods = {view: row[view]['detections'] for view in views_used}
            if not probe:
                methods['reference'] = pair['detections']
            for view, detections in methods.items():
                label = LABELS[name]
                if name == 'stopped-car' and view in views_used:
                    key[view+'_vehicle'] = vehicle_label(gt, detections, image)
                key[view] = measure(label, gt, detections, image, False)
                if view != 'reference':
                    key[view+'_wide'] = measure(label, gt, detections, image, True)
                if view == 'center' and name == 'pedestrian' and key[view]['rgb']:
                    best = max((d for d in detections if d['class_id'] == label), key=lambda d: d['score'])
                    key['background'] = list(offsets(best, gt, image))
        if not groups:
            raise ValueError('no eligible frames')
        for name, samples in groups.items():
            if not probe and (samples[0]['range_m'] < 119 or samples[-1]['range_m'] > 81):
                raise ValueError('incomplete approach')
            band = [r for r in samples if 102 <= r['range_m'] <= 120] if probe else samples
            seen = [r for r in band if r['visible']]
            if not probe and seen and seen != band[-len(seen):]:
                raise ValueError('broken visibility sequence')
            background = [v for r in seen for v in r.get('background', [])]
            sweep = samples[0]['lateral'] is not None
            views = {}
            names = list(views_used)+[v+'_wide' for v in views_used]
            if not probe:
                names.append('reference')
            for method in names:
                # Occlusions in a sweep are misses. Never join successes across a blind interval.
                summary = summarize([r.get(method, dict(range_m=r['range_m'], rgb=False, error_m=None))
                                     for r in (band if sweep else seen)])
                if probe and not sweep:
                    # No velocity or temporal inference from unrelated held poses.
                    summary.pop('max_consecutive_misses_or_over_half_m')
                    summary.pop('first_four_at_m')
                views[method] = summary
            report = dict(target=name, samples=len(samples), in_band=len(band), visible=len(seen),
                          farthest_visible_m=max((r['range_m'] for r in samples if r['visible']), default=None),
                          shifted_probes=len(background), shifted_returns=sum(v is not None for v in background),
                          views=views)
            if name == 'stopped-car':
                # Keep these apart from exact-class hits and exclude invisible boxes.
                report['visible_vehicle_labels'] = {
                    view: dict(Counter(r[view+'_vehicle'] for r in seen))
                    for view in views_used
                }
            if not probe:
                report['seed'] = read_json(trial/'localization-config.json')['seed']
            else:
                if sweep:
                    report['lateral_m'] = samples[0]['lateral']
                report['extended'] = any('LowStaticMeshMaxDrawDistance=18000.0' in flag
                                         for flag in read_json(trial/'command.json'))
            reports.append(report)
    if next(rows, None) is not None:
        raise ValueError('extra results')
    return dict(model=data['model'], library=data['library'], backend=data['backend'], probe=probe,
                benchmark_sha256=hashlib.sha256(results.read_bytes()).hexdigest(), trials=reports)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['sample', 'score', 'ground'])
    parser.add_argument('path', type=Path)
    parser.add_argument('trials', type=Path, nargs='*')
    parser.add_argument('--probe', action='store_true', help='score a static or translating-camera probe at 102 to 120 m')
    args = parser.parse_args()
    if args.action == 'ground':
        if args.trials or args.probe:
            parser.error('ground expects one run directory')
        print(json.dumps(ground(args.path), allow_nan=False))
    elif not args.trials:
        parser.error('missing source trials')
    elif args.action == 'sample':
        sample(args.trials, args.path, probe=args.probe)
    else:
        print(json.dumps(score(args.trials, args.path, probe=args.probe), indent=2, allow_nan=False))
