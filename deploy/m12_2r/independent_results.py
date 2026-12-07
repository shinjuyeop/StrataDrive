"""Split development evidence from a closed, bounded-clock run. Preserve the joint verdict."""
import argparse
import csv
import json
from pathlib import Path
from statistics import mean

from audit_integrated import evaluate, trace_rows
from audit_route import audit as audit_route
from audit_stability import check_run
from clock_profile import Profile
from endurance_metrics import resources
from inspect_interrupted_release import receipts
from release_margins import distribution
from selected_clock import measure as selected_clock


def load(path):
    return json.loads(path.read_text())


# Any unrecognised failure leaves the split verdict unresolved.
LIFECYCLE = {'clean engine process exit', 'Host Plant exit',
             'closed client session identity', 'released game thread schedule'}
FUNCTION = {'unexpected Host protection', 'NormalStop', 'normal drive after handoff',
            'hold without drive', 'physical stationary hold', 'HV contactors after Complete',
            'gap after first normal command', 'plateau and terminal hold'}
TIMING = {'NX fixture', 'full physical horizon', 'EV/WAL/original expiry', 'physical grid',
          'matching final settlement and EndAck', 'nine guarded processes',
          'NormalStop completion exceeded 2500ms'}
PLANT_WATCH = 'plant-1.native.watch'


def summarize(run, ticks, plateau, target, route):
    report = dict(run=run.name, vehicle='OPEN', timing='OPEN', lifecycle='OPEN', joint='OPEN')
    trial = {}
    try:
        server = load(run/'server-trial.json')
        report['exit_codes'] = {'probe': server.get('probe_exit'), 'ue': server['server_exit']}
        if server['server_exit'] != 0 or server.get('forced_stop'):
            report.update(lifecycle='FAIL', joint='FAIL')
        trial = load(run/'trial/result.json')
        exits = load(run/'exits.json')
        nx = load(run/'nx/result.json')
        report['exit_codes'].update(plant=trial.get('native_exit'), nx_fixture=exits['nx'],
                                    carla_runner=exits['carla'])
        report['nx_processes'] = {p['role']: p['exit'] for p in nx['processes']}
        audit_complete_run(run, ticks, plateau, target, route, trial, server, exits, nx, report)
    except (KeyError, ValueError, OSError, IndexError, TypeError, StopIteration) as exc:
        report['audit_error'] = str(exc)
        if trial.get('protected', 0) or trial.get('status') == 'FAIL':
            report['vehicle'] = 'FAIL'
        if 'FAIL' in (report['vehicle'], report['lifecycle'], report['timing']):
            report['joint'] = 'FAIL'
    return report


def terminal_plant_miss(run, clock, nx, last_acquisition):
    native = nx['native']
    if (nx.get('forced_cleanup') or not nx['terminal_drain']['pass'] or
            native['errors'] != [f'unexpected native deadline miss: {PLANT_WATCH}.json']):
        return None
    plant = next(row for row in native['processes'] if row['file'] == f'{PLANT_WATCH}.json')
    miss = plant['first_miss']
    end_received = load(run/'nx/plant.json')['end_received_ns']
    with (run/'trial/native-end.csv').open() as stream:
        ack = next(csv.DictReader(stream))
    if (plant['misses'] == 1 and miss['owner'] == 8 and miss['start'] == miss['end'] == 0 and
            clock.bounds(last_acquisition)[1] <= end_received < miss['release'] and
            miss['deadline'] - miss['release'] == 4_000_000 and
            miss['deadline'] == plant['fault_deadline'] and
            clock.bounds(int(ack['ack_ns']))[1] < plant['fault_ns']):
        return dict(end_received_ns=end_received, missed_release=miss, fault_ns=plant['fault_ns'])
    return None


