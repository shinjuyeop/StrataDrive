"""Paced depth and native control replay of a frozen 2K CARLA sample.

One producer restores the verified Zstd plane at the original 10 Hz capture
offset. Control waits for it at the recorded barrier, four 10 ms ticks later.
The original RGB detections, work and sensor inputs remain fixed. There is no
network, RGB inference or live authority here.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace

import numpy as np

from control import depth_channel, write_depth
from m12_1b_transport import Codec
from m14_depth_latency import load_samples, command, PERIOD_NS
from slot import VisionSlot
from vision import depth_decoder, restore_depth


def prepare(sample, library):
    entries, planes = [], {}
    with Codec(library) as codec:
        for i, (line, image, expected) in enumerate(load_samples(sample)):
            pairs = [part.split() for part in line.splitlines() if part.startswith(b'PAIR ')]
            if len(pairs) != int(image is not None):
                raise ValueError('missing depth or unexpected pair')
            stamp = None
            if image is not None:
                fields, = pairs
                frame, source = map(int, fields[7:9])
                if (i < 4 or (frame, source) != tuple(map(int, fields[17:19]))
                        or abs(int(fields[1])-source-4*PERIOD_NS) > 2
                        or (planes and i-4 != max(planes)+10)):
                    raise ValueError('unexpected image identity, phase or cadence')
                stamp = SimpleNamespace(frame=frame, digest=hashlib.sha256(image).digest())
                planes[i-4] = (stamp, codec.compress(1, image))
            entries.append((line, stamp, expected))
    return entries, planes


def restore(slot, codec, stamp, packed, due):
    start = time.monotonic_ns()
    restore_depth(slot, stamp, codec, packed, stamp.digest)
    pixels = None if slot.mapped is not None else bytes(codec.output)
    slot.publish(stamp, [], None, stamp.digest, pixels)
    end = time.monotonic_ns()
    return (end-start)/1e6, (end-due)/1e6


def replay(sample, config, binary, library, entries, planes, direct):
    with ExitStack() as stack:
        link = stack.enter_context(depth_channel(None, mapped=True))
        writer, path, fds = link
        slot = VisionSlot(link if direct else None)
        codec = stack.enter_context(depth_decoder(library, slot))
        worker = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        proc = stack.enter_context(subprocess.Popen(command(sample, config, binary, path), pass_fds=fds,
                                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE))
        proc.stdin.write(config['init'].encode())
        digest = hashlib.sha256()
        pending, rows = None, []
        origin = time.monotonic_ns()
        for i, (line, stamp, expected) in enumerate(entries):
            due = origin+i*PERIOD_NS
            left = due-time.monotonic_ns()
            if left > 0:
                time.sleep(left*1e-9)
            if i in planes:
                if pending is not None:
                    raise ValueError('overlapping depth samples')
                pending = worker.submit(restore, slot, codec, *planes[i], due)
            if stamp is not None:
                decoded, published = pending.result(timeout=5)
                pending = None
                record = slot.take(stamp.frame, None, stamp.digest)
                if record[0] is not stamp:
                    raise ValueError('different exposure')
                if not direct:
                    write_depth(writer, record[4])
            ready = time.monotonic_ns()
            proc.stdin.write(line)
            proc.stdin.flush()
            reply = proc.stdout.readline()
            end = time.monotonic_ns()
            if json.loads(reply)['admission'] != expected:
                raise ValueError(f'physical admission differs at {i}')
            if direct and stamp is not None:
                slot.consumed(stamp)
            digest.update(reply)
            row = dict(tick=i, control_ms=(end-due)/1e6)
            if stamp is not None:
                row.update(frame=stamp.frame, decode_ms=decoded, publish_ms=published,
                           handoff_ms=(ready-due)/1e6, native_ms=(end-ready)/1e6)
            rows.append(row)
    if proc.returncode or pending is not None:
        raise ValueError('incomplete replay')
    return digest.hexdigest(), rows


def summarize(rows):
    def stats(values, limit=None):
        return dict(n=len(values), p50=float(np.median(values)), p95=float(np.percentile(values, 95)),
                    maximum=max(values), **({} if limit is None else
                    dict(limit_ms=limit, over=sum(v > limit for v in values))))
    camera = [r for r in rows if 'frame' in r]
    return dict(**{k: stats([r[k] for r in camera], limit) for k, limit in
                   [('decode_ms', None), ('publish_ms', 40), ('handoff_ms', None),
                    ('native_ms', None), ('control_ms', 10)]},
                other_ms=stats([r['control_ms'] for r in rows if 'frame' not in r], 10))


def compare(sample, binary, library, trace):
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    entries, planes = prepare(sample, library)
    config = json.loads((sample/'config.json').read_text())
    runs = [replay(sample, config, binary.resolve(), library, entries, planes, mapped)
            for mapped in (False, True, True, False)]
    if len({digest for digest, _ in runs}) != 1:
        raise ValueError('native replies changed')
    with trace.open('x') as f:
        for index, (_, rows) in enumerate(runs):
            for row in rows:
                print(json.dumps(dict(run=index, **row), allow_nan=False), file=f)
    return dict(driving=False, order='ABBA', periods_ms=dict(control=10, depth=100), barrier_ms=40,
                output_sha256=runs[0][0], trace_sha256=sha(trace), binary_sha256=sha(binary),
                library_sha256=sha(library), inputs={k: sha(sample/k) for k in ('config.json', 'lines.gz', 'route.txt')},
                rounds=[summarize(rows) for _, rows in runs],
                before=summarize(runs[0][1]+runs[3][1]), direct=summarize(runs[1][1]+runs[2][1]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('sample', 'binary', 'library', 'trace'):
        parser.add_argument(key, type=Path)
    print(json.dumps(compare(**vars(parser.parse_args())), indent=2, allow_nan=False))
