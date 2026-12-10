"""Reproduce the legacy joint decision and report independently observable RB1 outcomes."""
import argparse
import csv
import json
import math
import struct
from pathlib import Path

from audit_load import resource_peaks
from audit_stability import check_run, load
from endurance_metrics import resources
from release_margins import distribution


def stop_physics(run, start):
    previous = first = stopped = brake = hold = open_coils = speed = None
    distance = 0.0
    if start:
        with (run / 'trial/trace.jsonl').open() as stream:
            for line in stream:
                row = json.loads(line)['receipt']
                actual = row['original_actual']['admitted_actual']
                # Protection can continue after the last certified NX clock
                # observation. End stop timing at that receipt.
                if actual['protection'] and 'nx_apply_earliest_ns' not in row:
                    break
                when = int(row['nx_apply_earliest_ns'])
                if when < start:
                    continue
                state = row['physics']
                if actual['protection']:
                    break
                if first is None:
                    first = when
                    speed = state['body_forward_velocity_m_s']
                if stopped is None:
                    pos = state['body_world_position_m'][:2]
                    if previous is not None:
                        distance += math.dist(previous, pos)
                    previous = pos
                    if abs(state['body_forward_velocity_m_s']) <= .001 and len(state['wheels']) == 4 and all(
                            w['solver_omega_rad_s'] == 0 for w in state['wheels']):
                        stopped = when
                if brake is None and actual['pressure_pa'] > 0:
                    brake = when
                if hold is None and actual['normal_stop']:
                    hold = when
                if hold and int(row['coil_bits']) & 7 == 0:
                    open_coils = when
                    break
    return dict(first_sample_speed_mps=speed,
                first_applied_hold_ms=(hold-start)/1e6 if hold else None,
                contactors_open_ms=(open_coils-start)/1e6 if open_coils else None,
                first_positive_pressure_ms=(brake-start)/1e6 if brake else None,
                physical_stop_ms=(stopped-start)/1e6 if stopped else None,
                first_sample_delay_ms=(first-start)/1e6 if first else None,
                post_request_sample_distance_m=distance if stopped else None)


def sdk_spans(run):
    result = {}
    for role in ('central', 'front', 'rear'):
        pending, durations = {}, []
        unmatched = 0
        with (run/'nx'/f'{role}-1.sdk-api.csv').open() as stream:
            for r in csv.DictReader(stream):
                if r['event'] not in ('send-begin', 'send-return'):
                    continue
                key = tuple(r[k] for k in ('lane', 'method', 'bytes', 'crc', 'owner_epoch',
                                           'owner_token', 'owner_sender', 'owner_receiver'))
                t = int(r['ns'])
                if r['event'] == 'send-begin':
                    if key in pending:
                        unmatched += 1
                    pending[key] = t
                else:
                    begin = pending.pop(key, None)
                    if begin is None or begin > t:
                        unmatched += 1
                    else:
                        durations.append(t-begin)
        result[role] = dict(call_ms=distribution(durations), unmatched=unmatched+len(pending))
    return result


def stop_transport(run, start):
    # Central Stop (operation 5) is emitted only after the configured source dwell.
    # Record each side of the first handoff. A missing result cannot satisfy it.
    first = {}
    with (run/'nx/central-1.transport.csv').open() as stream:
        for row in csv.DictReader(stream):
            if not start or int(row['ns']) < start or row['operation'] != '5':
                continue
            side = row['peer']
            if side not in ('0', '1'):
                continue
            key = (row['epoch'], row['token'])
            if side not in first and row['event'] == 'central-enqueued' and row['decision'] == '1':
                first[side] = dict(identity=key, request_ms=(int(row['ns'])-start)/1e6, ack_ms=None)
            if side in first and row['event'] == 'central-result-accepted' and first[side]['identity'] == key:
                first[side]['ack_ms'] = (int(row['ns'])-start)/1e6
    return first


def recording_state(trial, expected):
    path = trial/'native-recording.json'
    if not path.exists() and expected is None:
        return None  # Legacy v3 predates the summary.
    state = load(path)
    mode = state['profile']
    if mode not in ('audit', 'runtime', 'debug') or (expected is not None and mode != expected):
        raise ValueError('recording profile identity')
    n, written, omitted = (state[k] for k in ('publication_eligible', 'publication_formatted', 'publication_omitted'))
    if min(n, written, omitted) < 0 or written + omitted != n:
        raise ValueError('publication accounting')
    detail = trial/'native-publication.csv'
    if mode == 'runtime':
        if detail.exists() or written or state['writer_failed'] or state['publication_highwater']:
            raise ValueError('unexpected Runtime publication writer')
    elif not state['writer_failed']:
        if omitted or (n and not detail.is_file()):
            raise ValueError('unreported publication loss')
        if detail.exists():
            with detail.open() as stream:
                if sum(1 for _ in csv.DictReader(stream)) != written:
                    raise ValueError('publication row count')
    return state


def wire_reservation(run, ticks):
    manifest = run/'storage-profile.json'
    receipt = run/'trial/native-wire-reservation.json'
    expected = load(manifest).get('wire_reserve_requested') if manifest.exists() else None
    if expected is not None and expected != receipt.exists():
        raise ValueError('wire reservation profile mismatch')
    if not receipt.exists():
        return None
    data = load(receipt)
    with (run/'trial/native-wire.bin').open('rb') as wire:
        first = wire.read(8)
    if (len(first) != 8 or data['requested_bytes'] != ticks*80*1024 or
            data['allocated_bytes'] < data['requested_bytes'] or data['logical_bytes'] != 0 or
            not 0 < data['begin_ns'] <= data['end_ns'] <= struct.unpack('=Q', first)[0]):
        raise ValueError('wire storage was not reserved before the first original record')
    return data