def audit_complete_run(run, ticks, plateau, target, route, trial, server, exits, nx, report):
    if (any(report['exit_codes'][name] != 0 for name in ('probe', 'ue', 'plant')) or
            server.get('forced_stop') or trial.get('native_forced_stop') or
            any(code != 0 for code in report['nx_processes'].values())):
        report['lifecycle'] = 'FAIL'

    joint = evaluate(run)
    stable = check_run(run, ticks, plateau, target, audit=joint)
    report.update(joint_stability=stable, physics=joint['physics'],
                  original_packets=joint['original_packet_comparison'], protection=joint['host_brake_frames'],
                  verified_source_recoveries=joint['verified_source_recoveries'])
    errors = set(stable['errors'])
    errors.discard('CARLA/NX exit')
    if exits['nx'] != 0:
        errors.add('NX fixture')
    if exits['carla'] != 0 and report['lifecycle'] != 'FAIL':
        errors.add('clean engine process exit')
    known = (LIFECYCLE | FUNCTION | TIMING |
             {name for name in errors if name.startswith(('4ms ', 'watch span ', 'watch slots '))})
    if errors - known:
        raise ValueError('unclassified checks '+str(sorted(errors-known)))
    if report['lifecycle'] != 'FAIL':
        report['lifecycle'] = 'FAIL' if errors & LIFECYCLE else 'PASS'
    functional = sorted(errors & FUNCTION)
    timing = sorted(errors - LIFECYCLE - FUNCTION)
    if route:
        path = audit_route(run, route, target, normal=stable)
        report['route'] = path
        for name, ok in path['checks'].items():
            if not ok and name != 'stability':
                (timing if name in ('wire_pose', 'all_frames', 'nx_controller_sources') else functional).append(name)

    clock = Profile(run)
    if not clock.dynamic:
        raise ValueError('missing paired bounded-clock evidence')
    selected = selected_clock(run)
    report['selected'] = selected
    if not selected['selected'] or selected['negative_margins'] or selected['certificate_failures']:
        timing.append('selected command clock certificate')
    adapters = {name: load(run/'nx'/f'{name}-1.json') for name in ('front', 'rear', 'central')}
    report['queues'] = {name: {key: adapter[key] for key in
                              ('overflow', 'rx_highwater', 'authority_highwater', 'sdk_evidence_highwater')}
                        for name, adapter in adapters.items()}
    if any(queue['overflow'] for queue in report['queues'].values()):
        timing.append('queue overflow')

    best = []
    current = []
    best_duration = 0
    peak = 0.
    first_apply = last_acquisition = first_normal = first_protection = band_start = None
    spool = receipts(run/'engine-spool', trial['binding'])
    for item, row in zip(trace_rows(run/'trial/trace.jsonl'), spool, strict=True):
        if item['receipt'] != row:
            raise ValueError(f"exported receipt differs from engine spool at frame {row['frame']}")
        admitted = row['original_actual']['admitted_actual']
        speed = row['physics']['body_forward_velocity_m_s']
        applied = int(row['wall_applied_ns'])
        last_acquisition = int(row['physics_acquisition_end_ns'])
        if first_apply is None:
            first_apply = applied
        if admitted['normal']:
            first_normal = first_normal or int(row['frame'])
            rear = sum(wheel['solver_omega_rad_s'] for wheel in row['physics']['wheels'][2:]) * .355 / 2
            peak = max(peak, rear, speed)
        if admitted['normal'] and abs(speed - target) <= .05:
            band_start = applied if band_start is None else band_start
            current.append(abs(speed - target))
            if applied - band_start > best_duration:
                best_duration = applied - band_start
                best = current
        else:
            current = []
            band_start = None
        if admitted['protection'] and first_protection is None:
            first_protection = int(row['frame'])
    if first_apply is None:
        raise ValueError('missing engine receipts')
    fresh = False
    try:
        clock.bridge.interval(max(first_apply, clock.bridge.starts[0]), last_acquisition)
        clock.bounds(first_apply)
        fresh = True
    except ValueError:
        timing.append('clock coverage across physics')
    if peak > target * 1.1:
        functional.append('overspeed')
    renewals = len(clock.bridge.history) - 1
    attempts = clock.bridge.count - 8
    report.update(first_normal=first_normal, first_protection=first_protection,
                  band_mae_mps=mean(best) if best else None, peak_mps=peak,
                  overspeed_percent=(peak / target - 1) * 100, clock_exchanges=clock.bridge.count,
                  renewals=renewals, renewal_attempts=attempts, clock_fresh_across_physics=fresh,
                  renewal_spacing_ms=distribution([b-a for a,b in zip(clock.bridge.starts, clock.bridge.starts[1:])]),
                  host=resources(run/'resources.csv'), nx=resources(run/'nx/resources.csv'))
    terminal_miss = None
    if report['lifecycle'] == 'PASS' and set(timing) == {'NX fixture', f'watch span {PLANT_WATCH}.csv'}:
        terminal_miss = terminal_plant_miss(run, clock, nx, last_acquisition)
        if terminal_miss:
            report['terminal_plant_miss'] = terminal_miss
    report.update(vehicle_errors=functional, timing_errors=timing,
                  timing='FAIL' if timing else 'PASS',
                  vehicle='FAIL' if functional else 'OPEN' if timing and not terminal_miss else 'PASS')
    report['joint'] = 'PASS' if all(report[key] == 'PASS' for key in ('vehicle', 'timing', 'lifecycle')) else 'FAIL'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--ticks', required=True, type=int)
    parser.add_argument('--plateau-ms', required=True, type=int)
    parser.add_argument('--target-mps', default=.5, type=float, choices=(.5,1.,2.))
    parser.add_argument('--route',type=Path)
    args = parser.parse_args()
    result = summarize(args.run, args.ticks, args.plateau_ms, args.target_mps, args.route)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['joint']=='PASS' else 1)
