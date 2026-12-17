"""Compare stored scene-loss releases offline, without synthesizing receipts or deadlines."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from live_planning import project, replay_input
from replay_horizon_gap import replay


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def inputs(run, metric, gap):
    rows = []
    with (run/'nx/live-plan.jsonl').open() as stream:
        for q in map(json.loads, stream):
            if q['scene'] and q['scene'][2] == gap:
                rows.append(q)
    require(rows, 'missing planning releases')
    owner = metric.owner
    frames = {}
    with (run/'nx/pose-pipeline.csv').open() as stream:
        for r in csv.DictReader(stream):
            if r['event'] == 'receipt':
                frame = int(r['frame'])
                # This trace records receipt times within the single run / epoch.
                value = (int(r['source_ns']), owner[0], owner[1], rows[0]['epoch'], owner[3], int(r['end_ns']))
                require(frames.setdefault(frame, value) == value, 'ambiguous pose receipt')
    with (run/'trial/localization-sensors.jsonl').open() as stream:
        poses = [p for m in map(json.loads, stream) for p in m['poses'] if p[0] > gap]
    for q in rows:
        require(q['run'] == owner[0] and q['epoch'] == owner[1], 'run or epoch changed')
        frame = q['original_pose'][2]
        require(metric.last_pose <= frame, 'non-monotone release')
        if metric.last_pose < frame:
            run_id, session, episode, ego, rgb, depth, clock, yaw, lever = owner
            metric.push(dict(run=run_id, session=session, episode=episode, ego=ego, rgb_sensor=rgb,
                             depth_sensor=depth, clock=clock, yaw=yaw, lever=lever,
                             poses=[p for p in poses if metric.last_pose < p[0] <= frame]))
        snap = metric.snapshot()
        raw = snap[0]
        require(raw['pose']['stamp'] == q['original_pose'] and raw['pose']['sources'] == q['raw_pose_sources']
                and raw['scene']['stamp'] == q['raw_scene']
                and raw['scene']['times'][:2] == q['raw_scene_times'][:2], 'source mismatch')
        # project() handles the pose and scene. Restore the already admitted force below.
        data, _ = project(snap, frames, tuple(q['native_metric_ack']),
                          (0, q['epoch'], q['slot'], 0, 0, 0, 0, 0))
        require(all(data[k] and data[k]['stamp'] == q[k] for k in ('scene', 'pose', 'capture_pose'))
                and data['pose']['sources'] == q['pose_sources_ns']
                and data['scene']['times'][1] == q['scene_expiry'], 'receipt mismatch')
        f = q['force']
        require(f and f[0] == q['epoch'] and f[1:4] + f[-1:] + f[4:-1] == q['raw_force']
                and f[2] <= q['force_observation_slot'] <= q['slot'] < f[3], 'force mismatch')
        data['force'] = f
        yield q, data


def compare(run, metric, planner, route, previous, check_expiry=False, check_side_ground=False):
    require(not (check_expiry and check_side_ground), 'choose one replay contract')
    records = []
    replayed = {}

    def observe(scene):
        replayed[scene['frame']] = dict(nx_metric=scene)

    def collect(model, gap):
        records.extend(inputs(run, model, gap))

    evidence = replay(run/'trial', metric, previous, after_gap=collect, observe=observe)
    if check_side_ground:
        require(evidence[0]['tracks'] == [3] and not evidence[1]['tracks'] and
                all(r['status'] == r['reason'] == r['corridor'] == 0 for r in evidence),
                'expected one unmeasured distant label and independent clear depth')
    lines = route.read_bytes()
    header, sep, points = lines.partition(b'\n')
    require(header == b'PROFILE M14-2-S01-WALL' and sep and points, 'expected S01 wall route')
    text = ''.join(replay_input(data)+'\n' for _, data in records)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work)/'route.txt'
        path.write_bytes(b'PROFILE M14-2-S01-HORIZON-REPLAY\n'+points)
        args = [str(planner), str(path), str(40/3.6)]
        output = subprocess.run(args, input=text, text=True, check=True, stdout=subprocess.PIPE).stdout
    decisions = []
    for (q, data), plan in zip(records, map(json.loads, output.splitlines()), strict=True):
        require(plan['release_ns'] == q['slot'] and plan['force'] == q['force'], 'planner input')
        scene = data['scene']
        tracks = scene['tracks']
        if check_side_ground:
            from live_planning import dispatch_expiry
            require(not tracks and scene['status'] == scene['reason'] == 0 and
                    scene['corridor'][0] == 0 and scene['corridor'][5] == scene['corridor'][6] > 0,
                    'missing complete depth support')
            end = dispatch_expiry(scene, q['slot'])
            require(plan['candidate'] and plan['candidate']['expiry_ns'] == end ==
                    min(q['scene_expiry'], q['slot'] + 80_000_000) and plan['reason'] == 0,
                    'independent scene did not pass the original planning gate')
            decisions.append(dict(frame=q['pose'][2], slot=q['slot'], previous_expiry=q['prior_offer_expiry_ns'],
                                  fresh_expiry=end, scene_expiry=q['scene_expiry'],
                                  clear_m=plan['limits'][4], stopping_m=plan['limits'][7]))
            continue
        require(len(tracks) == 1 and tracks[0]['reason'] == 4, 'expected one lost track')
        expiry = tracks[0]['identity'][3]
        candidate = plan['candidate']
        if candidate:
            require(candidate['expiry_ns'] <= min(expiry, q['scene_expiry'], q['slot'] + 80_000_000),
                    'candidate outlives input')
        decisions.append(dict(pose=q['pose'][2], slot=q['slot'], live_reason=q['classical_reason'],
                              prior_offer_expiry_ns=q['prior_offer_expiry_ns'],
                              frontier_m=scene['corridor'][7], track_expiry_ns=expiry,
                              remaining_ns=expiry-q['slot'], reason=plan['reason'],
                              accepted=bool(candidate and plan['reason'] == 0),
                              candidate_expiry_ns=candidate['expiry_ns'] if candidate else None,
                              clear_m=plan['limits'][4], stopping_m=plan['limits'][7]))
        if check_expiry:
            from audit_active_plan import person_expiry
            from live_planning import dispatch_expiry
            release = q['slot']
            verdict = replayed[scene['stamp'][2]]['nx_metric']
            require(verdict['reason'] == scene['reason'] == 11, 'expected PersonMargin replay')
            checks = (lambda: dispatch_expiry(scene, release),
                      lambda: person_expiry(run, replayed, verdict, scene['stamp'][3], release))
            for name, check in zip(('dispatch', 'audit'), checks):
                if release + 10_000_000 >= expiry:
                    require(not decisions[-1]['accepted'], 'accepted stale margin')
                    try:
                        check()
                    except ValueError:
                        decisions[-1][name] = 'rejected'
                    else:
                        raise ValueError('uncovered release passed expiry check')
                else:
                    end = check()
                    require(decisions[-1]['accepted'] and candidate['expiry_ns'] == end <= expiry,
                            'native, dispatch and receipt expiry disagree')
                    decisions[-1][name] = end
    return dict(scene=evidence, route_sha256=hashlib.sha256(lines).hexdigest(), releases=decisions)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('run', 'metric', 'planner', 'route'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--previous', type=int, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check-side-ground', action='store_true',
                      help='check the --side-ground replay against the recorded reaction slots')
    mode.add_argument('--check-expiry', action='store_true',
                      help='cross-check the isolated --authority profile against NX receipts')
    print(json.dumps(compare(**vars(parser.parse_args())), indent=2, allow_nan=False))