def drive_contract(run):
    profile = run/'hv-profile.txt'
    result = load(run/'trial/result.json')
    native = result.get('native_initial', {})
    actual = run/'nx/drive-hv-dependency-ns'
    if not profile.exists() and not actual.exists():
        return None
    expected = profile.read_text().strip() if profile.exists() else None
    limits = {'reference':30_000_000,'m12-wall10-hv50-v1':50_000_000}
    values = [result['hv_dependency_ns'], native['hv_dependency_ns'], int(actual.read_text())]
    if len(set(values))!=1 or values[0] not in limits.values() or (expected and limits[expected]!=values[0]):
        raise ValueError("Host/NX Drive contract mismatch")
    return dict(profile=expected or next(k for k,v in limits.items() if v==values[0]), hv_dependency_ns=values[0])


def verdict(run, ticks, plateau, target, route=None, expected_profile=None, wire_cap=None):
    joint = check_run(run, ticks, plateau, target)
    errors = set(joint['errors'])
    actual = load(run / 'integrated-audit.json')
    physics = actual['physics']
    frames = physics['frames']
    central = load(run / 'nx/central-1.json')
    trial = run / 'trial'
    def fail(failed):
        return 'FAIL' if failed else 'PASS'
    watch = any(e.startswith(('4ms ', 'watch span ', 'watch slots ')) for e in errors)
    wal = Path(str((trial / 'native-ev.sqlite').resolve()) + '.writer.json')
    writer = load(wal)
    declared = run/'recording-profile.txt'
    if declared.exists():
        profile = declared.read_text().strip()
        if expected_profile is not None and expected_profile != profile:
            raise ValueError('manifest differs from requested recording profile')
        if profile != 'audit' or (trial/'native-recording.json').exists():
            expected_profile = profile
    recording = recording_state(trial, expected_profile)
    wal_complete = (actual['original_packet_comparison'] == 'PASS' and physics['journal'] == 'PASS' and frames == ticks and
                    writer['entries_offered'] == writer['entries_committed'] == 2*ticks)
    route_checks = load(route)['checks'] if route else {}
    required_route = {'route_identity', 'wire_pose', 'all_frames', 'nx_controller_sources',
                      'path', 'curve_exposure', 'speed'}
    if route and not required_route.issubset(route_checks):
        raise ValueError('incomplete route audit')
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
    writer_failure = any('writer full' in msg or 'stream drain' in msg or 'wire drain' in msg
                         for msg in plant_messages)
    audit_loss = recording and recording['profile'] == 'audit' and recording['writer_failed']
    lease = stop_transport(run, central['normal_stop_started'])
    complete_lease = set(lease) == {'0', '1'} and all(side['ack_ms'] is not None for side in lease.values())
    outcomes = dict(vehicle=fail(not joint['normal'] or not band or actual['host_brake_frames'] > 0),
                    control=control, timing=fail(watch or bool(errors & timing)),
                    normal_stop=fail(stop['physical_stop_ms'] is None or not joint['stationary'] or not complete_lease or bool(errors & normal_stop)),
                    independent_protection='OBSERVED' if actual['host_brake_frames'] else 'NOT_EXERCISED',
                    shutdown=fail(bool(errors & end)), recording=fail(not wal_complete or writer_failure or audit_loss),
                    lifecycle=fail(bool(errors & lifecycle)), endurance_300s='NOT_TESTED' if plateau < 300000 else fail(not joint['passed']))
    return dict(run=run.name, drive_contract=drive_contract(run), session=load(trial/'result.json')['binding']['run'], joint=joint['passed'],
                errors=joint['errors'], outcomes=outcomes, frames=frames, band_ms=joint['body_band_ms'],
                stop_complete_ms=joint['normal_stop_ms'], stop=stop, normal=joint['normal'],
                protection_frames=actual['host_brake_frames'], active_ratio=physics['active_ratio'],
                bytes=files, wal=writer, recording=recording, wire_reservation=wire_reservation(run, wire_cap or ticks),
                plant_messages=plant_messages,
                board=resource_peaks(run/'nx/tegrastats.log'), sdk=sdk_spans(run),
                wire_writers={name: load(path) if path.exists() else None for name,path in
                              [('host', trial/'native-wire.bin.writer.json'), ('nx', run/'nx/carla-wire.bin.writer.json')]},
                first_stop_lease=lease,
                watch_faults={p.stem: doc['fault_ns'] for p in sorted((run/'nx').glob('*.watch.json'))
                              if (doc := load(p)).get('fault_ns')},
                host=resources(run/'resources.csv'), nx=resources(run/'nx/resources.csv'))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path)
    p.add_argument('--ticks', type=int, required=True)
    p.add_argument('--plateau-ms', type=int, required=True)
    p.add_argument('--target-mps', type=float, default=.5)
    p.add_argument('--route-audit', type=Path)
    p.add_argument('--profile', choices=('audit', 'runtime', 'debug'))
    p.add_argument('--wire-cap', type=int, help='declared maximum frame count used for preallocation')
    args = p.parse_args()
    if args.wire_cap is not None and args.wire_cap < args.ticks:
        p.error('wire reservation cap is smaller than the physical result')
    try:
        result = verdict(args.run, args.ticks, args.plateau_ms, args.target_mps,
                         args.route_audit, args.profile, args.wire_cap)
    except (OSError, ValueError, KeyError, AssertionError) as error:
        print(json.dumps(dict(run=args.run.name, joint=False, evidence_complete=False,
                              errors=[f"{type(error).__name__}: {error}"]), indent=2))
        raise SystemExit(1)
    print(json.dumps(result, indent=2))
