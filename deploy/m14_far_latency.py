"""Timed 10 Hz playback of CARLA images on a separate detector. No command or driving output."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import time

import numpy as np

if __package__:
    from .m14_camera_views import MODEL, RESIZE, detector_config, predict
else:
    from m14_camera_views import MODEL, RESIZE, detector_config, predict

HEADER = struct.Struct('!Q32s')
SIZE = 960*576*4
PERIOD_NS = 100_000_000


LENGTH = struct.Struct('!I')


def read_compressed(stream, codec, digest):
    prefix = stream.read(LENGTH.size)
    if len(prefix) != LENGTH.size:
        raise ValueError('truncated compressed length')
    length, = LENGTH.unpack(prefix)
    if not 0 < length <= len(codec.packed):
        raise ValueError('invalid compressed length')
    payload = stream.read(length)
    if len(payload) != length:
        raise ValueError('truncated compressed input')
    codec.decompress(0, payload, length, digest)
    return codec.output.raw


def worker(runtime, band, *, foveated=False, zstd=None):
    from m12_1c_perception import ProfileDetector

    if zstd and not foveated:
        raise ValueError('compression requires foveated input')
    if foveated:
        from deploy.m14_foveated import SCALES, project_box
        if band:
            raise ValueError('incompatible views')
    size = SIZE//2 if band else SIZE
    source = sys.stdin.buffer
    with ExitStack() as stack:
        if zstd:
            from m12_1b_transport import Codec
            codec = stack.enter_context(Codec(zstd, size))
        detector = ProfileDetector(detector_config(runtime), stack)
        print(json.dumps(dict(model=MODEL, library=RESIZE, version=detector.version, bytes_per_frame=size,
                              foveated=foveated, zstd=bool(zstd))), flush=True)
        previous = -1
        while header := source.read(HEADER.size):
            if len(header) != HEADER.size:
                raise ValueError('truncated header')
            seq, digest = HEADER.unpack(header)
            if seq != previous+1:
                raise ValueError('invalid image sequence')
            if zstd:
                raw = read_compressed(source, codec, digest)
            else:
                raw = source.read(size)
                if len(raw) != size or hashlib.sha256(raw).digest() != digest:
                    raise ValueError('invalid image')
            previous = seq
            if foveated:
                start = time.monotonic_ns()
                boxes, timing = detector.infer(raw)
                detections = [dict(class_id=int(k), score=float(s), box=project_box(b, SCALES['double']))
                              for k, s, b in boxes]
                result = dict(detections=detections, times_ms=[v/1e6 for v in timing],
                              total_ms=(time.monotonic_ns()-start)/1e6)
            else:
                result = predict(detector, raw, 'dual')
            print(json.dumps(dict(seq=seq, digest=digest.hex(), **result), allow_nan=False), flush=True)


def infer(proc, seq, raw, band, maps=None, codec=None):
    from audit_m11_metric_world import array
    if maps is None:
        region = array(raw)[480:1056, 800:1760]
        crop = (region[64:352] if band else region).copy().tobytes()
    else:
        import cv2
        crop = cv2.remap(array(raw), *maps, interpolation=cv2.INTER_LINEAR).tobytes()
    digest = hashlib.sha256(crop).digest()
    payload = codec.compress(0, crop) if codec else crop
    start = time.monotonic_ns()
    proc.stdin.write(HEADER.pack(seq, digest))
    if codec:
        proc.stdin.write(LENGTH.pack(len(payload)))
    proc.stdin.write(payload)
    proc.stdin.flush()
    sent = time.monotonic_ns()
    result = json.loads(proc.stdout.readline(65536))
    if result['seq'] != seq or result['digest'] != digest.hex():
        raise ValueError('reply identity')
    if maps is not None:
        result['payload_bytes'] = len(payload)
    return result, start, sent


def fuse(depth, detections):
    from audit_m11_metric_world import array
    from m14_long_range import projection
    from m14_range_replay import surface
    image = array(depth)
    fit = projection(image, horizon=120)
    hits = [surface(image, t['box'], math.radians(-5), 120., wide_support=True) for t in detections]
    return dict(ranges=hits, support_m=fit['contiguous']+2 if fit else 0)


def samples(trial, first, count):
    from audit_m11_metric_world import read_pixels
    from evidence_io import json_rows
    # The time window is fixed before playback. No actor labels enter the worker.
    pairs = list(json_rows(trial/'metric-pairs.jsonl'))
    if first < 0 or not 1 <= count <= 100:
        raise ValueError('invalid preload window')
    window = pairs[first:first+count]
    if len(window) != count:
        raise ValueError('missing approach images')
    frames = []
    for i, p in enumerate(window):
        if (p['frame'] != window[0]['frame']+10*i or
                abs(p['source_ns']-window[0]['source_ns']-i*PERIOD_NS) > i*3 or
                any(p[k]['source_ns'] != p['source_ns'] or p[k]['frame'] != p['frame'] for k in ('rgb', 'depth'))):
            raise ValueError('discontinuous image pair')
        frames.append((p, read_pixels(trial, p['rgb']), read_pixels(trial, p['depth'])))
    return frames


def playback(trial, command, band, first, count, *, foveated=False, zstd=None):
    if zstd and not foveated:
        raise ValueError('compression requires foveated input')
    maps = None
    if foveated:
        import cv2
        from deploy.m14_foveated import SCALES, sampling_maps
        if band:
            raise ValueError('incompatible views')
        cv2.setNumThreads(1)
        maps = sampling_maps(SCALES['double'])
    frames = samples(trial, first, count)
    results = []
    if not command:
        raise ValueError('missing detector command')
    with ExitStack() as stack:
        codec = None
        if zstd:
            from m12_1b_transport import Codec
            codec = stack.enter_context(Codec(zstd, SIZE))
        proc = stack.enter_context(subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE))
        try:
            meta = json.loads(proc.stdout.readline(4096))
            if meta.get('zstd', False) != bool(zstd):
                raise ValueError('unexpected codec')
            if meta.get('foveated', False) != foveated:
                raise ValueError('unexpected input geometry')
            if meta['model'] != MODEL or meta['library'] != RESIZE:
                raise ValueError('invalid model')
            if meta['bytes_per_frame'] != (SIZE//2 if band else SIZE):
                raise ValueError('input size mismatch')
            for i in range(10):
                reply, _, _ = infer(proc, i, frames[0][1], band, maps, codec)
                fuse(frames[0][2], reply['detections'])
            origin = time.monotonic_ns()+PERIOD_NS
            for i, (p, raw, depth) in enumerate(frames):
                due = origin+i*PERIOD_NS
                remaining = due-time.monotonic_ns()
                if remaining > 0:
                    time.sleep(remaining*1e-9)
                begin = time.monotonic_ns()
                reply, prepared, sent = infer(proc, 10+i, raw, band, maps, codec)
                returned = time.monotonic_ns()
                measured = fuse(depth, reply['detections'])
                done = time.monotonic_ns()
                results.append(dict(frame=p['frame'], source_ns=p['source_ns'], rgb=p['rgb']['sha256'],
                                    depth=p['depth']['sha256'], reply=reply, measured=measured,
                                    timing_ms=dict(start=(begin-due)*1e-6, pack=(prepared-begin)*1e-6,
                                                   write=(sent-prepared)*1e-6, exchange=(returned-prepared)*1e-6,
                                                   detector=reply['total_ms'], fusion=(done-returned)*1e-6,
                                                   total=(done-due)*1e-6)))
            proc.stdin.close()
            if proc.wait(timeout=30):
                raise RuntimeError('inference process failed')
        finally:
            if proc.poll() is None:
                proc.terminate()
    return dict(runtime=meta, driving=False, period_ms=100, first_index=first, rows=results,
                over_period=sum(s['timing_ms']['total'] > 100. for s in results),
                percentiles_ms={k: np.percentile([s['timing_ms'][k] for s in results], [50, 95, 100]).tolist()
                                for k in results[0]['timing_ms']})


def contrast(paths, *, foveated=False):
    """Compare four runs per input in A B B A order, without discarding slow frames."""
    if not paths or len(paths) % 4:
        raise ValueError('expected four files per input')
    timings = [[] for _ in range(4)]
    checksums = []
    volumes = [0]*4
    runtime = None
    for first in range(0, len(paths), 4):
        reference = None
        digests = []
        for slot, path in enumerate(paths[first:first+4]):
            raw = path.read_bytes()
            digests.append(hashlib.sha256(raw).hexdigest())
            record = json.loads(raw)
            meta = record['runtime']
            alternate = slot in (1, 2)
            size = SIZE//2 if alternate and not foveated else SIZE
            # The initial full-height worker did not report the size.
            # The image digest must match the final full-height worker.
            if (record['driving'] or record['period_ms'] != 100 or
                    meta.get('foveated', False) != foveated or
                    meta.get('zstd', False) != (foveated and alternate) or
                    (meta['model'], meta['library']) != (MODEL, RESIZE) or
                    meta.get('bytes_per_frame', SIZE if slot == 0 else None) != size or
                    not meta['version'] or (runtime and runtime != meta['version'])):
                raise ValueError('inconsistent playback')
            runtime = meta['version']
            rows = record['rows']
            if not rows:
                raise ValueError('no timed exposures')
            if slot == 0:
                reference = rows
                band_digests = []
            for j, (before, row) in enumerate(zip(reference, rows, strict=True)):
                reply = row['reply']
                if (row['frame'] != rows[0]['frame']+10*j or reply['seq'] != 10+j or
                        any(before[k] != row[k] for k in ('source_ns', 'frame', 'rgb', 'depth', 'measured')) or
                        before['reply']['detections'] != reply['detections']):
                    raise ValueError('input or perception changed')
                if foveated:
                    length = reply.get('payload_bytes', SIZE)
                    if (reply['digest'] != before['reply']['digest'] or
                            not isinstance(length, int) or length <= 0 or
                            (not alternate and length != SIZE) or (alternate and 'payload_bytes' not in reply)):
                        raise ValueError('unexpected payload or changed restored image')
                    volumes[slot] += length
                elif slot == 1:
                    band_digests.append(reply['digest'])
                elif reply['digest'] != (band_digests[j] if slot == 2 else before['reply']['digest']):
                    raise ValueError('changed transmitted pixels')
                times = row['timing_ms']
                if any(t < 0 or not math.isfinite(t) for t in times.values()):
                    raise ValueError('invalid timing')
                timings[slot].append(times)
        checksums.append(digests)
    def stats(rows):
        return dict(count=len(rows), over_100_ms=sum(r['total'] > 100. for r in rows),
                    ms={k: np.percentile([r[k] for r in rows], [50, 95, 100]).tolist() for k in rows[0]})
    if foveated:
        return dict(version=runtime, period_ms=100, playback_sha256=checksums, percentiles=[50, 95, 100],
                    order=['raw', 'zstd', 'zstd', 'raw'], payload_bytes=volumes, runs=[stats(r) for r in timings],
                    raw=stats(timings[0]+timings[3]), zstd=stats(timings[1]+timings[2]),
                    equal_detections_and_ranges=True, driving=False)
    return dict(version=runtime, period_ms=100, full_bytes=SIZE, band_bytes=SIZE//2, playback_sha256=checksums,
                percentiles=[50, 95, 100], order=['full', 'band', 'band', 'full'],
                runs=[stats(rows) for rows in timings], full=stats(timings[0]+timings[3]),
                band=stats(timings[1]+timings[2]), equal_detections_and_ranges=True, driving=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    view = parser.add_mutually_exclusive_group()
    view.add_argument('--foveated', action='store_true', help='sample the full frame around the horizon')
    view.add_argument('--band', action='store_true', help='send only original rows 544 through 831')
    parser.add_argument('--zstd', type=Path, help='960x576 lossless codec for full-frame sampling')
    parser.add_argument('--first', type=int, default=0)
    parser.add_argument('--count', type=int, default=81)
    parser.add_argument('mode', choices=('worker', 'playback', 'contrast'))
    parser.add_argument('path', type=Path)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.mode == 'contrast' and (args.band or args.zstd):
        parser.error('contrast infers transport variants from run order')
    if args.zstd and not args.foveated:
        parser.error('--zstd requires --foveated')
    if args.mode == 'contrast':
        print(json.dumps(contrast([args.path, *map(Path, args.command)], foveated=args.foveated), indent=2, allow_nan=False))
    elif args.mode == 'worker':
        worker(args.path, args.band, foveated=args.foveated, zstd=args.zstd)
    else:
        replay = playback(args.path, args.command, args.band, args.first, args.count,
                          foveated=args.foveated, zstd=args.zstd)
        print(json.dumps(replay, allow_nan=False))
