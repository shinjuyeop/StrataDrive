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


def evaluate(directory):
    audit = read_json(directory/'results.json')
    path = directory/'evaluation-only.jsonl'
    rows = list(json_rows(path))
    if (not audit['passed'] or audit['case'] not in
            ('s01-40', 's01-40-dropout', 'flat-60', 'flat-60-dropout', 'flat-60-car', 'flat-60-braking') or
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
    return dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), speed_kmh=stats(speed*3.6),
                distance_m=float(position[-1]-position[0]), brake_seconds=(end-event)/1e9,
                steering_rad=stats(column('steer', rows[:-1])[moving[:-1]]), cross_m=stats(column('cross')),
                heading_deg=stats(heading), brake_pressure_pa=stats(column('pressure_pa', rows[:-1])[braking[:-1]]),
                drive_nm=stats(column('drive_torque_nm', rows[:-1])[moving[:-1]]),
                approach=rates(ns, speed, heading, moving), brake=rates(ns, speed, heading, braking))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('audit_directory', type=Path)
    print(json.dumps(evaluate(parser.parse_args().audit_directory), indent=2, allow_nan=False))
