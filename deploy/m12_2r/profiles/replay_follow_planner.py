"""Rebuild S01 planner inputs from accepted metric scenes, original ECU receipts and LOC history."""
import argparse
import csv
import json
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from live_planning import project, replay_input
from nx_metric_shadow import NativeMetricShadow
from replay_gap_planner import require


def scene(packet, q, owner):
    m = packet['nx_metric']
    require(m['accepted'] and [m['frame'], m['source_ns']] == q['raw_scene'][2:]
            and [m['admitted_ns'], m['expires_ns']] == q['raw_scene_times'][:2]
            and packet['nx_metric_end_ns'] == q['native_metric_ack'][3], 'metric mismatch')
    # The receiver trace is taken at PAIR, but the planner reads snapshot()
    # at the later LOC stamp. Apply its strict removal rule on the source clock.
    now = q['original_pose'][3]
    require(m['admitted_ns'] <= now < m['expires_ns'], 'unavailable source snapshot')
    tracks = []
    for t in m['tracks']:
        if now >= t['expires_ns']:
            continue
        tracks.append({'identity': [t['id'], t['frame'], t['source_ns'], t['expires_ns']],
                       'class': t['class_id'], 'counts': t['observations'], 'status': t['status'],
                       'reason': t['reason'], 'confidence': t['confidence'], 'box': t['box'],
                       'geometry': [x for k in ('world_m', 'world_velocity', 'sigma_position_m',
                                                'sigma_velocity_mps', 'extent') for x in t[k]]})
    c = m['corridor']
    return dict(stamp=q['raw_scene'], pair=owner[2:6], times=q['raw_scene_times'], tracks=tracks,
                revision=2, status=m['status'], reason=m['reason'],
                corridor=[c[k] for k in ('status', 'blind_to_m', 'clear_to_m', 'far_limit_m',
                                        'half_width_m', 'ground_cells', 'total_cells', 'first_obstacle_m')])


def inputs(run, exe, rows):
    wanted = {q[k][2] for q in rows for k in ('original_pose', 'raw_scene')}
    packets = {r['frame']: r for r in json.loads((run/'trial/shadow-transport.json').read_bytes())}
    poses, samples, frames = {}, {}, {}
    metric = NativeMetricShadow(exe)
    try:
        with (run/'trial/localization-sensors.jsonl').open() as fp:
            for meta in map(json.loads, fp):
                for pose in meta['poses']:
                    n = pose[0]
                    if n > max(wanted):
                        break
                    metric.push(dict(meta, poses=[pose]), overlapping=True)
                    samples[n] = metric.samples[n]
                    if n in wanted:
                        poses[n] = metric.snapshot()[0]['pose']
                if metric.last_pose >= max(wanted):
                    break
        owner = metric.owner
    finally:
        metric.close()
    with (run/'nx/pose-pipeline.csv').open() as fp:
        for event in csv.DictReader(fp):
            if event['event'] != 'receipt':
                continue
            n = int(event['frame'])
            receipt = (int(event['source_ns']), owner[0], owner[1], rows[0]['epoch'], owner[3], int(event['end_ns']))
            require(frames.setdefault(n, receipt) == receipt, 'receipt conflict')
    for q in rows:
        frame, capture = q['original_pose'][2], q['raw_scene'][2]
        now, old = poses[frame], poses[capture]
        require(q['run'] == owner[0] and q['epoch'] == owner[1] and
                now['stamp'] == q['original_pose'] and old['stamp'] == q['raw_scene']
                and now['sources'] == q['raw_pose_sources'], 'localization mismatch')
        packet = packets[capture]
        require(math.dist(old['state'], packet['nx_metric']['capture_state']) < 1e-9, 'capture state mismatch')
        raw = dict(pose=now, capture_pose=old, scene=scene(packet, q, owner), release_ns=now['stamp'][3])
        data, _ = project((raw, samples, owner), frames, tuple(q['native_metric_ack']),
                          (0, q['epoch'], q['slot'], 0, 0, 0, 0, 0))
        require(all(data[k] and data[k]['stamp'] == q[k] for k in ('pose', 'capture_pose', 'scene'))
                and data['pose']['sources'] == q['pose_sources_ns']
                and data['scene']['times'][1] == q['scene_expiry'], 'lost timestamp')
        f = q['force']
        require(f and f[1:4]+f[-1:]+f[4:-1] == q['raw_force'] and f[0] == q['epoch'] and
                f[2] <= q['force_observation_slot'] <= q['slot'] < f[3], 'missing force')
        data['force'] = f
        yield replay_input(data)


def agrees(a, b):
    if isinstance(a, list):
        return len(a) == len(b) and all(agrees(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, float) or isinstance(b, float):
        return abs(a-b) <= 1e-9
    return a == b


def compare(run, metric, baseline, candidate, route):
    result = json.loads((run/'trial/result.json').read_bytes())
    first = int(result['binding']['frame']) + 5080
    with (run/'nx/live-plan.jsonl').open() as fp:
        rows = [q for q in map(json.loads, fp) if q['scene'] and q['scene'][2] >= first]
    require(rows, 'did not reach lead deceleration')
    text = '\n'.join(inputs(run, metric, rows))+'\n'
    marker, _, points = route.read_bytes().partition(b'\n')
    require(marker == b'PROFILE M14-1-S01-WALL' and points, 'unexpected route')
    with TemporaryDirectory() as d:
        path = Path(d)/'route'
        path.write_bytes(b'PROFILE M14-1-S01-NANO-REPLAY\n'+points)

        def evaluate(binary):
            args = [binary, path, str(20/3.6)]
            output = subprocess.run(args, input=text, text=True, check=True, stdout=subprocess.PIPE)
            return list(map(json.loads, output.stdout.splitlines()))

        before, after = evaluate(baseline), evaluate(candidate)
    stops = []
    for q, old, new in zip(rows, before, after, strict=True):
        require(old['release_ns'] == q['slot'] == new['release_ns'] and
                old['reason'] == q['classical_reason'], 'baseline reason mismatch')
        plan = old['candidate']
        require(bool(plan) == bool(q['classical']), 'baseline availability')
        if plan:
            require(all(agrees(v, q['classical'][k]) for k, v in plan.items() if k != 'sequence'),
                    'baseline trajectory mismatch')
        if not new['reason'] and new['candidate'] and new['candidate']['normal_stop']:
            stops.append(dict(frame=q['scene'][2], tick=q['scene'][2]-first+5080,
                              speed_mps=new['pose']['state'][3], clearance_m=new['limits'][4],
                              stopping_m=new['limits'][7], slot=q['slot']))
    return dict(releases=len(rows), first_stop=stops[0] if stops else None, stop_candidates=len(stops))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('run', 'metric', 'baseline', 'candidate', 'route'):
        parser.add_argument(name, type=Path)
    print(json.dumps(compare(**vars(parser.parse_args())), indent=2, allow_nan=False))
