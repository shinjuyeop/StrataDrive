"""Offline comparison of full-frame sampling maps on the calibrated M11 camera."""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import json
from pathlib import Path
import time

import numpy as np

from deploy.m14_camera_views import MODEL, RESIZE, detector_config

WIDTH, HEIGHT = 2560, 1536
W, H = 960, 576
HORIZON = HEIGHT/2 - WIDTH/2*np.tan(np.deg2rad(5))
SCALES = {'uniform': WIDTH/W, 'native': 1., 'double': .5}


def axis_map(coords, length, pivot, slope):
    """Coordinates are pixel boundaries. Match the horizon and both image edges."""
    mid = pivot * W/WIDTH
    delta = coords - mid
    radius = np.where(delta < 0, mid, length-mid)
    return pivot + delta * (slope + (WIDTH/W-slope)*(delta/radius)**2)


def project_box(box, slope):
    coords = np.asarray(box, dtype=float)
    if (coords.shape != (4,) or not np.isfinite(coords).all() or
            not (0 <= coords[0] < coords[2] <= W and 0 <= coords[1] < coords[3] <= H)):
        raise ValueError('invalid detection bounds')
    coords = coords.copy()
    coords[::2] = axis_map(coords[::2], W, WIDTH/2, slope)
    coords[1::2] = axis_map(coords[1::2], H, HORIZON, slope)
    return coords.tolist()


def sampling_maps(slope):
    import cv2
    x = axis_map(np.arange(W)+.5, W, WIDTH/2, slope)-.5
    y = axis_map(np.arange(H)+.5, H, HORIZON, slope)-.5
    return cv2.convertMaps(*np.meshgrid(x.astype('f'), y.astype('f')), cv2.CV_16SC2)


def detect(detector, pixels, maps, slope):
    import cv2
    begin = time.monotonic_ns()
    image = cv2.remap(pixels, *maps, interpolation=cv2.INTER_LINEAR).tobytes()
    ready = time.monotonic_ns()
    boxes, times = detector.infer(image)
    results = [dict(class_id=int(k), score=float(s), box=project_box(b, slope)) for k, s, b in boxes]
    return dict(times_ms=[v/1e6 for v in times], detections=results,
                prepare_map_ms=(ready-begin)/1e6, elapsed_ms=(time.monotonic_ns()-begin)/1e6)


def benchmark(frames, runtime):
    import cv2
    from m12_1c_perception import ProfileDetector

    cv2.setNumThreads(1)
    maps = {k: sampling_maps(s) for k, s in SCALES.items()}
    views = list(SCALES)
    rows = json.loads((frames/'manifest.json').read_bytes())
    with ExitStack() as stack:
        worker = ProfileDetector(detector_config(runtime), stack)
        for i, row in enumerate(rows):
            if Path(row['file']).name != row['file'] or set(row).intersection(views):
                raise ValueError('invalid sample')
            with gzip.open(frames/row['file'], 'rb') as stream:
                raw = stream.read(WIDTH*HEIGHT*4+1)
            if len(raw) != WIDTH*HEIGHT*4 or hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ValueError('invalid image')
            pixels = np.frombuffer(raw, np.uint8).reshape(HEIGHT, WIDTH, 4)
            if i == 0:
                for _ in range(10):
                    detect(worker, pixels, maps['uniform'], SCALES['uniform'])
            for view in views:
                row[view] = detect(worker, pixels, maps[view], SCALES[view])
            views = views[1:] + views[:1]
    return dict(backend=worker.version, model=MODEL, library=RESIZE, rows=rows,
                opencv=cv2.__version__, scales=SCALES)


def compare(manifest, output):
    from audit_m11_localization import p95
    from audit_m11_metric_world import iou
    from deploy.m14_camera_sequence import score

    report = score(manifest, output, views=tuple(SCALES))
    data = json.loads(output.read_bytes())
    if data['scales'] != SCALES:
        raise ValueError('unexpected sampling map')
    for view, metrics in report['detector'].items():
        for field in ('elapsed_ms', 'prepare_map_ms'):
            values = [row[view][field] for row in data['rows']]
            if any(not np.isfinite(v) or v <= 0 for v in values):
                raise ValueError('invalid pipeline duration')
            metrics[field] = dict(p95=p95(values), maximum=max(values))
        for row in data['rows']:
            timing = row[view]
            if timing['elapsed_ms'] < timing['prepare_map_ms'] + timing['times_ms'][3]:
                raise ValueError('overlapping stage durations')
    for case, summary in report['cases'].items():
        if not summary.get('after_trigger'):
            continue
        records = [row for row in data['rows'] if row['case'] == case]
        summary['overlap_by_class'] = {}
        for view in SCALES:
            hits = {}
            for row in records:
                labels = {b['class_id'] for b in row[view]['detections'] if iou(b['box'], row['box']) >= .30}
                for label in labels:
                    hits[label] = hits.get(label, 0)+1
            summary['overlap_by_class'][view] = hits
    return dict(report, opencv=data['opencv'], backend=data['backend'], scales=SCALES)


def distinct_groups(groups):
    seen = set()
    for group in groups:
        for row in group:
            if row['sha256'] in seen:
                raise ValueError('repeated RGB exposure')
            seen.add(row['sha256'])
    return len(seen)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='action', required=True)
    bench = subs.add_parser('benchmark')
    bench.add_argument('frames', type=Path)
    bench.add_argument('runtime', type=Path)
    evaluate = subs.add_parser('compare')
    evaluate.add_argument('pairs', type=Path, nargs='+', metavar='manifest-or-output')
    args = parser.parse_args()
    if args.action == 'benchmark':
        result = benchmark(args.frames, args.runtime)
    else:
        if len(args.pairs) % 2:
            parser.error('provide alternating manifests and measurements')
        cases = list(zip(args.pairs[::2], args.pairs[1::2]))
        count = distinct_groups(json.loads(a.read_bytes()) for a, _ in cases)
        result = dict(unique_images=count, batches=[compare(a, b) for a, b in cases])
    print(json.dumps(result, allow_nan=False, indent=2))
