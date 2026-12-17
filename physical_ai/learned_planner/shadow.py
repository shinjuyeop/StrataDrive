"""Audit native shadow trace and rerun the same release boundary under faults."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from audit_m11_classical import Route, replay_input
from evidence_io import json_rows, read_json

from .dataset import History, SHAPES, features, sha256

# Numeric order follows LearnedStatus in central/planning/learned_planner.hpp.
STATUSES = ('warmup','input','identity','expired','timeout','unavailable','shape','numeric',
            'exception','gate_rejected','accepted','sampled')
REASONS = ('none','input','identity','deadline','route','force','coverage','clearance','shape','dynamics')


def dispositions(rows):
    counts = Counter()
    for row in rows:
        code = row.get('status')
        if type(code) is not int or not 0 <= code < len(STATUSES):
            raise ValueError(f'invalid learned status: {code!r}')
        counts[STATUSES[code]] += 1
    # Interleaved Sampled slots only append history and never request inference.
    return counts, len(rows) - counts['warmup'] - counts['sampled']


def original(trial):
    route = Route(trial/'route.txt')
    trace = list(json_rows(trial/'trace.jsonl'))
    source = {row['source_ns']: row['imu'] for row in json_rows(trial/'localization-sensors.jsonl')
              if row.get('imu')}
    releases = {row['native']['classical']['release_ns']: row['native']['classical']
                for row in trace if row['native'].get('classical')}
    return route, trace, source, releases


def timing(wall):
    if not wall:
        return {}
    return dict(median=float(np.median(wall))/1e6, p95=float(np.quantile(wall,.95))/1e6,
                maximum=max(wall)/1e6)


def audit(trial, model, binary=None):
    from .parity import cpu_session, vector

    route, trace, sensors, releases = original(trial)
    case = read_json(trial/'metric-config.json')['case']
    if binary:
        rows = offline(trial, binary, model/'native.manifest', 'nominal', sensors, releases)
    else:
        rows = [row['native']['learned_shadow'] for row in trace if row['native'].get('learned_shadow')]
    if not rows:
        raise ValueError(f'no native results for {trial}')
    row_index = {row['release_ns']: row for row in rows}
    if len(row_index) != len(rows) or not row_index.keys() <= releases.keys():
        raise ValueError('duplicate or unmatched shadow release')
    status, denominator = dispositions(rows)
    session = cpu_session(model/'planner.onnx')
    history = History()
    gates, samples = Counter(), []
    input_max = output_max = 0.
    checked_rows = checked_outputs = 0
    imu = {ns: row['acceleration_ue_mps2'][0] for ns, row in sensors.items()}
    for release in releases.values():
        row = features(release, route, imu)
        window = history.append(release,row)
        record = row_index.get(release['release_ns'])
        if record is None:
            continue
        if record['status']==9:
            gates[REASONS[record['gate_reason']]] += 1
        if row and record.get('row'):
            for key, shape in SHAPES.items():
                left = np.asarray(row[key], np.float32)
                right = np.asarray(record['row'][key], np.float32).reshape(shape[1:])
                input_max = max(input_max, float(np.max(np.abs(left-right))))
            checked_rows += 1
        if 'raw' not in record:
            continue
        if window is None:
            raise ValueError('native ran inference with incomplete or different history')
        expected = vector(session.run(None, {key: value[None] for key,value in window.items()}))
        raw = np.asarray(record['raw'], dtype=np.float32)
        output_max = max(output_max,float(np.max(np.abs(expected-raw))))
        checked_outputs += 1
        source = release['scene']['stamp'][3]
        if (record['release_ns']+10_000_000 != record['scheduled_ns'] or
                record['scheduled_ns']!=record['admission_ns'] or
                record['expires_ns']!=min(record['release_ns']+80_000_000, source+200_000_000) or
                record['expires_ns']<=record['admission_ns'] or record['scene_source_ns']!=source):
            raise ValueError('shadow lineage or timing differs')
        reference = release['candidate']
        if reference:
            trajectory = raw[:84].reshape(21,4)
            error = np.linalg.norm(trajectory[1:, :2]-np.asarray(reference['trajectory'])[1:,:2],axis=1)
            samples.append(dict(release_ns=record['release_ns'], gate_reason=REASONS[record['gate_reason']],
                ade_m=float(error.mean()), fde_m=float(error[-1]), learned=trajectory.tolist(),
                teacher=reference['trajectory'], learned_risk=float(raw[85]), classical_risk=reference['risk'],
                target_error_mps=float(abs(raw[84]-reference['target_mps']))))
    if input_max>1e-4 or output_max>1e-4 or not checked_rows or not checked_outputs:
        raise ValueError(f'causal feature and model output differences: input {input_max}, output {output_max}')
    authorities = {row['candidate']['sequence'] for row in releases.values()
                   if row['candidate'] and row['reason']==0}
    controller = [row['native']['classical_control'][0] for row in trace
                  if row['native'].get('classical_control', [0])[0]]
    if any(authority not in authorities for authority in controller):
        raise ValueError('controller lineage outside classical releases')
    accepted = status['accepted']
    discarded = [row['native']['learned_discarded_completion'] for row in trace
                 if row['native'].get('learned_discarded_completion')]
    return dict(case=case, source=str(trial), discarded_after_cutoff=discarded, mode='recorded-source-replay' if binary else 'actual-carla',
                release_count=len(releases), shadow_release_count=len(rows), dispositions=dict(status),
                gate_reasons=dict(gates), acceptance=accepted/denominator if denominator else None,
                gate_acceptance=accepted/(accepted+status['gate_rejected'])
                    if accepted+status['gate_rejected'] else None, eligible=denominator,
                wall_ms=timing([row['wall_ns'] for row in rows if row['wall_ns']]),
                classical_controller_ticks=len(controller), native_input_rows=checked_rows,
                native_output_rows=checked_outputs, feature_max_abs=input_max, output_max_abs=output_max,
                head_examples=samples[:3], failures=sorted(samples,key=lambda row: row['fde_m'],reverse=True)[:5])


def replay_lines(sources, releases):
    lines = []
    for release in releases.values():
        pose = release['pose']
        imu = sources.get(pose['sources'][0]) if pose else None
        if imu:
            values = [1,*pose['stamp'][:2],imu['frame'],pose['sources'][0],imu['acceleration_ue_mps2'][0]]
        else:
            values = [0]
        lines.append(replay_input(release)+' '+' '.join(map(str,values)))
    return '\n'.join(lines)+'\n'


def offline(trial, binary, manifest, fault, sources, releases):
    cap = read_json(trial/'metric-config.json')['classical']['speed_cap_mps']
    argv = [str(binary.resolve()), str(trial/'route.txt'), str(cap), str(manifest), fault]
    run = subprocess.run(argv, input=replay_lines(sources, releases), text=True, capture_output=True, check=True)
    return [json.loads(line) for line in run.stdout.splitlines()]


def inject(trial, binary, run):
    _, _, sources, releases = original(trial)
    cases = dict(timeout=('timeout','timeout'), late_admission=('late','expired'), stale_scene=('stale','expired'),
                 wrong_epoch=('epoch','identity'), wrong_clock=('clock','identity'))
    results = {}
    for case,(mode,expected) in cases.items():
        rows = offline(trial,binary,run/'native.manifest',mode,sources,releases)
        status, _ = dispositions(rows)
        if not status[expected] or status['accepted'] or status['warmup']!=11:
            raise ValueError(f'{case} did not reject: {status}')
        results[case] = dict(status)
    with tempfile.TemporaryDirectory(prefix='m11-unavailable-') as directory:
        rows = offline(trial,binary,Path(directory)/'missing.manifest','nominal',sources,releases)
        status, _ = dispositions(rows)
        if not status['unavailable'] or status['accepted'] or status['warmup']!=11:
            raise ValueError('missing artifact was accepted')
        results['missing_model_worker'] = dict(status)
    return results


def main():
    from .train import write

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('trials',type=Path,nargs='+')
    parser.add_argument('--replay',type=Path)
    parser.add_argument('--fault-replay',type=Path)
    args = parser.parse_args()
    reports = [audit(path,args.run,args.replay) for path in args.trials]
    faults = inject(args.trials[0],args.fault_replay,args.run) if args.fault_replay else {}
    write(args.output,dict(runs=reports, faults=faults, model_sha256=sha256(args.run/'planner.onnx')))
    for report in reports:
        print(json.dumps({k:v for k,v in report.items() if k not in ('head_examples','failures')}),flush=True)
    if faults:
        print(json.dumps(faults), flush=True)


if __name__=='__main__':
    main()
