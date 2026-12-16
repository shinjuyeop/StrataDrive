"""Cross-check the 120 m observation probe on recorded, synchronous 2K pairs."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from audit_m11_metric_world import array, native_replay, read_pixels
from evidence_io import json_rows, read_json
from m14_long_range import CAMERA_X, first_raised_cell, projection


def compare(trial, native, output):
    output.mkdir()
    result = output/'scenes.jsonl'
    meta = read_json(trial/'metric-config.json')
    pairs = list(json_rows(trial/'metric-pairs.jsonl'))
    if not pairs or any('missing_or_misaligned' in pair for pair in pairs):
        raise ValueError('complete camera pairs required')
    native_replay(trial, pairs, meta, native, result, probe120=True)
    measured = np.loadtxt(result.with_suffix('.timing'), ndmin=1)
    if len(measured) != len(pairs) or not np.all(measured > 0):
        raise ValueError('incomplete native timing')
    missing, unsupported, detected, full = [], [], [], []
    for pair, event in zip(pairs, json_rows(result), strict=True):
        frame = pair['frame']
        if not event['accepted']:
            missing.append(frame)
            continue
        c = event['corridor']
        if frame != event['frame'] or c['total_cells'] != 118*9 or c['far_limit_m'] != CAMERA_X+120:
            raise ValueError(f'wrong geometry or frame at {frame}')
        image = array(read_pixels(trial, pair['depth']))
        fit = projection(image, horizon=120)
        if fit is None:
            unsupported.append(frame)
            if c['ground_cells'] or c['clear_to_m'] != c['blind_to_m']:
                raise ValueError(f'invalid road plane used at {frame}')
            continue
        cell = first_raised_cell(image, fit, horizon=120)
        end = min(fit['contiguous'], cell if cell is not None else 118)
        expected = None if cell is None else c['blind_to_m'] + cell
        if (fit['supported'] != c['ground_cells'] or expected != c['first_obstacle_m'] or
                not math.isclose(c['clear_to_m'], c['blind_to_m']+end, rel_tol=0., abs_tol=1e-8)):
            raise ValueError(f'depth audit mismatch at {frame}, {fit}, {cell}, {c}')
        if expected is not None:
            detected.append([frame, expected-CAMERA_X])
        if end == 118:
            full.append(frame)
    return dict(case=meta['case'], pairs=len(pairs), unsupported=unsupported, missing=missing,
                full_range=len(full), first_obstacle=detected, driving=False,
                native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),
                scene_sha256=hashlib.sha256(result.read_bytes()).hexdigest(),
                processing_ms_p50_p95_max=(np.percentile(measured, [50, 95, 100])/1e6).tolist())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('trial', 'native', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.trial, args.native, args.output), indent=2, allow_nan=False))
