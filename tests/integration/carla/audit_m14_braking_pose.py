"""Replay identical rear wheel, IMU and GNSS measurements against the CARLA rear axle.

A successful replay compares estimators on a fixed motion. It never certifies
the counterfactual trajectory that another controller might have driven.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

from audit_m11_localization import p95, world_xy
from evidence_io import json_rows, read_json
from m11_localization import native_input
from m7_1p_bridge import DOMAIN
from m8_route_contract import REAR


def summary(rows, truth):
    valid = [(e, t) for e, t in zip(rows, truth, strict=True) if e['status'] == 1]
    if not valid:
        raise ValueError('no valid estimates in brake interval')
    position = [math.dist(e['state'][:2], t[:2]) for e, t in valid]
    velocity = [abs(e['state'][3]-t[2]) for e, t in valid]
    return dict(valid=len(valid), degraded=sum(e['status'] == 2 for e in rows),
                unavailable=sum(e['status'] == 3 for e in rows),
                outliers=sum(e['reason'] == 6 for e in rows), position_p95_m=p95(position),
                position_max_m=max(position), speed_p95_mps=p95(velocity), speed_max_mps=max(velocity))


def evaluate(path, binary):
    cfg = read_json(path/'localization-config.json')
    profile = read_json(path/'metric-config.json')['classical']
    flat60 = profile['name'] in ('flat-60', 'flat-60-dropout', 'flat-60-command-loss', 'flat-60-car', 'flat-60-braking')
    if profile['speed_cap_mps'] != (60 if flat60 else 40)/3.6 or profile['ticks'] != 8000 or cfg['mode'] != 'control':
        raise ValueError('expected a long M14 mission')
    fixes = list(json_rows(path/'localization-sensors.jsonl'))
    payload = ''.join(native_input(s, 42, DOMAIN, replay=True, both_axles=flat60)+'\n' for s in fixes)
    estimates = {}
    modes = (('--m14-flat60-localization-replay', '--m14-flat60-dry-localization-replay') if flat60 else
             ('--localization-replay', '--m14-dry-localization-replay'))
    for name, mode in zip(('baseline', 'dry'), modes, strict=True):
        process = subprocess.run([binary, mode, str(cfg['initial_yaw_rad']),
                                  str(cfg['profile']['gnss']['rear_lever_x_m'])],
                                 input=payload, text=True, capture_output=True, check=True)
        estimates[name] = list(map(json.loads, process.stdout.splitlines()))
    begin = end = None
    ground, live = [], []
    for i, (s, row) in enumerate(zip(fixes, json_rows(path/'trace.jsonl'), strict=True)):
        n = row['native']
        if (s['frame'] != row['frame'] or n['localization']['frame'] != row['frame'] or
                s['source_ns'] != n['localization']['source_ns'] or 'pose_input' in row):
            raise ValueError('wrong source or evaluation-only pose entered control')
        live.append(n['localization'])
        speed = row['physics']['body_forward_velocity_m_s']
        ground.append((*world_xy(row['vehicle_state'], REAR), speed))
        if begin is None and (n['speed_terminal']['trigger_ns'] or n['admission']['protection']):
            begin = i
        if begin is not None and end is None and abs(speed) < .1:
            end = i
    if len(live) != profile['ticks']+1 or begin is None or end is None or begin >= end:
        raise ValueError('incomplete brake interval')
    matches = [name for name, estimates_ in estimates.items() if estimates_ == live]
    if len(matches) != 1:
        raise ValueError('expected one exact match for the full recorded filter output')
    result = dict(case=profile['name'], matched=matches[0], matched_rows=len(live),
                  input_sha256=hashlib.sha256(payload.encode()).hexdigest(),
                  begin=begin, end_exclusive=end)
    for name, values in estimates.items():
        result[name] = summary(values[begin:end], ground[begin:end])
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('--native', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.trial, args.native), indent=2, allow_nan=False))
