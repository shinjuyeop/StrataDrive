"""Validate the single-tensor S01 transform against fixed CUDA resizers and saved detections."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path

from m12_1b_transport import PreviousWidth, restore_camera_box


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check(runtime, library, digest, fixed, fixed_digest, archive, folders, *, trend=False,
          mild=None, mild_digest=None, width=43):
    import numpy as np
    from m14_camera_views import detector_config
    from m12_1c_perception import ProfileDetector, CudaResize

    cfg = detector_config(runtime)
    prior = {}
    for row in map(json.loads, archive.read_bytes().splitlines()):
        key = row['run'], row['frame']
        require(key not in prior, 'duplicate exposure')
        prior[key] = row
    paths = {(p.parent.name, int(p.name.split('-')[0])): p
             for folder in folders for p in folder.glob('*/*-rgb.bgra')}
    require(prior and paths.keys() == prior.keys(), 'missing window or extra frame')
    require((mild is None) == (mild_digest is None), 'supply both mild library and hash')
    wide = 'mild' if mild else 'plain'
    counts = dict(native=0, switches=0, runs=0)
    counts[wide] = 0
    if trend:
        counts['predictions'] = 0
    with ExitStack() as stack:
        references = {}
        wide_source = (wide, mild, mild_digest) if mild else (wide, cfg.library, cfg.library_sha256)
        for name, source, sha in [wide_source, ('native', fixed, fixed_digest)]:
            references[name] = CudaResize(source, sha, dimensions=(960, 576, 640))
            stack.callback(references[name].close)
        cfg.library, cfg.library_sha256, cfg.cuda_graph = library, digest, True
        worker = ProfileDetector(cfg, stack)
        pointer = previous_run = previous_frame = None
        for key in sorted(prior):
            run, frame = key
            if run != previous_run or (mild and frame - previous_frame not in (6, 7)):
                selector = PreviousWidth(worker.resize)
                require(selector.select(worker.resize.handle, 2) != 0, 'invalid transform accepted')
                expected = 'native'
                last_score = None
                counts['runs'] += 1
                previous_run = run
            previous_frame = frame
            raw = paths[key].read_bytes()
            row = prior[key]
            require(hashlib.sha256(raw).hexdigest() == row['sha'], 'image hash mismatch')
            require(np.array_equal(worker.resize.resize(raw), references[expected].resize(raw)),
                    f'pixel mismatch {key}')
            detections, _ = worker.infer(raw)
            if pointer is None:
                pointer = worker.image_ptr
            require(pointer and pointer == worker.image_ptr, 'CUDA graph input changed')
            step, boxes = selector.finish(detections)
            require(step == {'plain': 1., 'mild': .5, 'native': .375}[expected], 'wrong inverse transform')
            require(len(detections) == len(row[expected]) and all(
                lab == ref[0] and score == ref[1] and list(box) == ref[2]
                for (lab, score, box), ref in zip(detections, row[expected], strict=True)),
                f'detector drift {key}')
            def restore(box):
                if expected == 'mild':
                    from math import radians, tan
                    center = 288 - 480 * tan(radians(5))
                    def inverse(x, length, pivot):
                        offset = x - pivot
                        edge = pivot if offset < 0 else length - pivot
                        return pivot + offset * (.5 + .5 * (offset / edge)**2)
                    return [inverse(x, 576, center) if i % 2 else inverse(x, 960, 480)
                            for i, x in enumerate(box)]
                return box if expected == 'plain' else restore_camera_box(box)

            restored = [[c, s, restore(b)] for c, s, b in row[expected]]
            require(boxes == restored, 'box mismatch')
            counts[expected] += 1
            cars = [b for c, s, b in restored if c == 2 and s >= .60]
            next_view = wide if len(cars) == 1 and cars[0][2] - cars[0][0] >= width else 'native'
            if trend:
                scores = [s for c, s, _ in restored if c == 2 and s >= .60]
                current = scores[0] if expected == wide and len(scores) == 1 else None
                if current is not None and last_score is not None and current - last_score < .60 - current:
                    next_view = 'native'
                    counts['predictions'] += 1
                last_score = current
            counts['switches'] += int(next_view != expected)
            expected = next_view
    require(all(counts.values()), 'incomplete transformation coverage')
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('runtime', 'library', 'digest', 'fixed', 'fixed_digest', 'archive'):
        parser.add_argument(name, type=str if 'digest' in name else Path)
    parser.add_argument('--trend', action='store_true')
    parser.add_argument('--mild', type=Path)
    parser.add_argument('--mild-digest')
    parser.add_argument('--width', type=int, default=43, choices=(39, 43))
    parser.add_argument('folders', type=Path, nargs='+')
    print(json.dumps(check(**vars(parser.parse_args())), sort_keys=True))
