"""Prospective low-speed development limits. Preserve the original NormalStop verdict."""
import argparse
import csv
import json
import math
from pathlib import Path

from audit_stability import load
from clock_profile import Profile
from runtime_verdict import stop_transport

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


def phased_trial(run, target, route_file):
    """Only for new trials whose registered NX observer exports all four transitions."""
    physical = measure(run, target)
    joint = load(run/'stability.json')
    route = load(route_file)
    stages_path = run/'nx/central-1.stop-phases.csv'
    with stages_path.open() as stream:
        stages = list(csv.DictReader(stream))
    central = load(run/'nx/central-1.json')
    start = central['normal_stop_started']
    checks = dict(physical=physical['passed'],
                  legacy_except_total=not (set(joint['errors'])-{'NormalStop completion exceeded 2500ms'}),
                  route=all(route['checks'].get(k) is True for k in
                            ('route_identity','wire_pose','all_frames','nx_controller_sources','path','curve_exposure','speed')),
                  phases=[(int(r['before']),int(r['after'])) for r in stages] == [(1,2),(2,3),(3,4),(4,5)])
    lease = stop_transport(run, start)
    if checks['phases']:
        braking, pending, power, complete = (int(r['nx_ns']) for r in stages)
        checks.update(phase_order=start<=braking<pending<=power<complete<=central['normal_stop_complete'],
                      dwell_config=all(int(r['dwell_ns'])==60_000_000 for r in stages),
                      braking=pending-braking<5_000_000_000,
                      power_down=complete-power<2_000_000_000,
                      matching_ack=set(lease)=={'0','1'} and all(r['ack_ms'] is not None and
                                      (pending-start)/1e6<=r['ack_ms']<=(power-start)/1e6 for r in lease.values()),
                      hv_off=stages[-1]['bms_off']==stages[-1]['contactors_open']=='1' and
                             0<=float(stages[-1]['bus_v'])<=30 and 0<int(stages[-1]['bms_source_ns'])<=complete)
    return dict(profile='rb-stop-v1', run=run.name, passed=all(checks.values()), checks=checks,
                legacy_joint=joint['passed'], legacy_errors=joint['errors'], physical=physical, phases=stages,
                original_stop_lease=lease)


def observe_dwell(run):
    """Bound the last continuous sequence of stationary physical samples before StopLease."""
    start = load(run/'nx/central-1.json')['normal_stop_started']
    lease = stop_transport(run, start)
    if set(lease) != {'0', '1'}:
        return dict(observed=False, reason='no two-zone StopLease')
    first_lease = start + round(min(side['request_ms'] for side in lease.values()) * 1e6)
    clock = Profile(run)
    first_upper = last_lower = None
    samples = 0
    with (run/'trial/trace.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)['receipt']
            if int(row['nx_apply_latest_ns']) < start:
                continue
            lower, upper = clock.bounds(int(row['physics_acquisition_end_ns']))
            if upper > first_lease:
                break
            body = row['physics']
            stationary = (abs(body['body_forward_velocity_m_s']) <= .001 and len(body['wheels']) == 4 and
                          all(w['solver_omega_rad_s'] == 0 for w in body['wheels']))
            if not stationary or row['original_actual']['admitted_actual']['protection']:
                first_upper = last_lower = None
                samples = 0
                continue
            if first_upper is None:
                first_upper = upper
            last_lower = lower
            samples += 1
    span = max(0, last_lower-first_upper) if samples else 0
    return dict(observed=bool(samples), samples=samples, lower_bound_ms=span/1e6,
                at_least_60ms=span >= 60_000_000)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--target-mps', type=float, choices=(.5,1.,2.), required=True)
    parser.add_argument('--phased-route', type=Path, help='registered higher-speed route audit')
    parser.add_argument('--observe-dwell', action='store_true', help='also measure physical standstill before the first original StopLease')
    args=parser.parse_args()
    report = (phased_trial(args.run,args.target_mps,args.phased_route) if args.phased_route
              else measure(args.run,args.target_mps))
    if args.observe_dwell:
        report['physical_dwell_before_lease'] = observe_dwell(args.run)
    print(json.dumps(report,indent=2))
    raise SystemExit(0 if report['passed'] else 1)
