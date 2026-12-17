"""Compare repeated native PLAN reads against unchanged, unprojected snapshots.

Use the generated horizon profile on PYTHONPATH. No Plant, inference, or
controller. The functional barrier clock is only used to replay depth geometry.
"""
import argparse
from contextlib import closing
import gzip
import hashlib
from itertools import islice
import json
from math import ceil
from pathlib import Path
import platform
from time import monotonic_ns

MODEL = "ae8e94afe206a7323a9472a4d0be2fe4adf4b3c70e04d99d5dd3bab286c2a863"


def timing(samples):
    values = sorted(samples)
    return dict(count=len(values), p50_us=values[ceil(len(values)*.5)-1]/1000,
                p95_us=values[ceil(len(values)*.95)-1]/1000, max_us=max(values)/1000)


def loc(row):
    imu, fix = row['imu'], row['gnss']
    wheel = row['wheel_omega_rad_s']
    return [row['frame'], row['source_ns'],
            [imu['acceleration_ue_mps2'][0], -imu['gyro_ue_rad_s'][2]] if imu else None,
            fix['project_xy_m'] if fix else None, (wheel[2]+wheel[3])*.355/2]


def compare(metric, trial, count, trace=None):
    cfg = json.loads((trial/'metric-config.json').read_bytes())
    positioning = json.loads((trial/'localization-config.json').read_bytes())
    with (trial/'metric-pairs.jsonl').open() as stream:
        pairs = {row['barrier_frame']: row for row in islice(map(json.loads, stream), count)}
    if len(pairs) != count or count < 2:
        raise ValueError('missing or duplicate exposure barriers')
    end = max(pairs)
    first = pairs[min(pairs)]
    meta = dict(run=trial.name, session=first['epoch'], clock=first['source_clock'],
                episode=cfg['episode'], ego=cfg['ego'], rgb_sensor=cfg['sensors']['rgb']['id'],
                depth_sensor=cfg['sensors']['depth']['id'], yaw=positioning['initial_yaw_rad'],
                lever=positioning['profile']['gnss']['rear_lever_x_m'], callback=cfg['wall_enable_ns'])
    inputs = hashlib.sha256()
    inputs.update(json.dumps([cfg, positioning, MODEL], sort_keys=True).encode())
    outputs = hashlib.sha256()
    fresh, reused = [], []
    accepted = scenes = 0
    with (trial/'localization-sensors.jsonl').open('rb') as rows:
        for line in rows:
            row = json.loads(line)
            number = row['frame']
            inputs.update(line)
            metric.push(dict(meta, poses=[loc(row)]), overlapping=True)
            if metric._current_snapshot is not None:
                raise ValueError('LOC did not invalidate the old snapshot')
            if number in pairs:
                entry = pairs.pop(number)
                key = (entry['frame'], entry['source_ns'])
                depth = entry['depth']
                if (key != (depth['frame'], depth['source_ns']) or entry['barrier_source_ns'] != row['source_ns']
                        or (entry['epoch'], entry['source_clock'], entry['rgb_sensor'], entry['depth_sensor'])
                        != (meta['session'], meta['clock'], meta['rgb_sensor'], meta['depth_sensor'])
                        or entry['detections']):
                    raise ValueError('expected matching empty-road depth')
                with gzip.open(trial/depth['path']) as data:
                    pixels = data.read()
                if len(pixels) != 2560*1536*4 or hashlib.sha256(pixels).hexdigest() != depth['sha256']:
                    raise ValueError('wrong depth payload')
                inputs.update(json.dumps(entry, sort_keys=True).encode())
                # The offline replay has both images at the later callback.
                # It cannot establish a physical acquisition or arrival latency.
                callback = max(entry['depth_wall_ns'], entry['rgb_wall_ns'])
                capture = dict(frame=key[0], source_ns=key[1])
                state = dict(meta, **capture, poses=[], state_source=row['source_ns'],
                             acquired=callback, callback=callback, host_barrier=entry['state_wall_ns'])
                verdict = metric.ingest(state, dict(capture, detections=[], model_sha256=MODEL),
                                        pixels, overlapping=True)
                accepted += int(verdict['accepted'])
            initial = metric.snapshot()
            if initial[0]['release_ns'] != row['source_ns'] or next(reversed(initial[1])) != number:
                raise ValueError('wrong pose or source time')
            if initial[0]['scene'] and initial[0]['pose'] and initial[0]['capture_pose']:
                scenes += 1
                raw = json.dumps(initial[0], sort_keys=True, allow_nan=False).encode() + b'\n'
                outputs.update(raw)
                if trace is not None:
                    trace.write(raw)
                # Alternate the order. Both calls start with an existing
                # native snapshot. Even a fresh read must reproduce it.
                for reuse in ((False, True) if scenes % 2 else (True, False)):
                    previous = metric._current_snapshot
                    start = monotonic_ns()
                    value = metric.snapshot(reuse=reuse)
                    elapsed = monotonic_ns() - start
                    if (value is previous) != reuse or value != initial:
                        raise ValueError('different native result or wrong lookup path')
                    (reused if reuse else fresh).append(elapsed)
            if number == end:
                break
    if pairs or not scenes:
        raise ValueError('missing depth or joined scenes')
    return dict(architecture=platform.machine(), exposures=count, accepted=accepted,
                input_sha256=inputs.hexdigest(), native_sha256=outputs.hexdigest(),
                fresh=timing(fresh), reused=timing(reused))


if __name__ == '__main__':
    from nx_metric_shadow import NativeMetricShadow
    if not hasattr(NativeMetricShadow, "restore_depth"):
        raise RuntimeError("run outside the base deployment directory with the generated horizon profile")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('metric_executable', type=Path)
    parser.add_argument('--count', type=int, default=64)
    parser.add_argument('--trace', type=Path, help='write native results for cross-device comparison')
    args = parser.parse_args()
    with closing(NativeMetricShadow(args.metric_executable, prefetch_plan=False)) as worker:
        if args.trace:
            with args.trace.open('xb') as target:
                report = compare(worker, args.trial, args.count, target)
        else:
            report = compare(worker, args.trial, args.count)
    print(json.dumps(report, indent=2, allow_nan=False))
