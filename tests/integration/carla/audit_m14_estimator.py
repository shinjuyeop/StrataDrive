"""Compare flat-road localization binaries on one frozen CARLA motion, never as a new drive."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

from audit_m11_localization import p95, wrap
from evidence_io import json_rows, read_json
from m11_localization import native_input
from m7_1p_bridge import DOMAIN


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(rows, sensors, estimates, lane_y):
    approach = []
    for row, sensor, pose in zip(rows, sensors, estimates, strict=True):
        if (row['frame'] != pose['frame'] or sensor['frame'] != row['frame'] or
                row['ns'] != sensor['source_ns'] or row['ns'] != pose['source_ns'] or
                pose['epoch'] != 42 or pose['clock'] != DOMAIN):
            raise ValueError('different physical frame, time or application')
        if row['speed'] > 5 and not row['protection'] and not row['stop_trigger_ns']:
            approach.append((row, pose))
    if not approach:
        raise ValueError('missing driving observations')
    # Both estimators are scored at the same instants, including degraded fixes.
    # Project only the straight-line stop from the rear axle. The path is
    # expressed in project coordinates, opposite the Unreal Y axis.
    def projection(state):
        _, y, yaw, v, _ = state
        distance = .45*v + v*v/3
        return abs((lane_y-y)*math.cos(yaw) - distance*math.sin(yaw))

    def stats(values):
        return dict(p95=p95(values), maximum=max(values))

    return dict(n=len(approach), degraded=sum(p['status'] != 1 for _, p in approach),
                outliers=sum(p['reason'] == 6 for _, p in approach),
                position_m=stats([math.dist(t['ego_gt'][:2], p['state'][:2]) for t, p in approach]),
                speed_mps=stats([abs(t['speed']-p['state'][3]) for t, p in approach]),
                heading_rad=stats([abs(wrap(t['ego_gt'][2]-p['state'][2])) for t, p in approach]),
                stop_projection_m=stats([projection(p['state']) for _, p in approach]),
                fix_age_ms=stats([(p['source_ns']-p['gnss_ns'])/1e6 for _, p in approach]))


def evaluate(run, baseline, candidate, front=False):
    from m8_route_contract import load_route
    trial = run/'trial'
    evaluation = run/'audit/evaluation-only.jsonl'
    cfg = read_json(trial/'localization-config.json')
    profile = read_json(trial/'metric-config.json')['classical']
    road = load_route(trial/'frozen-route.json')
    if (profile['name'] != 'flat-60' or profile['ticks'] != 8000 or cfg['mode'] != 'control' or
            road['scenario'] != 'Flat-60' or len(road['points']) != 2001 or
            any(p['y'] != 1.8 for p in road['points'])):
        raise ValueError('expected 1 km flat-road functional trial')
    sensors = list(json_rows(trial/'localization-sensors.jsonl'))
    truth = list(json_rows(evaluation))
    if len(sensors) != 8001 or any(b['frame'] != a['frame']+1 for a, b in zip(sensors, sensors[1:])):
        raise ValueError('incomplete localization trace')
    result = dict(sensor_sha256=digest(trial/'localization-sensors.jsonl'), truth_sha256=digest(evaluation),
                  front_axle_candidate=front, seed=cfg['seed'], frames=len(sensors))
    for name, binary in [('before', baseline), ('after', candidate)]:
        inputs = ''.join(native_input(s, 42, DOMAIN, replay=True, both_axles=front and name == 'after')+'\n'
                         for s in sensors)
        process = subprocess.run([binary, '--m14-flat60-dry-localization-replay', str(cfg['initial_yaw_rad']),
                                  str(cfg['profile']['gnss']['rear_lever_x_m'])],
                                 input=inputs, text=True, capture_output=True, check=True)
        estimates = list(map(json.loads, process.stdout.splitlines()))
        result[name] = dict(binary_sha256=digest(binary), input_sha256=hashlib.sha256(inputs.encode()).hexdigest(),
                            approach=compare(truth, sensors, estimates, -road['points'][0]['y']))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--front', action='store_true', help='candidate accepts both axles')
    args = parser.parse_args()
    print(json.dumps(evaluate(args.run, args.baseline, args.candidate, args.front), indent=2, allow_nan=False))
