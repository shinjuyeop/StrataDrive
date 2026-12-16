"""Replay the native S01 depth handoff at 100 Hz without running a vehicle.

Extract on the Host from a verified functional trial. Copy the sample to
the control machine, where no camera or CARLA installation is needed.
"""
import argparse
from contextlib import ExitStack
import fcntl
import gzip
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import numpy as np

PERIOD_NS = 10_000_000
SIZE = 2560 * 1536 * 4
SAMPLES = 640


def extract(trial, dest):
    from evidence_io import json_rows, read_json
    from m11_localization import native_profile, native_input
    from m11_metric_camera import pair_fields
    from m7_1p_bridge import DOMAIN

    metric = read_json(trial / 'metric-config.json')
    loc = read_json(trial / 'localization-config.json')
    pairs = {r['barrier_frame']: r for r in json_rows(trial / 'metric-pairs.jsonl')}
    config = dict(init=(f"METRIC_INIT {metric['episode']} {metric['ego']} {metric['sensors']['rgb']['id']} "
                        f"{metric['sensors']['depth']['id']} {metric['wall_enable_ns']}\n"),
                  actor=metric['ego'], limit=metric['classical']['speed_cap_mps'],
                  profile=native_profile(loc), ticks=metric['classical']['ticks'])
    dest.mkdir()
    (dest / 'depth').mkdir()
    (dest / 'config.json').write_text(json.dumps(config))
    shutil.copyfile(trial / 'route.txt', dest / 'route.txt')
    rows = zip(json_rows(trial / 'trace.jsonl'), json_rows(trial / 'localization-sensors.jsonl'))
    with gzip.open(dest / 'lines.gz', 'wt', compresslevel=3) as out:
        for i, (row, fix) in enumerate(islice(rows, SAMPLES)):
            line = row['work_input'] + '\n' if row.get('work_input') else ''
            line += native_input(fix, 42, DOMAIN) + '\n'
            pair = pairs.get(row['frame'])
            digest = None
            if pair and not row.get('metric_pair_omitted'):
                line += pair_fields(pair, metric).decode()
                path = (trial / pair['depth']['path']).resolve()
                if path.parent != trial.resolve() / 'depth' or path.suffix != '.gz':
                    raise ValueError('expected compressed depth in the trial directory')
                shutil.copyfile(path, dest / 'depth' / f'{i}.gz')
                digest = pair['depth']['sha256']
            line += row['native_input'] + '\n'
            out.write(json.dumps([line, digest, row['native']['admission']]) + '\n')
    load_samples(dest)


def load_samples(root):
    samples = []
    with gzip.open(root / 'lines.gz', 'rt') as rows:
        for i, row in enumerate(rows):
            line, digest, expected = json.loads(row)
            image = None
            if digest:
                with gzip.open(root / 'depth' / f'{i}.gz', 'rb') as stream:
                    image = stream.read(SIZE + 1)
                if len(image) != SIZE or hashlib.sha256(image).hexdigest() != digest:
                    raise ValueError(f'invalid depth at sample {i}')
            samples.append((line.encode(), image, expected))
    if len(samples) != SAMPLES or sum(image is not None for _, image, _ in samples) != SAMPLES // 10:
        raise ValueError('expected the first 640 inputs and 64 exposures')
    return samples


def command(root, config, binary, depth):
    return [str(binary), '--native-solver-work', '1', '42', '7', str(config['actor']),
            '--sim-horizon-ms', str(config['ticks'] * 10), '--route', str(root / 'route.txt'),
            '--speed-profile', config['profile'], '--classical',
            f"{config['limit']} 1 {json.dumps(str(depth))} 1"]


def invalid_descriptors(root, config, binary):
    flags = os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING
    seals = fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL
    cases = [(SIZE, False, True), (SIZE, True, False), (SIZE - 1, True, True), (SIZE + 1, True, True)]
    for size, sealed, readonly in cases:
        with ExitStack() as stack:
            stream = stack.enter_context(os.fdopen(os.memfd_create('invalid-depth', flags), 'wb'))
            stream.truncate(size)
            fd = stream.fileno()
            if sealed:
                fcntl.fcntl(fd, fcntl.F_ADD_SEALS, seals)
            if readonly:
                fd = stack.enter_context(open(f'/proc/self/fd/{fd}', 'rb')).fileno()
            test = subprocess.run(command(root, config, binary, f'/proc/self/fd/{fd}'),
                                  input=b'', pass_fds=(fd,), capture_output=True, timeout=5)
            if (test.returncode != 1 or b'metric depth fd' not in test.stderr or
                    json.loads(test.stdout) != dict(status='FAIL', driving=False, next_frame=None)):
                raise ValueError(f'expected descriptor rejection for {size}, {sealed}, {readonly}')
    return len(cases)


