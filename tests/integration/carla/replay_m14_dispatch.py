"""Diagnose a recorded M14 Host command loss, including a truncated trial.

Compare native outputs up to the first divergence. Never feed changed outputs
to the archived physics or count a diagnostic replay as a completed drive.
"""
import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from audit_m11_metric_world import read_pixels
from evidence_io import json_rows, read_json
from m11_localization import native_input, native_profile
from m11_metric_camera import pair_fields
from m7_1p_bridge import DOMAIN


def replay(trial, binary, depth):
    cfg = read_json(trial / 'metric-config.json')
    settings = read_json(trial / 'localization-config.json')
    profile = cfg['classical']
    cases = {'s01-20-command-loss': (20, 24000), 's01-40-command-loss': (40, 44000),
             'flat-60-command-loss': (60, 60000)}
    expected = cases.get(cfg['case'])
    if (not expected or profile['id'] != f'm14-command-loss{expected[0]}-v1'
            or profile['name'] != cfg['case'] or profile.get('front_command_loss_ms') != expected[1]
            or settings['mode'] != 'control' or (trial.parent / 'bridge.json').exists()):
        raise ValueError('require Host M14 front command loss')
    pairs = {}
    for pair in json_rows(trial / 'metric-pairs.jsonl'):
        if pair['barrier_frame'] in pairs:
            raise ValueError('duplicate camera barrier')
        pairs[pair['barrier_frame']] = pair
    command = [binary, '--native-solver-work', '1', '42', '7', str(cfg['ego']),
               '--sim-horizon-ms', str(profile['ticks']*10), '--route', trial / 'route.txt',
               '--speed-profile', native_profile(settings), '--classical',
               f"{profile['speed_cap_mps']} 1 {json.dumps(str(depth))} 1",
               '--diagnostic-fault', 'front-command-loss']
    report = dict(diagnostic_only=True, binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                  equal_prefix=0, first_difference=None)
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        sensors = cfg['sensors']
        proc.stdin.write(f"METRIC_INIT {cfg['episode']} {cfg['ego']} {sensors['rgb']['id']} "
                         f"{sensors['depth']['id']} {cfg['wall_enable_ns']}\n")
        fixes = json_rows(trial / 'localization-sensors.jsonl')
        for index, row in enumerate(json_rows(trial / 'trace.jsonl')):
            fix = next(fixes, None)
            if (not fix or index != row['index'] or row['frame'] != fix['frame'] or
                    row.get('metric_pair_omitted') or row.get('localization_omission')):
                raise ValueError('incomplete sensor inputs')
            if row.get('work_input'):
                proc.stdin.write(row['work_input'] + '\n')
            proc.stdin.write(native_input(fix, 42, DOMAIN) + '\n')
            if pair := pairs.get(row['frame']):
                depth.write_bytes(read_pixels(trial, pair['depth']))
                proc.stdin.write(pair_fields(pair, cfg).decode())
            proc.stdin.write(row['native_input'] + '\n')
            proc.stdin.flush()
            result = json.loads(proc.stdout.readline())
            recorded = row['native']
            if result != recorded:
                report['first_difference'] = dict(index=index, frame=row['frame'],
                    keys=sorted(k for k in result.keys() | recorded.keys() if result.get(k) != recorded.get(k)),
                    recorded=recorded['admission'], replayed=result['admission'],
                    detection_ns=result['speed_terminal']['detection_ns'])
                break
            report['equal_prefix'] += 1
    if proc.returncode or not (report['equal_prefix'] or report['first_difference']):
        raise ValueError('native replay failed or empty')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('binary', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        print(json.dumps(replay(args.trial, args.binary, Path(temp) / 'depth'), indent=2))
