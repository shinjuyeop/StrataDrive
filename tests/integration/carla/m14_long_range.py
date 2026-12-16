"""Independent audit of the extended, dry and flat S01 ground corridor."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH, array, read_pixels
from evidence_io import json_rows
from m14_ground_replay import CAMERA_HEIGHT, CAMERA_X, CAMERA_Y, PITCH, samples

C, S = math.cos(PITCH), math.sin(PITCH)
LATERAL = np.array([-1.15, -.575, 0., .575, 1.15, -1.39, 1.39, -1.60, 1.60])


def returns(image, rows, cols):
    b, g, r = image[rows, cols, :3].astype(float).transpose(2, 0, 1)
    depth = (r+256*g+65536*b)*1000/16777215
    up = depth*(HEIGHT/2-rows-.5)/FOCAL
    return C*depth-S*up, CAMERA_HEIGHT+S*depth+C*up


def projection(image, *, horizon=80):
    if not isinstance(horizon, int) or not 80 <= horizon <= 120:
        raise ValueError('unsupported diagnostic range')
    # Original uncorrected grid. Exclude the nearest cell and skip
    # the 7.5 m centre row when pairing the two sets of four rows.
    stations, rows, cols = samples(12)
    distance, height = returns(image, rows, cols)
    keep = [1, 2, 3, 4, 6, 7, 8, 9]
    x, z = distance[keep], height[keep]
    if not (np.all(np.abs(x-stations[keep]) < .5) and np.all(np.abs(z) < .15)):
        return None
    slope = float(np.median((z[4:]-z[:4])/(x[4:]-x[:4])))
    offset = float(np.median(z-slope*x))
    if abs(slope) > .01 or abs(offset) > .02:
        return None
    errors = z-slope*x-offset
    rows_out = np.flatnonzero((np.abs(errors) > .01).any(axis=1))
    if rows_out.size:
        # A single low, full-width ridge must have independently observed
        # ground on both sides. Reproject all fourteen witnesses.
        i = rows_out[0]
        if rows_out.size != 1 or not np.all((errors[i] > .01) & (errors[i] <= .03)):
            return None
        near = stations[keep[i]]+np.array([[-.30], [.30]])
        axial = C*near-S*CAMERA_HEIGHT
        v = np.floor(HEIGHT/2+FOCAL*(S*near+C*CAMERA_HEIGHT)/axial).astype(int)
        u = np.floor(WIDTH/2-FOCAL*(LATERAL[:7]-CAMERA_Y)/axial).astype(int)
        px, pz = returns(image, v, u)
        if not (np.all(px[0] < x[i]) and np.all(x[i] < px[1]) and
                np.all(np.abs(px-near) < .5) and np.all(np.abs(pz-slope*px-offset) <= .01)):
            return None
    stations = np.arange(2.5, horizon)[:, None]
    dz = offset+slope*stations-CAMERA_HEIGHT
    axis = C*stations+S*dz
    rows = np.floor(HEIGHT/2-FOCAL*(C*dz-S*stations)/axis).astype(int)
    cols = np.floor(WIDTH/2-FOCAL*(LATERAL-CAMERA_Y)/axis).astype(int)
    x, z = returns(image, rows, cols)
    support = ((np.abs(z-offset-slope*x) <= .15) &
               (np.abs(x-stations) <= .35+.025*(stations+CAMERA_X)))
    continuous = (support[:, :5].sum(axis=1) >= 4) & support[:, 5:].all(axis=1)
    return dict(offset_m=offset, slope=slope, supported=int(support.sum()),
                contiguous=int(np.cumprod(continuous).sum()))


def first_raised_cell(image, fit, *, horizon=80):
    """Rebuild the nearest depth barrier independently of boxes and planner claims."""
    if horizon not in (80, 120):
        raise ValueError("unregistered foreground scan")
    step = 1 if horizon == 120 else 2
    bins = np.zeros(horizon-2, dtype=int)
    for far, rows, cols in (
            (False, np.arange(256, HEIGHT-8, 16), np.arange(8, WIDTH-8, 16)),
            (True, np.arange(256, HEIGHT, step), np.arange(WIDTH//2-96, WIDTH//2+97, step))):
        y = rows[:, None]
        x, z = returns(image, y, cols)
        axial = C*x + S*(z-CAMERA_HEIGHT)
        lateral = CAMERA_Y + axial*(WIDTH/2-cols-.5)/FOCAL
        elevation = z-fit['offset_m']-fit['slope']*x
        valid = ((x >= 2) & (x < horizon) & ((x >= 25) == far) & (np.abs(lateral) <= 1.65) &
                 (elevation >= .20) & (elevation <= 2.75))
        bins += np.bincount(np.floor(x[valid]-2).astype(int), minlength=len(bins))
    occupied = np.flatnonzero(bins >= 3)
    return int(occupied[0]) if occupied.size else None


def verify_side(image, scene, track, previous):
    """A side label must still be unavailable and on its original lifetime."""
    frame, source = scene['stamp'][2:]
    _, old_frame, old_source, expiry = track['identity']
    age = (source-old_source)/1e9
    box = track['box']
    half_width = {2: 1.2, 7: 1.4}.get(track['class'])
    if (track['status'] != 2 or track['relative'] or not half_width or
            not old_frame < frame or not 0 < age <= .15 or not source < expiry or
            track['geometry'][9:] != [half_width, 8] or scene['corridor'][0] not in (0, 1)):
        raise ValueError('invalid outside vehicle status')
    old = next((t for t in previous['tracks'] if t['identity'] == track['identity']), None)
    if (previous['stamp'][2:] != [old_frame, old_source] or not old or old['reason'] not in (0, 1, 3) or
            any(old[k] != track[k] for k in ('box', 'class', 'geometry', 'counts'))):
        raise ValueError('missing original side observation')
    x1, y1, x2, y2 = box
    sign = 1 if x1 > WIDTH/2 else -1 if x2 < WIDTH/2 else 0
    h, v = math.ceil(FOCAL*8*age/6.25), math.ceil(FOCAL*4*age/6.25)
    if (track['counts'] and sign and
            (math.ceil(x2)+h > WIDTH if sign > 0 else math.floor(x1)-h < 0)):
        l, r = max(0, math.floor(x1)-h), min(WIDTH, math.ceil(x2)+h)
        t, b = math.floor(y1)-v, math.ceil(y2)+v
        if (not 0 <= t < b <= HEIGHT or l <= WIDTH/2 <= r or (r-l)*(b-t) > 262144):
            raise ValueError('uncovered inward edge')
        axial = (image[t:b, l:r, :3] @ [65536., 256., 1.])*1000/16777215
        cols, rows = np.arange(l, r), np.arange(t, b)[:, None]
        forward = axial*(C-S*(HEIGHT/2-rows-.5)/FOCAL)
        side = -sign*(CAMERA_Y+axial*(WIDTH/2-cols-.5)/FOCAL)
        core = np.s_[math.floor(y1)-t:math.ceil(y2)-t, math.floor(x1)-l:math.ceil(x2)-l]
        if (not np.all((axial > 0) & (axial < 999.9)) or np.min(side) <= 1.65+age*8 or
                np.min(forward[core]) < 6.25 or np.min(side[core]) <= 1.65+8*(.20+.25)):
            raise ValueError('unverified side exit')
        return axial.size
    budget = 32768
    for lower in (50., 25., 12.5):
        h = math.ceil(FOCAL*8*age/lower)
        v = math.ceil(FOCAL*4*age/lower)
        l, r = math.floor(x1)-h, math.ceil(x2)+h
        t, b = math.floor(y1)-v, math.ceil(y2)+v
        budget -= (r-l)*(b-t)
        if not (budget >= 0 and 0 <= l < r <= WIDTH and 0 <= t < b <= HEIGHT):
            break
        cols, rows = np.arange(l, r), np.arange(t, b)[:, None]
        axial = (image[t:b, l:r, :3] @ [65536., 256., 1.])*1000/16777215
        forward = axial*(C-S*(HEIGHT/2-rows-.5)/FOCAL)
        lateral = CAMERA_Y+axial*(WIDTH/2-cols-.5)/FOCAL
        original = ((cols >= l+h) & (cols < r-h) & (rows >= t+v) & (rows < b-v))
        if (np.any(axial <= 0) or np.any(axial >= 999.9) or
                np.any(-sign*lateral <= 1.65+age*8+half_width*original)):
            break
        if np.min(forward) >= lower:
            return 32768-budget
    raise ValueError(f'insufficient depth for side label at frame {frame}')


def ground_audit(trial, pairs, history, *, horizon=80):
    if horizon not in (80, 120):
        raise ValueError('unknown ground profile')
    seen, scenes = {}, {}
    for p in history:
        scene = p['scene']
        if not scene:
            raise ValueError('missing extended scene')
        frame, grid = scene['stamp'][2], scene['corridor']
        scenes.setdefault(frame, scene)
        if grid != seen.setdefault(frame, grid):
            raise ValueError('changed corridor within the same exposure')
    checked, slopes, offsets, ranges = 0, [], [], []
    obstructed = side_tracks = side_rays = 0
    previous = None
    for frame, grid in seen.items():
        _, near, clear, far, width, cells, total, obstacle = grid
        pair = pairs[frame]
        if (near != CAMERA_X+2 or far != CAMERA_X+horizon or width != 1.65 or total != (horizon-2)*9 or
                not near <= clear <= far or pair['depth']['frame'] != frame):
            raise ValueError('extended corridor geometry')
        image = array(read_pixels(trial, pair['depth']))
        scene = scenes[frame]
        side = [t for t in scene['tracks'] if t['reason'] == 10]
        if len(side) > 2 or (side and not previous):
            raise ValueError('unbounded side depth recheck')
        for track in side:
            side_rays += verify_side(image, scene, track, previous)
            side_tracks += 1
        previous = scene
        measured = projection(image, horizon=horizon)
        if not measured:
            raise ValueError('insufficient road anchors')
        raised = first_raised_cell(image, measured, horizon=horizon)
        if obstacle != (None if raised is None else near+raised):
            raise ValueError(f'foreground mismatch at frame {frame}')
        obstructed += int(raised is not None)
        bound = far if obstacle is None else obstacle
        if (measured['supported'] != cells or
                clear != min(bound, near+measured['contiguous'])):
            raise ValueError(f'extended road support at frame {frame}')
        checked += total
        slopes.append(abs(measured['slope']))
        offsets.append(abs(measured['offset_m']))
        ranges.append(clear)
    if not ranges:
        raise ValueError('no planned exposure')
    return dict(scenes=len(seen), obstructed_scenes=obstructed, ground_samples_verified=checked,
                side_tracks=side_tracks, side_rays=side_rays, minimum_clear_to_m=min(ranges),
                max_abs_slope=max(slopes), max_abs_offset_m=max(offsets))


def braking_budget(series, event_ns):
    """Cover all travel from the original request or protection selection."""
    from m14_loss import confirmed_standstill
    start = next((i for i, r in enumerate(series) if r['ns'] >= event_ns), None)
    if start is None or start == 0:
        return dict(passed=False)
    # Include the whole straddling tick to avoid discarding travel before the first receipt.
    i = start if series[start]['ns'] == event_ns else start-1
    rows = series[i:]
    stop = confirmed_standstill(rows)
    if not stop:
        return dict(passed=False)
    moving = [r for r in rows if r['ns'] <= stop['ns']]
    v = rows[0]['speed']
    if not (v > 0 and all(math.isfinite(r[k]) for r in moving for k in ('speed', 'progress'))):
        return dict(passed=False)
    distance = max(r['progress'] for r in moving)-rows[0]['progress']
    integral = math.fsum(abs(a['speed'])*(b['ns']-a['ns'])*1e-9 for a, b in zip(moving, moving[1:]))
    budget = v*.25 + v*v/3
    margin = budget-max(distance, integral)
    return dict(passed=0 < min(distance, integral) and margin >= 0,
                event_ns=event_ns, start_ns=rows[0]['ns'], start_mps=v,
                confirmed_stop_begin_ns=stop['ns'], route_m=distance, speed_integral_m=integral,
                budget_m=budget, margin_m=margin)


def screen(trial):
    path = trial/'metric-pairs.jsonl'
    distances = []
    for pair in json_rows(path):
        if pair['depth']['frame'] != pair['frame'] or pair['depth']['source_ns'] != pair['source_ns']:
            raise ValueError('depth identity')
        fit = projection(array(read_pixels(trial, pair['depth'])))
        distances.append(fit['contiguous']+2 if fit else None)
    return dict(diagnostic_only=True, samples=len(distances), full_ground=distances.count(80),
                invalid_fit=[i for i, v in enumerate(distances) if v is None],
                pairs_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', type=Path, nargs='+')
    args = parser.parse_args()
    print(json.dumps([screen(t) for t in args.trials], indent=2, allow_nan=False))
