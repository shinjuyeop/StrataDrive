"""Describe 100 ms vehicle response on an audited straight CARLA run.

Uses the post-run oracle only. No thresholds here authorize a speed, steering
angle or braking policy. Angles and torques are the admitted actuator inputs.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from evidence_io import json_rows, read_json
from m14_long_range import braking_budget


def stats(values):
    if not len(values) or not np.isfinite(values).all():
        raise ValueError('empty or nonfinite response')
    return dict(n=len(values), min=float(values.min()), max=float(values.max()),
                abs_p95=float(np.percentile(abs(values), 95)))


def rates(ns, speed, heading, mask):
    """Sliding windows. Neither endpoint nor the interior may cross a phase."""
    if len(ns) < 11 or (abs(np.diff(ns)-10_000_000) > 2).any():
        raise ValueError('10 ms physical coverage')
    valid = np.lib.stride_tricks.sliding_window_view(mask, 11).all(axis=1)
    dt = (ns[10:]-ns[:-10])*1e-9
    yaw = np.unwrap(np.radians(heading))
    return dict(acceleration_mps2=stats(((speed[10:]-speed[:-10])/dt)[valid]),
                yaw_rate_rad_s=stats(((yaw[10:]-yaw[:-10])/dt)[valid]))


def hold_endpoint(cross_m, heading_deg, steer_rad, distance_m):
    """Endpoint under constant steer, projected on a straight centreline."""
    half_yaw = .5*distance_m*np.tan(steer_rad)/2.860470886230469
    return cross_m + distance_m*np.sinc(half_yaw/np.pi)*np.sin(np.radians(heading_deg)+half_yaw)


def hold_screen(rows, event):
    """Geometric sensitivity of the recorded angle. No simulated fault or pass verdict."""
    live = [r for r in rows[:-1] if r['normal'] and r['speed'] > 1 and r['ns'] < event]
    if not live:
        raise ValueError('no moving steering samples')
    def field(key):
        return np.array([r[key] for r in live], dtype=float)

    v = field('speed')
    preview = hold_endpoint(field('cross'), field('heading_deg'), field('steer'), .25*v+v*v/3)
    result = dict(terminal_cross_m=stats(preview), beyond_30cm=int(np.sum(np.abs(preview) > .30)),
                  worst_frame=live[int(np.argmax(np.abs(preview)))]['frame'])
    first = next((i for i, r in enumerate(rows[:-1]) if r['protection']), None)
    if first is not None:
        start = rows[first]
        if (not first or not rows[first-1]['ns'] <= event <= start['ns'] or
                any(not r['protection'] or r['steer'] != start['steer'] for r in rows[first:-1])):
            raise ValueError('unexpected protection onset or moving steering angle')
        distance = rows[-1]['progress']-start['progress']
        prediction = hold_endpoint(start['cross'], start['heading_deg'], start['steer'], distance)
        result['measured_hold'] = dict(start_frame=start['frame'], steer_rad=start['steer'],
                                       entry_cross_m=start['cross'], entry_heading_deg=start['heading_deg'],
                                       route_m=distance, estimated_end_m=float(prediction),
                                       observed_end_m=rows[-1]['cross'])
    return result


def evaluate(directory, *, hold=False):
    audit = read_json(directory/'results.json')
    path = directory/'evaluation-only.jsonl'
    rows = list(json_rows(path))
    if (not audit['passed'] or audit['case'] not in
            ('s01-40', 's01-40-dropout', 's01-40-command-loss', 'flat-60', 'flat-60-dropout', 'flat-60-command-loss', 'flat-60-car', 'flat-60-braking') or
            len(rows) != 8001 or any(a['frame']+1 != b['frame'] for a, b in zip(rows, rows[1:]))):
        raise ValueError('expected a complete accepted straight-road trial')
    budget = audit['braking_budget']
    event, end = budget['event_ns'], budget['confirmed_stop_begin_ns']
    if not budget['passed'] or braking_budget(rows, event) != budget:
        raise ValueError('braking evidence mismatch')

    def column(name, samples=rows):
        data = np.array([row[name] for row in samples], dtype=float)
        if not np.isfinite(data).all():
            raise ValueError(name)
        return data

    ns = np.array([row['ns'] for row in rows], dtype=np.int64)
    speed, position, heading = column('speed'), column('progress'), column('heading_deg')
    moving = (speed > 1) & (ns < event)
    braking = (ns >= event) & (ns < end)
    # The last observation closes the final interval and has no outgoing command.
    result = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), speed_kmh=stats(speed*3.6),
                distance_m=float(position[-1]-position[0]), brake_seconds=(end-event)/1e9,
                steering_rad=stats(column('steer', rows[:-1])[moving[:-1]]), cross_m=stats(column('cross')),
                heading_deg=stats(heading), brake_pressure_pa=stats(column('pressure_pa', rows[:-1])[braking[:-1]]),
                drive_nm=stats(column('drive_torque_nm', rows[:-1])[moving[:-1]]),
                approach=rates(ns, speed, heading, moving), brake=rates(ns, speed, heading, braking))
    if hold:
        if not audit['case'].startswith('flat-60'):
            raise ValueError('flat road required for the hold estimate')
        result['hold_screen'] = hold_screen(rows, event)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('audit_directory', type=Path)
    parser.add_argument('--hold', action='store_true', help='include a geometric steering hold estimate')
    args = parser.parse_args()
    print(json.dumps(evaluate(args.audit_directory, hold=args.hold), indent=2, allow_nan=False))