def replay(root, config, samples, binary, mode, temp):
    from control import depth_channel, write_depth

    with ExitStack() as stack:
        depth = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=temp))) / 'depth.bgra'
        writer, source, passed = stack.enter_context(depth_channel(depth, mapped=mode == 'mapped'))
        proc = stack.enter_context(subprocess.Popen(command(root, config, binary, source), pass_fds=passed,
                                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE))
        proc.stdin.write(config['init'].encode())
        rows = []
        digest = hashlib.sha256()
        origin = time.monotonic_ns()
        for i, (line, image, expected) in enumerate(samples):
            due = origin + PERIOD_NS * i
            remaining = due - time.monotonic_ns()
            if remaining > 0:
                time.sleep(remaining * 1e-9)
            start = time.monotonic_ns()
            if image:
                if mode == 'truncate':
                    depth.write_bytes(image)
                else:
                    write_depth(writer, image)
            ready = time.monotonic_ns()
            proc.stdin.write(line)
            proc.stdin.flush()
            reply = proc.stdout.readline()
            end = time.monotonic_ns()
            if json.loads(reply)['admission'] != expected:
                raise ValueError(f'physical admission differs at sample {i}')
            digest.update(reply)
            rows.append([int(image is not None), (ready-start)/1e6, (end-ready)/1e6,
                         (end-start)/1e6, (end-due)/1e6])
    if proc.returncode:
        raise ValueError(f'native exit {proc.returncode}')
    return digest.hexdigest(), rows


def stats(rows):
    data = np.array(rows)
    out = {}
    for key, flag in [('camera', 1), ('other', 0)]:
        times = data[data[:, 0] == flag, 1:]
        out[key] = dict(samples=len(times), over10=int(sum(times[:, -1] > 10)),
                        p50_p95_max=np.percentile(times, [50, 95, 100], axis=0).tolist())
    return out


def compare(args):
    root, old, new = args.sample, args.before.resolve(), args.after.resolve()
    config = json.loads((root / 'config.json').read_text())
    samples = load_samples(root)
    bad = invalid_descriptors(root, config, new) if args.end == 'mapped' else 0
    a, b = (old, args.start), (new, args.end)
    results = [replay(root, config, samples, *spec, args.temp) for spec in (a, b, b, a)]
    if len({digest for digest, _ in results}) != 1:
        raise ValueError('native replies differ')
    rows = [r for _, r in results]
    return dict(before=stats(rows[0]+rows[3]), after=stats(rows[1]+rows[2]),
                sha256=[hashlib.sha256(p.read_bytes()).hexdigest() for p in (old, new, root / 'lines.gz')],
                output=results[0][0], period_ms=10, max_admission_error=0, order='ABBA', driving=False,
                invalid_descriptors_rejected=bad, modes=[args.start, args.end],
                columns_ms=['depth', 'exchange', 'processing', 'scheduled_to_reply'],
                splits=[stats(r) for r in rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest='action')
    extract_cmd = commands.add_parser('extract')
    extract_cmd.add_argument('trial', type=Path)
    extract_cmd.add_argument('sample', type=Path)
    bench = commands.add_parser('compare')
    bench.add_argument('sample', type=Path)
    bench.add_argument('before', type=Path)
    bench.add_argument('after', type=Path)
    bench.add_argument('--temp', type=Path)
    bench.add_argument('--start', choices=['truncate', 'reuse'], default='reuse')
    bench.add_argument('--end', choices=['reuse', 'mapped'], default='mapped')
    args = parser.parse_args()
    if args.action == 'extract':
        extract(args.trial, args.sample)
    else:
        print(json.dumps(compare(args), indent=2))


if __name__ == '__main__':
    main()
