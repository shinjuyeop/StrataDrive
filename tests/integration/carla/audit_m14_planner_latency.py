"""Matched, offline Classical computation and independent gate durations.

Timing excludes input parsing, output transport, scheduling and CARLA. Both
replays must emit the same decisions and numeric traces for every release.
"""
import argparse
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess

import numpy as np


def checked_rows(inputs, stream, timings):
    samples = []
    reader = csv.DictReader(io.StringIO(timings.decode()))
    if reader.fieldnames != ['release_ns', 'inputs', 'candidate', 'reason', 'plan_ns', 'gate_ns']:
        raise ValueError('unexpected replay timing format')
    previous = -1
    for line, record, raw in zip(inputs.splitlines(), stream.splitlines(), reader, strict=True):
        release, flags = map(int, line.split(None, 2)[:2])
        result = json.loads(record)
        candidate = result['candidate']
        if release <= previous or (candidate is not None and
                                   (not isinstance(candidate, dict) or not candidate)):
            raise ValueError('unordered input or malformed candidate')
        previous = release
        if None in raw or None in raw.values():
            raise ValueError('malformed timing row')
        t = {k: int(v) for k, v in raw.items()}
        if ((release, flags, int(bool(result['candidate'])), result['reason']) !=
                (t['release_ns'], t['inputs'], t['candidate'], t['reason']) or
                result['release_ns'] != release or flags != 15 or t['plan_ns'] <= 0 or
                t['gate_ns'] < 0 or bool(t['gate_ns']) != bool(t['candidate'])):
            raise ValueError('release or duration mismatch')
        samples.append((t['plan_ns'], t['gate_ns'], t['plan_ns']+t['gate_ns']))
    if not samples:
        raise ValueError('empty plan log')
    return np.array(samples)/1000


def summarize(samples):
    return {key: dict(n=len(values), p50=float(np.median(values)),
                      p95=float(np.percentile(values, 95)), maximum=float(max(values)))
            for key, values in zip(('plan', 'gate', 'total'), samples.T, strict=True)}


def compare(route, inputs, speed, before, after):
    data = inputs.read_bytes()
    hashes, measures = set(), []
    for binary in (before, after, after, before):
        proc = subprocess.run([binary.resolve(), route, str(speed/3.6), '--timing'],
                              input=data, capture_output=True, check=True)
        hashes.add(sha256(proc.stdout).hexdigest())
        if len(hashes) != 1:
            raise ValueError('changed plan or admission output')
        measures.append(checked_rows(data, proc.stdout, proc.stderr))
    return dict(speed_kmh=speed, driving=False, order='ABBA', releases=len(measures[0]),
                route_sha256=sha256(route.read_bytes()).hexdigest(), input_sha256=sha256(data).hexdigest(),
                output_sha256=hashes.pop(), binaries=[sha256(p.read_bytes()).hexdigest() for p in (before, after)],
                before_us=summarize(np.concatenate([measures[0], measures[3]])),
                after_us=summarize(np.concatenate([measures[1], measures[2]])))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('route', type=Path)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('speed', type=int, choices=(20, 40, 60))
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    print(json.dumps(compare(**vars(parser.parse_args())), indent=2, allow_nan=False))
