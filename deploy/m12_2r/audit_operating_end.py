"""Check the sealed final frame and the physical hold that triggered End."""
import argparse
import csv
from collections import deque
import json
from pathlib import Path

from clock_profile import exchanges


def audit(run, cap):
    trial = run / 'trial'
    result = json.loads((trial / 'result.json').read_text())
    frame = result.get('operating_terminal_frame')
    count = result['completed_physics']
    if not frame or not 100 <= count <= cap or result['native_exit'] != 0:
        raise ValueError('bounded normal operating close not observed')
    if result.get('pose_source') is not None or (trial / 'pose-settled.bin').exists():
        from audit_pose_timing import audit as audit_poses
        if (result.get('pose_source') != 'settled-plant-v1' or not (trial / 'pose-settled.bin').is_file() or
                audit_poses(trial)['settled']['matched'] != count):
            raise ValueError('incomplete settled pose evidence')
    boundary = trial / 'native-first-boundary.csv'
    if boundary.is_file():
        with boundary.open() as stream:
            if next(csv.DictReader(stream), None):
                raise ValueError('Host selected protection before the normal session closed')
    with (trial / 'native-end.csv').open() as stream:
        end, = csv.DictReader(stream)
    if (int(end['frame']) != frame or int(end['durable']) != frame or int(end['count']) != count
            or not 0 < int(end['sent_ns']) <= int(end['ack_ns'])):
        raise ValueError('final durable frame or EndAck mismatch')
    policy = run / 'clock-policy.txt'
    if policy.exists() and policy.read_text().strip() == 'certified-horizon':
        host = exchanges(trial / 'native-clock.csv')
        if not host or host != exchanges(run / 'nx/carla-clock.csv'):
            raise ValueError('unconfirmed terminal clock exchange')
        if any(row[3] > int(end['sent_ns']) for row in host):
            raise ValueError('clock exchange completed after End')
    terminal = deque(maxlen=100)
    total = 0
    with (trial / 'trace.jsonl').open() as stream:
        for total, line in enumerate(stream, 1):
            terminal.append(json.loads(line)['receipt'])
    if total != count or len(terminal) != 100:
        raise ValueError('incomplete physical hold evidence')
    for expected, row in enumerate(terminal, frame - len(terminal) + 1):
        actual = row['original_actual']['admitted_actual']
        physical = row['physics']
        if (int(row['frame']) != expected or not actual['normal_stop'] or actual['protection']
                or abs(actual['torque_nm']) > 1 or actual['pressure_pa'] < 100000
                or row['wall_authority_expired_during_physics'] or not int(row['coil_source_ns'])
                or int(row['coil_bits']) & 7 or abs(physical['body_forward_velocity_m_s']) > .01
                or any(abs(wheel['solver_omega_rad_s']) > .01 for wheel in physical['wheels'])):
            raise ValueError(f'physical hold failed at frame {expected}')
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('cap', type=int)
    args = parser.parse_args()
    print(audit(args.run, args.cap))
