"""Audit saved Orin top-six detections against the original S01 loss windows."""
import argparse
import hashlib
import json
import math
from pathlib import Path

VIEWS = ('plain', 'mild', 'native', 'double')
MODES = (*VIEWS, 'previous_width')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def next_view(cars, mode):
    """Only the preceding selected view can set the next transform."""
    if len(cars) != 1:
        return 'native'

    def restore(u):
        if mode == 'plain':
            return u
        d = u - 480
        return 480 + d * (.375 + .625 * (d / 480)**2)

    x0, _, x1, _ = cars[0]
    return 'plain' if restore(x1) - restore(x0) >= 43 else 'native'


def compare(rows, mode):
    view = 'native' if mode == 'previous_width' else mode
    missed, trucks, plain = [], [], 0
    for row in rows:
        labels = row[view]
        require(len(labels) == 6, 'missing top-six detections')
        cars = []
        truck = False
        previous = 1.
        for label, score, box in labels:
            require(type(label) is int and 0 <= score <= previous and len(box) == 4
                    and all(math.isfinite(v) for v in box), 'invalid detection')
            previous = score
            if label == 2 and score >= .60:
                require(0 <= box[0] < box[2] <= 960 and 0 <= box[1] < box[3] <= 576, 'invalid car box')
                cars.append(box)
            truck |= label == 7 and score >= .60
        if not cars:
            missed.append(row['frame'])
        if truck:
            trucks.append(row['frame'])
        plain += int(view == 'plain')
        if mode == 'previous_width':
            view = next_view(cars, view)
    return dict(detected=len(rows)-len(missed), missed=missed, truck=trucks, plain=plain)


def window(folder, source, seen):
    raw = source.read_bytes()
    rows = list(map(json.loads, raw.splitlines()))
    frames = [r['frame'] for r in rows]
    periods = {b-a for a, b in zip(frames, frames[1:])}
    require(len(rows) == 24 and periods in ({6}, {7}), 'incomplete or reordered window')
    packets = json.loads((folder/'shadow-transport.json').read_bytes())
    indexed = {r['frame']: r for r in packets}
    require(len(indexed) == len(packets), 'duplicate packet')
    for r in rows:
        require(r.get('run', folder.parent.name) == folder.parent.name, 'different trial')
        pixels = (folder/'loss-pairs'/f"{r['frame']}-rgb.bgra").read_bytes()
        digest = hashlib.sha256(pixels).hexdigest()
        require(len(pixels) == 960*576*4 and digest == r['sha'] == indexed[r['frame']]['rgb_sha256'],
                'unverified image')
        require(digest not in seen, 'image repeated across windows')
        seen.add(digest)
    return dict(first=frames[0], period=periods.pop(), sha256=hashlib.sha256(raw).hexdigest(),
                modes={mode: compare(rows, mode) for mode in MODES})


def audit(root, results, fit, held):
    require(fit and held and len(set(fit+held)) == len(fit+held), 'overlapping or missing trials')
    report, seen = {}, set()
    for group, names in [('fit', fit), ('held', held)]:
        trials = {k: window(root/k/'trial', results/(k+'.jsonl'), seen) for k in names}
        report[group] = dict(images=len(names)*24, trials=trials, detected={
            m: sum(t['modes'][m]['detected'] for t in trials.values()) for m in MODES})
    return report


def track_window(folder, records, executable, mode):
    """Replay sensor history, starting object tracking at the first retained image."""
    from m14_sampling import project_box
    from nx_metric_shadow import NativeMetricShadow

    metric = NativeMetricShadow(executable)
    view = 'native' if mode == 'previous_width' else mode
    slopes = dict(mild=4/3, native=1., double=.5)
    frames = sorted(records)
    unavailable = []
    last = None
    try:
        packets = json.loads((folder/'shadow-transport.json').read_bytes())
        with (folder/'localization-sensors.jsonl').open() as stream:
            for meta, packet in zip(map(json.loads, stream), packets, strict=True):
                frame = meta['frame']
                require(frame == packet['frame'] and meta['source_ns'] == packet['source_ns'], 'time mismatch')
                if frame < frames[0]:
                    metric.push(meta, overlapping=True)
                    continue
                require(frame == frames.pop(0), 'image sequence mismatch')
                row = records[frame]
                require(row['sha'] == packet['rgb_sha256'], 'wrong detector input')
                depth = (folder/'loss-pairs'/f'{frame}-depth.bgra').read_bytes()
                require(len(depth) == 960*576*4 and hashlib.sha256(depth).hexdigest() == packet['depth_sha256'],
                        'depth mismatch')
                boxes = []
                for label, score, box in row[view]:
                    original = box if view == 'plain' else [x*.375 for x in project_box(box, slopes[view])]
                    boxes.append([label, score, original])
                scene = metric.ingest(meta, dict(packet, detections=boxes), depth, overlapping=True)
                require(scene['accepted'] and scene['frame'] == frame, 'unavailable scene')
                vehicles = [t for t in scene['tracks'] if t['frame'] == frame and t['class_id'] in (2, 7)
                            and t['status'] == 1 and t['observations'] >= 4]
                if len(frames) < len(records)-3 and not vehicles:
                    unavailable.append(frame)
                if not frames:
                    last = [dict(label=t['class_id'], range_m=round(t['range_m'], 4)) for t in vehicles]
                    break
                if mode == 'previous_width':
                    view = next_view([b for c, s, b in row[view] if c == 2 and s >= .60], view)
    finally:
        metric.close()
    require(last is not None, 'incomplete replay')
    return dict(available=len(records)-3-len(unavailable), unavailable=unavailable, last=last)


def tracks(root, decoded, executable, report):
    runs = {name: trial for group in report.values() for name, trial in group['trials'].items()}
    data = {}
    raw = decoded.read_bytes()
    for row in map(json.loads, raw.splitlines()):
        name = row['run']
        require(name in runs, 'unexpected run')
        records = data.setdefault(name, {})
        require(row['frame'] not in records, 'duplicate output')
        records[row['frame']] = row
    require(data, 'missing decoded results')
    result = {}
    for name, records in sorted(data.items()):
        info = runs[name]
        expected = [info['first'] + i*info['period'] for i in range(24)]
        require(sorted(records) == expected, 'incomplete decoded window')
        result[name] = {m: track_window(root/name/'trial', records, executable, m) for m in MODES}
    return dict(sha256=hashlib.sha256(raw).hexdigest(), windows=result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('results', type=Path)
    parser.add_argument('--fit', nargs='+', required=True)
    parser.add_argument('--held', nargs='+', required=True)
    parser.add_argument('--decoded', type=Path)
    parser.add_argument('--metric', type=Path)
    args = parser.parse_args()
    require(bool(args.decoded) == bool(args.metric), 'supply both decoded outputs and metric executable')
    result = audit(args.root, args.results, args.fit, args.held)
    if args.decoded:
        result['tracks'] = tracks(args.root, args.decoded, args.metric, result)
    print(json.dumps(result, indent=2, allow_nan=False))
