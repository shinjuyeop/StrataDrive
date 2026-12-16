"""Compare full native metric outputs before measuring the far scan.

Only the CPU world-model ingestion is timed. The replay never drives a vehicle.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from audit_m11_metric_world import native_replay
from evidence_io import json_rows, read_json


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize(paths, frames, horizon):
    """Require identical complete scenes, including the initial rejected pairs."""
    if len(paths) not in (2, 4) or not frames or len(set(frames)) != len(frames):
        raise ValueError('expected A/B or A/B/B/A with unique frames')
    hashes = {digest(path) for path in paths}
    if len(hashes) != 1:
        raise ValueError('replay output differs')
    rows = list(json_rows(paths[0]))
    accepted = [r for r in rows if r['accepted']]
    if (len(rows) != len(frames) or not accepted or
            any(r['accepted'] and (r['frame'] != frame or
                r['corridor']['total_cells'] != 9*(horizon-2))
                for frame, r in zip(frames, rows))):
        raise ValueError('missing or mismatched observations')

    def measured(path):
        times = np.loadtxt(path.with_suffix('.timing'), ndmin=1)
        if times.shape != (len(rows),) or not (np.isfinite(times) & (times > 0)).all():
            raise ValueError('invalid timing coverage')
        return times/1e6

    def stats(ms):
        median, p95 = np.percentile(ms, [50, 95])
        return dict(n=len(ms), p50=float(median), p95=float(p95), maximum=float(ms.max()))

    series = [measured(p) for p in paths]
    order = 'ABBA' if len(series) == 4 else 'AB'
    pooled = {letter: stats(np.concatenate([t for label, t in zip(order, series) if label == letter]))
              for letter in 'AB'}
    return dict(order=order, pairs=len(rows), accepted=len(accepted), horizon_m=horizon,
                obstacles=sum(r['corridor']['first_obstacle_m'] is not None for r in accepted),
                scene_sha256=hashes.pop(), timing_sha256=[digest(p.with_suffix('.timing')) for p in paths],
                ingest_ms=pooled, runs_ms=list(map(stats, series)))


def compare(trial, before, after, output, count, twice):
    config = read_json(trial/'metric-config.json')
    mission = config['classical']['name']
    if mission in ('flat-60', 'flat-60-command-loss', 'flat-60-car', 'flat-60-braking'):
        horizon = 120
    elif mission in ('s01-40', 's01-40-command-loss', 's01-40-car', 's01-40-braking'):
        horizon = 80
    else:
        raise ValueError('expected a long straight-road camera log')
    pairs = list(json_rows(trial/'metric-pairs.jsonl'))
    if not 0 < count <= len(pairs) or any('missing_or_misaligned' in p for p in pairs[:count]):
        raise ValueError('missing input pairs')
    pairs = pairs[:count]
    output.mkdir()
    paths = []
    for i, executable in enumerate((before, after, after, before) if twice else (before, after)):
        path = output/f'pass-{i}.jsonl'
        native_replay(trial, pairs, config, executable, path, probe120=horizon == 120, long80=horizon == 80)
        paths.append(path)
    return dict(case=mission, driving=False, binaries=[digest(before), digest(after)],
                **summarize(paths, [p['frame'] for p in pairs], horizon))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('trial', 'before', 'after', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--pairs', type=int, default=800)
    parser.add_argument('--abba', action='store_true')
    args = parser.parse_args()
    report = compare(args.trial, args.before, args.after, args.output, args.pairs, args.abba)
    print(json.dumps(report, indent=2, allow_nan=False))
