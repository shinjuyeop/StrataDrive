"""Screen extended S01 flat-ground projection on recorded solo exposures only."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH, array, read_pixels
from evidence_io import json_rows, read_json

CAMERA_X = 2.9886322021484376
CAMERA_Y = -7.6293945e-8
CAMERA_HEIGHT = 1.3404590606689453 + .355
PITCH = math.radians(-5)


def samples(limit=80):
    """Extend the seven lateral rays without changing the metric gate's tolerances."""
    x = np.arange(2.5, limit)[:, None]
    y = np.array([-.575*2, -.575, 0, .575, .575*2, -1.39, 1.39])-CAMERA_Y
    c, s = math.cos(PITCH), math.sin(PITCH)
    axial = c*x - s*CAMERA_HEIGHT
    cols = np.floor(WIDTH/2-FOCAL*y/axial).astype(int)
    rows = np.floor(HEIGHT/2+FOCAL*(s*x+c*CAMERA_HEIGHT)/axial).astype(int)
    if (cols < 0).any() or (cols >= WIDTH).any() or (rows < 0).any() or (rows >= HEIGHT).any():
        raise ValueError('outside camera')
    return x, rows, cols


def clear_distance(image, grid):
    x, rows, cols = grid
    b, g, r = image[rows, cols, :3].astype(float).transpose(2, 0, 1)
    depth = (r+256*g+65536*b)*1000/16777215
    up = depth*(HEIGHT/2-rows-.5)/FOCAL
    c, s = math.cos(PITCH), math.sin(PITCH)
    forward, height = c*depth-s*up, CAMERA_HEIGHT+s*depth+c*up
    supported = (np.abs(height) <= .15) & (np.abs(forward-x) <= .35+.025*(x+CAMERA_X))
    valid = (supported[:, :5].sum(axis=1) >= 4) & supported[:, 5:].all(axis=1)
    return 2+int(np.cumprod(valid).sum())


def evaluate(trial):
    config = read_json(trial/'metric-config.json')
    if config['targets'] or config['profile']['id'] != 'm11-metric-world-v1':
        raise ValueError('require solo metric camera')
    path = trial/'metric-pairs.jsonl'
    grid = samples()
    tracking = read_json(trial.parent/'audit/results.json')['tracking']
    if not tracking['passed']:
        raise ValueError('require accepted S01')
    origin = tracking['motion_origin_ns']
    distances, steady = [], []
    previous = None
    for pair in json_rows(path):
        if ((previous is not None and pair['frame'] != previous+10) or pair['depth']['frame'] != pair['frame'] or
                pair['depth']['source_ns'] != pair['source_ns']):
            raise ValueError('unmatched exposure')
        previous = pair['frame']
        distances.append(clear_distance(array(read_pixels(trial, pair['depth'])), grid))
        if 18_340_000_000 <= pair['source_ns']-origin < 28_340_000_000:
            steady.append(distances[-1])
    if len(distances) != 450 or len(steady) != 100:
        raise ValueError('incomplete S01 series')
    return dict(pair_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), samples=len(distances),
                minimum_m=min(distances), median_m=float(np.median(distances)), maximum_m=max(distances),
                full_support={str(x):sum(d >= x for d in distances) for x in (25, 40, 50, 60, 69, 80)},
                plateau_samples=len(steady), plateau_minimum_m=min(steady),
                plateau_support={str(x):sum(d >= x for d in steady) for x in (25, 40, 50, 60, 69, 80)},
                distinct_pixel_rows=len(np.unique(grid[1])), longitudinal_cells=len(grid[0]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', type=Path, nargs='+')
    args = parser.parse_args()
    print(json.dumps([evaluate(p) for p in args.trials], indent=2, allow_nan=False))
