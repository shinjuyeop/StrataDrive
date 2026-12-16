"""Offline search for raised surfaces on a flat CARLA road. Never certifies free space."""
import math

import numpy as np

from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH
from m14_ground_replay import CAMERA_HEIGHT, CAMERA_Y
from m14_long_range import C, S, projection, returns


def raised(image):
    """Return geometric hazards only. Unobserved samples cannot rule out hazards."""
    if image.shape != (HEIGHT, WIDTH, 4) or image.dtype != np.uint8:
        raise ValueError('expected native 2K BGRA depth')
    fit = projection(image, horizon=120)
    if fit is None:
        return None
    # At 60 m the extreme rays of a 10.5 m wide strip span < 120 pixels
    # each side of centre. Retain full pixel resolution, including narrow targets.
    rows = np.arange(600, 720)[:, None]
    cols = np.arange(WIDTH//2-128, WIDTH//2+128)
    x, z = returns(image, rows, cols)
    elevation = z-fit['offset_m']-fit['slope']*x
    y = CAMERA_Y+(C*x+S*(z-CAMERA_HEIGHT))*(WIDTH/2-cols-.5)/FOCAL
    valid = ((x >= 60.) & (x <= 120.) & (np.abs(y) <= 5.25) &
             (elevation >= .20) & (elevation <= 2.75))
    # Split adjacent rays at empty columns and at depth jumps. A lone
    # high return or a horizontal strip cannot supply a height measurement.
    counts = valid.sum(axis=0)
    occupied = np.flatnonzero(counts >= 3)
    if not occupied.size:
        return []
    nearest = np.min(np.where(valid, x, np.inf), axis=0)[occupied]
    breaks = np.flatnonzero((np.diff(occupied) > 1) | (np.abs(np.diff(nearest)) > 1.5))+1
    hits = []
    for group in np.split(occupied, breaks):
        if len(group) < 2:
            continue
        v, index = np.nonzero(valid[:, group])
        u = group[index]
        distances = x[v, u]
        front = np.percentile(distances, 10)
        keep = np.abs(distances-front) <= .5
        v, u = v[keep], u[keep]
        if v.size < 20 or np.ptp(u) < 1 or np.ptp(elevation[v, u]) < .50:
            continue
        forward, lateral = float(np.median(x[v, u])), float(np.median(y[v, u]))
        hits.append(dict(range_m=math.hypot(forward, lateral), forward_m=forward,
                         lateral_m=lateral, support=int(v.size),
                         box=[int(cols[u.min()]), int(rows[v.min(), 0]),
                              int(cols[u.max()]+1), int(rows[v.max(), 0]+1)]))
    return sorted(hits, key=lambda h: h['range_m'])


def audit(root, *, solo=False):
    """Compare ranges with projected targets after extraction. Count all other returns."""
    import hashlib
    import time
    from audit_m11_metric_world import array, iou, read_pixels
    from evidence_io import json_rows
    from m14_far_replay import probe_scenes
    from m14_range_replay import summarize

    directory = root/'trial' if solo else root

    def inputs():
        if not solo:
            yield from probe_scenes(root)
            return
        samples = {r['frame']: r for r in json_rows(root/'audit/evaluation-only.jsonl')}
        previous = None
        for pair in json_rows(directory/'metric-pairs.jsonl'):
            frame = pair['frame']
            if ((previous is not None and frame != previous+10) or
                    pair['depth']['frame'] != frame or pair['depth']['source_ns'] != pair['source_ns']):
                raise ValueError('missing or mismatched depth')
            previous = frame
            row = samples[frame]
            if row['speed'] >= 1. and not row['protection']:
                yield 'no-target', None, pair, False

    sources = hashlib.sha256()
    durations, groups = [], {}
    for name, truth, pair, visible in inputs():
        if not solo and not 102 <= truth['range_m'] <= 120:
            continue
        sources.update(bytes.fromhex(pair['depth']['sha256']))
        depth = array(read_pixels(directory, pair['depth']))
        start = time.monotonic_ns()
        hits = raised(depth)
        durations.append((time.monotonic_ns()-start)*1e-6)
        items = hits or []
        best = max(items, key=lambda h: iou(h['box'], truth['box']), default=None) if visible else None
        match = bool(best is not None and iou(best['box'], truth['box']) >= .30)
        error = float(abs(best['range_m']-truth['range_m'])) if match else None
        others = [h for h in items if not match or h is not best]
        groups.setdefault(name, []).append(dict(
            visible=visible, rgb=match, error_m=error, range_m=truth['range_m'] if truth else None,
            unsupported=hits is None, other=len(others),
            on_axis=any(abs(h['lateral_m']) <= 1.65 for h in others)))
    if not durations:
        raise ValueError('no test exposures')
    results = {}
    for key, rows in groups.items():
        counts = dict(samples=len(rows), visible=sum(r['visible'] for r in rows),
                      unsupported=sum(r['unsupported'] for r in rows),
                      other_surfaces=sum(r['other'] for r in rows),
                      other_central_frames=sum(r['on_axis'] for r in rows))
        if not solo:
            estimates = summarize(rows)
            estimates['overlaps'] = estimates.pop('rgb_matches')
            # Static and moving probes share the same spatial checks.
            # Only a source with verified sweep motion may report a streak.
            if 'index' not in next(json_rows(root/(key+'.jsonl'))):
                estimates.pop('first_four_at_m')
                estimates.pop('max_consecutive_misses_or_over_half_m')
            counts.update(estimates)
        results[key] = counts
    return dict(samples=len(durations), depth_sequence_sha256=sources.hexdigest(), targets=results,
                host_ms_p50_p95_max=np.percentile(durations, [50, 95, 100]).tolist(), driving=False)


def lane_summary(rows):
    """Summarise the raw barrier, including any gaps in the support before it."""
    if not rows:
        raise ValueError('empty lane sweep')
    occupied = [i for i, (_, cell) in enumerate(rows) if cell is not None]
    start = occupied[0] if occupied else None
    return dict(samples=len(rows), supported=sum(ground is not None for ground, _ in rows),
                occupied=len(occupied), first_index=start,
                first_cell_m=rows[start][1] if occupied else None,
                first_depth_supported_m=rows[start][0] if occupied else None,
                missing_after_first=len(rows)-start-len(occupied) if occupied else None,
                insufficient_ground=sum(ground is None or ground < (cell if cell is not None else 120)
                                        for ground, cell in rows))


def lane_sweep(root):
    """Replay the native 120 m sampling lattice. No classifications or vehicle motion."""
    import hashlib
    from audit_m11_metric_world import array, read_pixels
    from m14_far_replay import probe_scenes
    from m14_long_range import first_raised_cell

    sources = hashlib.sha256()
    groups = {}
    for name, _, pair, _ in probe_scenes(root):
        if pair['lateral'] is None:
            raise ValueError('moving camera required')
        sources.update(bytes.fromhex(pair['depth']['sha256']))
        depth = array(read_pixels(root, pair['depth']))
        fit = projection(depth, horizon=120)
        cell = first_raised_cell(depth, fit, horizon=120) if fit else None
        group = groups.setdefault(name, [])
        group.append((fit['contiguous']+2 if fit else None, cell+2 if cell is not None else None))
    return dict(targets={name: lane_summary(rows) for name, rows in groups.items()},
                depth_sequence_sha256=sources.hexdigest(), driving=False)


if __name__ == '__main__':
    import argparse
    import json
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--lane', action='store_true', help='check the full 120 m lane grid on a camera sweep')
    mode.add_argument('--solo', action='store_true', help='use original solo drive exposures')
    parser.add_argument('root', type=Path)
    args = parser.parse_args()
    print(json.dumps(lane_sweep(args.root) if args.lane else audit(args.root, solo=args.solo), indent=2, allow_nan=False))
