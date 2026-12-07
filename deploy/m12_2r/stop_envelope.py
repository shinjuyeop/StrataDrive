"""Prospective low-speed development limits. Preserve the original NormalStop verdict."""
import argparse
import json
import math
from pathlib import Path

from audit_stability import load
from clock_profile import Profile

# A design budget for the declared dry, level CARLA fixture, checked on each run.
FORMATION_S = .25
MIN_DECEL_MPS2 = .5
POSITION_MARGIN_M = .02


def measure(run, target):
    central = load(run/'nx/central-1.json')
    start = central['normal_stop_started']
    cap = target + .05
    limits = dict(physical_s=FORMATION_S+cap/MIN_DECEL_MPS2,
                  path_m=cap*FORMATION_S+cap**2/(2*MIN_DECEL_MPS2)+POSITION_MARGIN_M)
    result = dict(profile='rb-stop-v1', target_mps=target, limits=limits, passed=False)
    if not start:
        return dict(result, reason='no normal stop request')
    clock = Profile(run)
    previous = None
    before = stopped = sample_speed = moving_speed = None
    distance = 0.
    with (run/'trial/trace.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)['receipt']
            state = row['physics']
            pos = state['body_world_position_m'][:2]
            speed = abs(state['body_forward_velocity_m_s'])
            # Both post-physics positions and the clock uncertainty count. Start
            # at the last sample known to precede the request on the NX clock.
            if int(row['nx_apply_latest_ns']) and int(row['nx_apply_latest_ns']) + 100_000_000 < start:
                continue
            earliest, latest = clock.bounds(int(row['physics_acquisition_end_ns']))
            if latest < start:
                before = latest
                previous = pos
                distance = 0.
                continue
            if before is None:
                return dict(result, reason='missing pre-request sample')
            if row['original_actual']['admitted_actual']['protection']:
                return dict(result, reason='protection before normal stop')
            distance += math.dist(pos, previous)
            previous = pos
            if sample_speed is None and earliest >= start:
                sample_speed = speed
            moving_speed = max(moving_speed or 0., speed)
            if speed <= .001 and len(state['wheels']) == 4 and all(
                    w['solver_omega_rad_s']==0 for w in state['wheels']):
                stopped = latest
                break
    if stopped is None:
        return dict(result, reason='no physical stop')
    checks = dict(on_target=sample_speed is not None and abs(sample_speed-target)<=.05,
                  within_speed_cap=moving_speed<=cap, time=(stopped-start)/1e9<=limits['physical_s'],
                  distance=distance<=limits['path_m'])
    return dict(result, passed=all(checks.values()), checks=checks, pre_request_ms=(start-before)/1e6,
                first_speed_mps=sample_speed, peak_speed_mps=moving_speed,
                physical_s=(stopped-start)/1e9, path_m=distance)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--target-mps', type=float, choices=(.5,1.,2.), required=True)
    args=parser.parse_args()
    report=measure(args.run,args.target_mps)
    print(json.dumps(report,indent=2))
    raise SystemExit(0 if report['passed'] else 1)
