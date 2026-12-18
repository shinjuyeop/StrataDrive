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
from deploy.m14_sampling import (
    WIDTH, HEIGHT, W, H, HORIZON as HORIZON, SCALES, axis_map as axis_map, project_box, sampling_maps,
)


# Match the source pixels per model pixel at the optical axis and horizon.
# The final network input is square, unlike the W x H transport image.
PROFILES = {'standard': SCALES, 'quarter': {'quarter': .25}, 'square': {'square': [.25 * H/W, .25]}}


def detect(detector, pixels, maps, slope):
    import cv2
    begin = time.monotonic_ns()
    image = cv2.remap(pixels, *maps, interpolation=cv2.INTER_LINEAR).tobytes()
    ready = time.monotonic_ns()
    boxes, times = detector.infer(image)
    results = [dict(class_id=int(k), score=float(s), box=project_box(b, slope)) for k, s, b in boxes]
    return dict(times_ms=[v/1e6 for v in times], detections=results,
                prepare_map_ms=(ready-begin)/1e6, elapsed_ms=(time.monotonic_ns()-begin)/1e6)


def benchmark(frames, runtime, *, scales=SCALES):
    import cv2
    from m12_1c_perception import ProfileDetector

    cv2.setNumThreads(1)
    maps = {k: sampling_maps(s) for k, s in scales.items()}
    views = list(scales)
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
                    detect(worker, pixels, maps[views[0]], scales[views[0]])
            for view in views:
                row[view] = detect(worker, pixels, maps[view], scales[view])
            views = views[1:] + views[:1]
    return dict(backend=worker.version, model=MODEL, library=RESIZE, rows=rows,
                opencv=cv2.__version__, scales=scales)


def vehicle_overlap(records, view):
    """Measure class confusion separately from the exact passenger-car metric."""
    from audit_m11_metric_world import iou
    from deploy.m14_camera_sequence import continuity

    matches = []
    for row in records:
        matches.append(any(b['class_id'] in (2, 5, 7) and iou(b['box'], row['box']) >= .30
                           for b in row[view]['detections']))
    far = [hit for row, hit in zip(records, matches, strict=True) if row['range_m'] >= 102]
    return dict(**continuity(matches), first=matches[0], beyond_102m=sum(far),
                window=''.join('1' if hit else '0' for hit in matches))


def compare(manifest, output, *, scales=SCALES):
    from audit_m11_localization import p95
    from audit_m11_metric_world import iou
    from deploy.m14_camera_sequence import score

    report = score(manifest, output, views=tuple(scales))
    data = json.loads(output.read_bytes())
    if data['scales'] != scales:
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
        for view in scales:
            hits = {}
            for row in records:
                labels = {b['class_id'] for b in row[view]['detections'] if iou(b['box'], row['box']) >= .30}
                for label in labels:
                    hits[label] = hits.get(label, 0)+1
            summary['overlap_by_class'][view] = hits
            if scales != SCALES:
                summary.setdefault('vehicle_overlap', {})[view] = vehicle_overlap(records, view)
    return dict(report, opencv=data['opencv'], backend=data['backend'], scales=scales)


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
    for action in (bench, evaluate):
        action.add_argument('--sampling', choices=PROFILES, default='standard')
    args = parser.parse_args()
    scales = PROFILES[args.sampling]
    if args.action == 'benchmark':
        result = benchmark(args.frames, args.runtime, scales=scales)
    else:
        if len(args.pairs) % 2:
            parser.error('provide alternating manifests and measurements')
        cases = list(zip(args.pairs[::2], args.pairs[1::2]))
        count = distinct_groups(json.loads(a.read_bytes()) for a, _ in cases)
        result = dict(unique_images=count, batches=[compare(a, b, scales=scales) for a, b in cases])
    print(json.dumps(result, allow_nan=False, indent=2))
