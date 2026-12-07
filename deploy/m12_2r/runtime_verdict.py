"""Reproduce the legacy joint decision and report independently observable RB1 outcomes."""
import argparse
import csv
import json
import math
from pathlib import Path

from audit_stability import check_run, load
from endurance_metrics import resources


def stop_physics(run, start):
    previous = first = stopped = brake = None
    distance = 0.0
    if start:
        with (run / 'trial/trace.jsonl').open() as stream:
            for line in stream:
                row = json.loads(line)['receipt']
                when = int(row['nx_apply_earliest_ns'])
                if when < start:
                    continue
                state = row['physics']
                actual = row['original_actual']['admitted_actual']
                if actual['protection']:
                    break
                if first is None:
                    first = when
                pos = state['body_world_position_m']
                if previous is not None:
                    distance += math.dist(previous, pos)
                previous = pos
                if brake is None and actual['pressure_pa'] > 0:
                    brake = when
                if abs(state['body_forward_velocity_m_s']) <= .001 and len(state['wheels']) == 4 and all(
                        w['solver_omega_rad_s'] == 0 for w in state['wheels']):
                    stopped = when
                    break
    return dict(first_positive_pressure_ms=(brake-start)/1e6 if brake else None,
                physical_stop_ms=(stopped-start)/1e6 if stopped else None,
                first_sample_delay_ms=(first-start)/1e6 if first else None,
                post_request_sample_distance_m=distance if stopped else None)


def verdict(run, ticks, plateau, target, route=None):
    joint = check_run(run, ticks, plateau, target)
    errors = set(joint['errors'])
    actual = load(run / 'integrated-audit.json')
    physics = actual['physics']
    frames = physics['frames']
    central = load(run / 'nx/central-1.json')
    trial = run / 'trial'
    fail = lambda failed: 'FAIL' if failed else 'PASS'
    watch = any(e.startswith(('4ms ', 'watch span ', 'watch slots ')) for e in errors)
    wal = Path(str((trial / 'native-ev.sqlite').resolve()) + '.writer.json')
    writer = load(wal)
    wal_complete = (physics['journal'] == 'PASS' and frames == ticks and
                    writer['entries_offered'] == writer['entries_committed'] == 2*ticks)
    route_checks = load(route)['checks'] if route else {}
    band = joint['body_band_ms'] >= plateau
    stop = stop_physics(run, central['normal_stop_started'])
    files = {str(p.relative_to(run)): p.stat().st_size for p in
             (trial / 'native-publication.csv', trial / 'native-wire.bin', run / 'nx/carla-wire.bin',
              trial / 'native-ev.sqlite', trial / 'trace.jsonl') if p.exists()}
    with (trial / 'native.stderr').open() as log:
        plant_messages = [line.strip() for line in log if line.strip()]
    timing = {'physical grid', 'nine guarded processes', 'full physical horizon', 'EV/WAL/original expiry'}
    normal_stop = {'NormalStop', 'physical stationary hold', 'hold without drive', 'normal drive after handoff'}
    lifecycle = {'clean engine process exit', 'closed client session identity', 'released game thread schedule'}
    control = fail(not band or any(not route_checks[k] for k in route_checks if k != 'stability'))
    has_route = bool(load(trial / 'result.json').get('route'))
    if has_route and not route and control == 'PASS':
        control = 'OPEN'
    end = {'matching final settlement and EndAck', 'HV contactors after Complete', 'NormalStop',
           'Host Plant exit', 'CARLA/NX exit'}
    outcomes = dict(vehicle=fail(not joint['normal'] or not band or actual['host_brake_frames'] > 0),
                    control=control, timing=fail(watch or bool(errors & timing)),
                    normal_stop=fail(not stop['physical_stop_ms'] or not joint['stationary'] or bool(errors & normal_stop)),
                    independent_protection='OBSERVED' if actual['host_brake_frames'] else 'NOT_EXERCISED',
                    shutdown=fail(bool(errors & end)), recording=fail(not wal_complete or bool(plant_messages and
                        any('writer full' in s or 'stream drain' in s or 'wire drain' in s for s in plant_messages))),
                    lifecycle=fail(bool(errors & lifecycle)), endurance_300s='NOT_TESTED' if plateau < 300000 else fail(not joint['passed']))
    return dict(run=run.name, session=load(trial/'result.json')['binding']['run'], joint=joint['passed'],
                errors=joint['errors'], outcomes=outcomes, frames=frames, band_ms=joint['body_band_ms'],
                stop_complete_ms=joint['normal_stop_ms'], stop=stop, normal=joint['normal'],
                protection_frames=actual['host_brake_frames'], active_ratio=physics['active_ratio'],
                bytes=files, wal=writer, plant_messages=plant_messages,
                host=resources(run/'resources.csv'), nx=resources(run/'nx/resources.csv'))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path)
    p.add_argument('--ticks', type=int, required=True)
    p.add_argument('--plateau-ms', type=int, required=True)
    p.add_argument('--target-mps', type=float, default=.5)
    p.add_argument('--route-audit', type=Path)
    args = p.parse_args()
    print(json.dumps(verdict(args.run, args.ticks, args.plateau_ms, args.target_mps, args.route_audit), indent=2))
