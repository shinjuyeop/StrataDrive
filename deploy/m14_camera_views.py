"""Offline view comparison on archived S01 frames. Never sends results to a controller."""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import json
import math
from pathlib import Path
import shutil
import time
from types import SimpleNamespace

import numpy as np

MODEL = 'ae8e94afe206a7323a9472a4d0be2fe4adf4b3c70e04d99d5dd3bab286c2a863'
RESIZE = 'c794c51f3a997605081c8faef38220ed5bbc124fc45c41a703fe29f534dd1a81'
VIEWS = ('wide', 'center')
LABELS = {'pedestrian': 0, 'lead': 2, 'stopped-car': 2}


def sample(trials, dest):
    from evidence_io import json_rows, read_json
    from m14_obstacle import bbox_geometry, read_pixels, rotation, visible_surface

    dest.mkdir(parents=True)
    rows = []
    for trial in trials:
        targets = read_json(trial/'metric-config.json')['targets']
        name, = targets
        if name not in LABELS:
            raise ValueError('unexpected S01 target')
        pairs = {p['frame']: p for p in json_rows(trial/'metric-pairs.jsonl')}
        seen = set()
        for item in json_rows(trial/'metric-gt.jsonl'):
            frame = item['frame']
            pair = pairs[frame]
            pose = item['rgb_pose']
            if pose != item['depth_pose'] or frame != pair['depth']['frame'] or frame != pair['rgb']['frame']:
                raise ValueError('mismatched exposure')
            camera = np.array(pose['location']), rotation(*pose['rotation'])
            actor = item['targets'][name]
            gt = bbox_geometry(targets[name], actor, camera, require_metric_range=False)
            if not gt or not 2 <= gt['range_m'] < 80:
                continue
            index = int(gt['range_m']//(1 if name == 'lead' else 2))
            if index in seen:
                continue
            seen.add(index)
            read_pixels(trial, pair['rgb'])  # Check native length and SHA-256 before moving.
            visible = visible_surface(trial, pair, gt['box'], camera, actor, targets[name])
            filename = f'{name}-{frame}.gz'
            if (dest/filename).exists():
                raise ValueError('duplicate target frame')
            shutil.copyfile(trial/pair['rgb']['path'], dest/filename)
            rows.append(dict(target=name, frame=frame, source_ns=pair['source_ns'], sha256=pair['rgb']['sha256'],
                             file=filename, box=gt['box'], visible=bool(visible), range_m=float(gt['range_m']),
                             reference=pair['detections']))
    if not rows:
        raise ValueError('no eligible frames')
    (dest/'manifest.json').write_text(json.dumps(rows, indent=1, allow_nan=False)+'\n')


def dual_image(raw):
    if len(raw) == 960*576*4:
        upper = np.frombuffer(raw, np.uint8).reshape(576, 960, 4)[64:352]
    else:
        upper = np.frombuffer(raw, np.uint8).reshape(288, 960, 4)
    lower = np.repeat(np.repeat(upper[56:200, 240:720], 2, axis=0), 2, axis=1)
    return np.concatenate((upper, lower)).tobytes()


def remap(detections):
    result = []
    for k, s, b in detections:
        x1, y1, x2, y2 = b
        if not (0 <= x1 < x2 <= 960 and 0 <= y1 < y2 <= 576):
            continue
        if y2 <= 288:
            box = np.array(b)+[800, 544, 800, 544]
            view = 'center'
        elif y1 >= 288:
            box = np.array(b)*.5+[1040, 456, 1040, 456]
            view = 'horizon'
        else:
            continue
        result.append(dict(class_id=int(k), score=float(s), box=box.tolist(), view=view))
    return result


def predict(worker, raw, view):
    if view == 'dual':
        start = time.monotonic_ns()
        boxes, timing = worker.infer(dual_image(raw))
        results = remap(boxes)
        return dict(times_ms=[v*1e-6 for v in timing], total_ms=(time.monotonic_ns()-start)/1e6,
                    detections=results)

    if view == 'wide':
        from m12_1c_perception import resize_archived
        image = resize_archived(raw, (960, 576))
        scale, shift = 2560/960, np.zeros(4)
    elif view in ('zoom4', 'zoom6'):
        factor = int(view[-1])
        x, y = 480-480//factor, 176-288//factor
        region = np.frombuffer(raw, np.uint8).reshape(576, 960, 4)[y:y+576//factor, x:x+960//factor]
        image = np.repeat(np.repeat(region, factor, axis=0), factor, axis=1).tobytes()
        scale, shift = 1/factor, np.array([800+x, 480+y]*2)
    elif view == 'horizon':
        # Far benchmarks send only the losslessly cropped 960 x 576 centre.
        region = np.frombuffer(raw, np.uint8).reshape(576, 960, 4)[32:320, 240:720]
        image = np.repeat(np.repeat(region, 2, axis=0), 2, axis=1).tobytes()
        scale, shift = .5, np.array([1040, 512, 1040, 512])
    elif view == 'center' and len(raw) == 960*576*4:
        image = raw
        scale, shift = 1, np.array([800, 480, 800, 480])
    elif view == 'center':
        image = np.frombuffer(raw, np.uint8).reshape(1536, 2560, 4)[480:1056, 800:1760].copy().tobytes()
        scale, shift = 1, np.array([800, 480, 800, 480])
    else:
        raise ValueError('unknown view')
    boxes, timing = worker.infer(image)
    return dict(times_ms=[v*1e-6 for v in timing],
                detections=[dict(class_id=int(k), score=float(s), box=(np.array(b)*scale+shift).tolist())
                            for k, s, b in boxes])


def detector_config(runtime):
    return SimpleNamespace(model=runtime/'models/dfine-n-640.onnx', sha256=MODEL,
                          library=runtime/'deps/resize-960-640.so', library_sha256=RESIZE,
                          mode='binding', image_health=True, preload=False, profile=False,
                          width=960, height=576, size=640, engine=None)


def benchmark(frames, runtime, *, far_crops=False, zoom=False):
    from m12_1c_perception import ProfileDetector

    cfg = detector_config(runtime)
    if zoom and not far_crops:
        raise ValueError('zoom requires far crops')
    size = 960*576*4 if far_crops else 2560*1536*4
    views = ('center', 'horizon', 'dual') if far_crops else VIEWS
    rows = json.loads((frames/'manifest.json').read_text())
    if zoom:
        views = ('zoom4', 'zoom6')
    with ExitStack() as stack:
        worker = ProfileDetector(cfg, stack)
        for i, row in enumerate(rows):
            filename = row['file']
            if Path(filename).name != filename:
                raise ValueError('unexpected frame path')
            with gzip.open(frames/filename, 'rb') as stream:
                raw = stream.read(size+1)
            if len(raw) != size or hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ValueError('changed RGB input')
            if i == 0:
                for _ in range(10):
                    predict(worker, raw, 'horizon' if far_crops else 'wide')
            for view in (views if i % 2 else reversed(views)):
                row[view] = predict(worker, raw, view)
    return dict(backend=worker.version, model=MODEL, library=RESIZE, rows=rows)


def report(data):
    from audit_m11_metric_world import iou
    from audit_m11_localization import p95

    if (data['model'], data['library']) != (MODEL, RESIZE):
        raise ValueError('unexpected model or resize library')
    rows = data['rows']
    if not rows or len({(r['target'], r['frame']) for r in rows}) != len(rows):
        raise ValueError('empty or repeated exposures')
    timing, groups = {}, {}
    for view in VIEWS:
        timing[view] = {}
        for i, stage in enumerate(('prepare', 'inference', 'decode', 'total')):
            values = [row[view]['times_ms'][i] for row in rows]
            if any(not math.isfinite(t) or t < 0 for t in values):
                raise ValueError('invalid detector timing')
            timing[view][stage] = dict(p95_ms=p95(values), max_ms=max(values))
    for row in rows:
        if not row['visible']:
            continue
        name, d = row['target'], row['range_m']
        if not 2 <= d < 80:
            raise ValueError('invalid target distance')
        x, y, u, v = row['box']
        counts = dict(samples=1, clipped=int(x < 800 or y < 480 or u > 1760 or v > 1056))
        for mode in ('reference', *VIEWS):
            boxes = row[mode] if mode == 'reference' else row[mode]['detections']
            counts[mode] = int(any(b['class_id'] == LABELS[name] and iou(b['box'], row['box']) >= .30
                                   for b in boxes))
        bucket = '2-25' if d < 25 else '25-50' if d < 50 else '50-80'
        for key in ('all', name, name+' '+bucket):
            group = groups.setdefault(key, {})
            for field, count in counts.items():
                group[field] = group.get(field, 0) + count
    if not groups:
        raise ValueError('missing visible target')
    return dict(exposures=len(rows), visible=groups, detector=timing, backend=data['backend'],
                model=MODEL, library=RESIZE, control_enabled=False, realtime_evaluated=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='action', required=True)
    select = subs.add_parser('sample')
    select.add_argument('output', type=Path)
    select.add_argument('trials', nargs='+', type=Path)
    bench = subs.add_parser('benchmark')
    bench.add_argument('frames', type=Path)
    bench.add_argument('runtime', type=Path)
    bench.add_argument('--zoom', action='store_true')
    bench.add_argument('--far-crops', action='store_true')
    subs.add_parser('report').add_argument('results', type=Path)
    args = parser.parse_args()
    if args.action == 'sample':
        sample(args.trials, args.output)
    elif args.action == 'benchmark':
        print(json.dumps(benchmark(args.frames, args.runtime, far_crops=args.far_crops, zoom=args.zoom), allow_nan=False))
    else:
        raw = args.results.read_bytes()
        result = report(json.loads(raw))
        result['benchmark_sha256'] = hashlib.sha256(raw).hexdigest()
        print(json.dumps(result, indent=2, allow_nan=False))
