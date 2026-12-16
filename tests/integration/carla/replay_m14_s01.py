#!/usr/bin/env python3
"""Diagnose M14 straight and bend rejections from recorded detections, depth and localization.

Only the world model and planner are run again. The recorded vehicle motion
does not change if the planner produces a different command.
"""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from audit_m11_classical import M14_CASES, replay_input
from audit_m11_metric_world import native_replay
from evidence_io import json_rows, read_json


def replace_observation(plan, observation):
    scene = plan['scene']
    if (not observation['accepted'] or scene['stamp'][2:] != [observation['frame'], observation['source_ns']]
            or scene['times'][:2] != [observation['admitted_ns'], observation['expires_ns']]
            or plan['capture_pose']['state'] != observation['capture_state']):
        raise ValueError('different capture, admission, expiry or pose')
    c = observation['corridor']
    corridor = [c['status'], c['blind_to_m'], c['clear_to_m'], c['far_limit_m'], c['half_width_m'],
                c['ground_cells'], c['total_cells'], c['first_obstacle_m']]
    tracks = [{
        'identity': [t['id'], t['frame'], t['source_ns'], t['expires_ns']],
        'status': t['status'], 'reason': t['reason'], 'counts': t['observations'],
        'confidence': t['confidence'], 'box': t['box'], 'class': t['class_id'],
        'geometry': [*t['world_m'], *t['world_velocity'], *t['sigma_position_m'],
                     *t['sigma_velocity_mps'], *t['extent']],
    } for t in observation['tracks']]
    return dict(plan, scene=dict(scene, status=observation['status'], reason=observation['reason'],
                                 corridor=corridor, tracks=tracks))


def compare(plans, observations, planner, route, cap):
    scenes = {s['frame']: s for s in observations if s['accepted']}
    if any(p['scene']['stamp'][2] not in scenes for p in plans):
        raise ValueError('missing accepted S01 observation')
    updated = [replace_observation(p, scenes[p['scene']['stamp'][2]]) for p in plans]
    inputs = ''.join(replay_input(p)+'\n' for p in updated).encode()
    process = subprocess.run([planner, route, str(cap)], input=inputs, stdout=subprocess.PIPE, check=True)
    predictions = [json.loads(row) for row in process.stdout.splitlines()]
    if [p['release_ns'] for p in predictions] != [p['release_ns'] for p in plans]:
        raise ValueError('incomplete planner replay')
    changes = [dict(frame=p['scene']['stamp'][2], release_ns=p['release_ns'],
                    recorded=p['reason'], replayed=q['reason'])
               for p, q in zip(plans, predictions) if p['reason'] != q['reason']]
    return dict(diagnostic_only=True, releases=len(plans), changed_reasons=changes,
                recorded_rejections=sum(bool(p['reason']) for p in plans),
                replayed_rejections=sum(bool(p['reason']) for p in predictions),
                plan_input_sha256=hashlib.sha256(inputs).hexdigest())


def replay_profile(case, route_header):
    name = case['name']
    if M14_CASES.get(name) != (case['id'], route_header):
        raise ValueError('unexpected M14 route or fixture identity')
    # Match the native planner fixture. Long routes also change localization.
    for prefix, option, kmh in [('s01-20', 'straight20', 20), ('s01-40', 'long80', 40),
                                ('flat-60', 'probe120', 60)]:
        if name.startswith(prefix) and case['speed_cap_mps'] == kmh/3.6:
            return {option: True}
    raise ValueError('unsupported route or speed for M14 replay')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--bin', type=Path, default=Path('build/host-test/tests/integration/carla/m7_1f'))
    args = parser.parse_args()
    trial = args.trial
    config = read_json(trial/'metric-config.json')
    case = config['classical']
    route = trial/'route.txt'
    profile = replay_profile(case, route.read_text().splitlines()[0])
    plans = [r['native']['classical'] for r in json_rows(trial/'trace.jsonl') if r['native'].get('classical')]
    if not plans or not all(p['scene'] and p['capture_pose'] for p in plans):
        raise ValueError('need recorded plans with localization and camera observations')
    end = plans[-1]['scene']['stamp'][2]
    pairs = [row for row in json_rows(trial/'metric-pairs.jsonl') if row['frame'] <= end]
    args.output.mkdir(parents=True, exist_ok=False)
    path = args.output/'scenes.jsonl'
    native_replay(trial, pairs, config, args.bin/'m11_metric_replay', path, **profile)
    result = compare(plans, json_rows(path), args.bin/'m11_classical_replay', route, case['speed_cap_mps'])
    result.update(case=case['name'], metric_profile=next(iter(profile)), exposures=len(pairs))
    summary = json.dumps(result, indent=2)
    (args.output/'diagnostic.json').write_text(summary+'\n')
    print(summary)


if __name__ == '__main__':
    main()
