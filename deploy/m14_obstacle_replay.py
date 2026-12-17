"""Join archived RGB detections to S01 depth, then replay Classical in isolation."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import time


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open('x') as output:
        print(json.dumps(value, allow_nan=False, indent=2), file=output)


def releases(lines, start, decision):
    """Keep the actual stop decision, which can coincide with the request."""
    by_frame = {}
    previous = None
    for line in lines:
        fields = line.split()
        stamp = int(fields[0])
        if start <= stamp <= decision:
            require(fields[1] == '15' and len(fields) == 115 + int(fields[114])*24,
                    'incomplete Classical input')
            number = int(fields[4])
            require(number not in by_frame and (previous is None or stamp-previous == 50_000_000),
                    'nonconsecutive plans')
            by_frame[number] = fields
            previous = stamp
    require(previous == decision and int(next(iter(by_frame.values()))[0])-start < 50_000_000,
            'incomplete decision window')
    return by_frame


def stage(metric, audit, images, view, dest):
    import numpy as np
    from audit_m11_metric_world import DOMAIN, native_input, pair_fields, json_rows, read_pixels, array
    from deploy.m14_camera_sequence import window
    from deploy.m14_camera_views import MODEL, RESIZE

    trial = audit.parent/'trial'
    results = read(audit/'results.json')
    case = results['case']
    require(results['passed'] and case in ('s01-20-car', 's01-20-crossing', 's01-20-braking',
                                          's01-40-car', 's01-40-braking'),
            'expected validated S01 interaction')
    horizon = case.startswith('s01-40-')
    camera = '--horizon2k-s01' if horizon else '--nano960-s01'
    profile = 'M14-2' if horizon else 'M14-1'
    decision = results['obstacle']['events']['decision']
    stop = results['tracking']['requested_stop_ns']
    batch = read(images)
    require(batch['model'] == MODEL and batch['library'] == RESIZE, 'unexpected detector')
    rows = [r for r in batch['rows'] if r['case'] == case]
    observations = window(json_rows(trial/'metric-pairs.jsonl'), stop)
    pending = {}
    for row, entry in zip(rows, observations, strict=True):
        require((entry['frame'], entry['source_ns'], entry['barrier_source_ns'], entry['rgb']['sha256'], stop)
                == (row['frame'], row['source_ns'], row['barrier_ns'], row['sha256'], row['stop_ns']),
                'wrong camera observation')
        boxes = row[view]['detections']
        if not horizon:
            boxes = [dict(d, box=[x*3/8 for x in d['box']]) for d in boxes]
        pending[entry['barrier_frame']] = dict(entry, revision=3 if horizon else 2, completed_wall_ns=entry['state_wall_ns'],
                                              detections=boxes)
    require(len(rows) == 30 and rows[-1]['frame'] == decision['frame'], 'wrong stop exposure')
    source = audit/'classical-replay-input.txt'
    with source.open() as stream:
        plans = releases(stream, rows[0]['barrier_ns'], decision['release_ns'])
    cfg = read(trial/'metric-config.json')
    loc = read(trial/'localization-config.json')
    cfg['model_sha256'] = MODEL
    require((cfg['episode'], cfg['ego']) == (loc['world_id'], loc['ego_id']), 'wrong episode')
    x = ((np.arange(960)+.5)*8/3).astype(int)
    y = ((np.arange(576)+.5)*8/3).astype(int)
    events, inputs = [], []
    with subprocess.Popen([metric.resolve(), camera], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def receive(request):
            proc.stdin.write(request)
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        for i, sample in enumerate(json_rows(trial/'localization-sensors.jsonl')):
            if not i:
                init = ['INIT', 42, DOMAIN, sample['source_ns'], 1, cfg['wall_enable_ns'], cfg['episode'],
                        cfg['ego'], cfg['sensors']['rgb']['id'], cfg['sensors']['depth']['id'],
                        loc['initial_yaw_rad'], loc['profile']['gnss']['rear_lever_x_m']]
                proc.stdin.write((' '.join(map(str, init))+'\n').encode())
            proc.stdin.write((native_input(sample, 42, DOMAIN, replay=True)+'\n').encode())
            n = sample['frame']
            if n in pending:
                entry = pending.pop(n)
                require(entry['barrier_source_ns'] == sample['source_ns'], 'wrong barrier')
                depth = read_pixels(trial, entry['depth'])
                if not horizon:
                    depth = array(depth)[y[:, None], x, :].tobytes()
                event = receive(pair_fields(entry, cfg) + depth + b'\n')
                events.append(event)
            if n in plans:
                fields = plans.pop(n)
                plan = receive(('PLAN '+fields[0]+'\n').encode())
                require(plan['release_ns'] == int(fields[0]) and plan['pose']['stamp'] == list(map(int, fields[2:6])),
                        'pose mismatch')
                if plan['scene']:
                    require(plan['scene']['stamp'] == list(map(int, fields[91:95])), 'unexpected scene')
                plan['force'] = [int(a) if j < 4 or j == 8 else float(a) for j, a in enumerate(fields[82:91])]
                inputs.append(plan)
            if not plans and not pending:
                break
        proc.stdin.close()
        require(not proc.wait() and not plans and not pending, 'incomplete geometry replay')
    dest.mkdir(parents=True)
    route = (trial/'route.txt').read_text().splitlines()
    require(route[0] == 'PROFILE '+profile+'-S01-'+case.split('-')[-1].upper(), 'unexpected route')
    (dest/'route').write_text('PROFILE '+profile+'-S01-WALL\n'+'\n'.join(route[1:])+'\n')
    save(dest/'inputs.json', inputs)
    save(dest/'events.json', events)
    save(dest/'source.json', dict(case=case, view=view, images_sha256=digest(images),
                                  original_sha256=digest(source), route_sha256=digest(dest/'route'),
                                  inputs_sha256=digest(dest/'inputs.json'), events_sha256=digest(dest/'events.json'),
                                  decision=decision, stop_ns=stop, pairs=len(events),
                                  accepted=sum(e['accepted'] for e in events),
                                  reasons=Counter(e['reason'] for e in events)))


def translate(row, delta):
    """Change the time origin once per trial. Keep physical age and expiry intervals."""
    row['release_ns'] += delta
    for pose in (row['pose'], row['capture_pose']):
        if pose:
            pose['stamp'][3] += delta
            pose['sources'] = [t+delta for t in pose['sources']]
    force = row['force']
    require(force[1] == force[2], 'expected source-stamped force sequence')
    for i in (1, 2, 3):
        force[i] += delta
    scene = row['scene']
    if scene:
        scene['stamp'][3] += delta
        for i in (0, 1):
            scene['times'][i] += delta
        for track in scene['tracks']:
            for i in (2, 3):
                track['identity'][i] += delta


def checked_source(source):
    meta = read(source/'source.json')
    for name, key in [('inputs.json', 'inputs'), ('events.json', 'events'), ('route', 'route')]:
        require(digest(source/name) == meta[key+'_sha256'], 'changed replay data')
    rows = read(source/'inputs.json')
    require(rows[-1]['release_ns'] == meta['decision']['release_ns'], 'missing stop release')
    return meta, rows


def play(executable, manifest, source, output):
    from audit_m11_classical import replay_input

    meta, rows = checked_source(source)
    speed = int(meta['case'].split('-')[1])
    env = dict(os.environ, STRATADRIVE_REPLAY_PROFILE_FOLLOWING="1", STRATADRIVE_LIVE_PLAN_SLOT="1",
               STRATADRIVE_M13_WALL_ACTIVE="classical", STRATADRIVE_M13_EARLY_REFERENCE="1")
    evidence = []
    with subprocess.Popen([executable.resolve(), source/'route', str(speed/3.6), manifest, 'nominal'],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) as proc:
        def submit(line):
            proc.stdin.write(line+'\n')
            proc.stdin.flush()
            answer = json.loads(proc.stdout.readline())
            if answer.get('dispatch'):
                early, answer = answer, json.loads(proc.stdout.readline())
                require(answer['active_reference'] == early['active_reference'], 'dispatch mismatch')
            return answer

        submit('1 0 0')  # Startup only, before the first measured release.
        delta = time.monotonic_ns()+100_000_000-rows[0]['release_ns']
        for row in rows:
            translate(row, delta)
            payload = replay_input(row)+' 0'
            slot = row['release_ns']
            pause = slot-time.monotonic_ns()
            if pause > 0:
                time.sleep(pause/1e9)
            answer = submit(payload)
            require(answer['release_ns'] == slot and answer['scheduled_ns'] == slot+10_000_000
                    and slot <= answer['classical_input_ns'] <= answer['decision_ns'], 'wrong decision time')
            audit = answer['classical_audit']
            reference = answer.get('active_reference')
            stop = bool(answer.get('active_stop'))
            if reference or stop:
                require(not (reference and stop) and answer['replay_selection'][0] == 1 and
                        answer['decision_ns'] <= answer['scheduled_ns'] and
                        bool(audit['candidate']['normal_stop']) == stop, 'invalid Classical decision')
            evidence.append(answer)
        proc.stdin.close()
        require(not proc.wait(), 'native replay failed')
    save(output, dict(source_sha256=digest(source/'source.json'), delta_ns=delta, results=evidence))


def inspect(folder):
    meta, original = checked_source(folder)
    observed, measurements, hashes = [], {}, {}
    for device in ('host', 'nx'):
        path = folder/(device+'.json')
        hist = read(path)
        hashes[device] = digest(path)
        require(hist['source_sha256'] == digest(folder/'source.json'), 'wrong replay source')
        states, delays = [], []
        for row, result in zip(original, hist['results'], strict=True):
            release = row['release_ns']+hist['delta_ns']
            require(result['release_ns'] == release and result['scheduled_ns'] == release+10_000_000
                    and release <= result['classical_input_ns'] <= result['decision_ns'], 'wrong slot')
            elapsed = result['decision_ns']-release
            delays.append(elapsed)
            audit = result['classical_audit']
            require(audit['pose']['stamp'][2] == row['pose']['stamp'][2] and
                    audit['scene']['stamp'][2] == row['scene']['stamp'][2], 'wrong pose or scene')
            ref, stop = result.get('active_reference'), result.get('active_stop', False)
            if ref or stop:
                require(not (ref and stop) and elapsed <= 10_000_000 and result['replay_selection'][0] == 1
                        and bool(audit['candidate']['normal_stop']) == stop, 'unverified authorization')
                if ref:
                    require(ref[3] == release and ref[5] == result['decision_ns'] and ref[7] == 0
                            and ref[1] == row['pose']['stamp'][2] and ref[8] == audit['scene']['stamp'][3]
                            and ref[4] <= ref[9] == audit['scene']['times'][1], 'bad reference')
            states.append(('stop' if stop else 'drive' if ref else 'withheld', audit['reason'],
                           result['replay_selection']))
        observed.append(states)
        measurements[device] = delays
    require(observed[0] == observed[1], 'selection diverged')
    states = observed[0]
    statuses = [v[0] for v in states]
    canonical = original[-1]['scene']
    summary = dict(case=meta['case'], view=meta['view'], releases=len(states), states=Counter(statuses),
                   exact_stop=statuses == ['drive']*(len(states)-1)+['stop'],
                   coverage_refusals=sum(reason == 6 for _, reason, _ in states),
                   decision_frame=meta['decision']['frame'], decision_ns=meta['decision']['release_ns'],
                   final_classes=[item['class'] for item in canonical['tracks']],
                   input_sha256=meta['inputs_sha256'], rgb_results_sha256=meta['images_sha256'],
                   output_sha256=hashes)
    return summary, measurements


def summarize(groups):
    report = {}
    for label, group in groups.items():
        trials = {}
        pooled = dict(host=[], nx=[])
        for folder in sorted(group.iterdir()):
            trial, clocks = inspect(folder)
            trials[folder.name] = trial
            for device, times in clocks.items():
                pooled[device].extend(times)
        expected = {'s01-20-car': 2, 's01-20-crossing': 2, 's01-20-braking': 2} if label == 'twenty' else {
            's01-40-car': 1, 's01-40-braking': 1}
        for method in ('uniform', 'double'):
            cases = [t for t in trials.values() if t['view'] == method]
            require(Counter(t['case'] for t in cases) == expected and
                    len({t['input_sha256'] for t in cases}) == len(cases), 'incomplete or repeated trial')
        timing = {device: dict(samples=len(t), p95_ms=sorted(t)[math.ceil(len(t)*.95)-1]/1e6,
                               max_ms=max(t)/1e6, late=sum(x > 10_000_000 for x in t))
                  for device, t in pooled.items()}
        report[label] = dict(timing=timing, trials=trials)
    before = report['forty']['trials']
    after = report['closing']['trials']
    require(before.keys() == after.keys() and all(before[k]['input_sha256'] == after[k]['input_sha256']
                                                 for k in before), 'different before and after inputs')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    build = sub.add_parser('stage')
    build.add_argument('metric', type=Path)
    build.add_argument('audit', type=Path)
    build.add_argument('images', type=Path)
    build.add_argument('view', choices=('uniform', 'double'))
    build.add_argument('dest', type=Path)
    worker = sub.add_parser('play')
    worker.add_argument('executable', type=Path)
    worker.add_argument('manifest', type=Path)
    worker.add_argument('inputs', nargs='+', type=Path)
    worker.add_argument('--label', choices=('host', 'nx'), required=True)
    report = sub.add_parser('summary')
    for name in ('twenty', 'forty', 'closing'):
        report.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.action == 'stage':
        stage(args.metric, args.audit, args.images, args.view, args.dest)
    elif args.action == 'summary':
        value = summarize(dict(twenty=args.twenty, forty=args.forty, closing=args.closing))
        print(json.dumps(value, allow_nan=False, indent=2))
    else:
        for folder in args.inputs:
            play(args.executable, args.manifest, folder, folder/(args.label+'.json'))
            print(folder, flush=True)
