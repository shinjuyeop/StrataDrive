"""Replay a label and its immediate loss using the selected S01 native binary."""
import argparse
import hashlib
import json
from pathlib import Path

from nx_metric_shadow import NativeMetricShadow


def replay(trial, executable, previous=None, *, after_gap=None, observe=None):
    packets = json.loads((trial/'shadow-transport.json').read_bytes())
    index = next((i for i, p in enumerate(packets)
                  if p['detections'] and previous in (None, p['frame'])), None)
    if index is None:
        raise ValueError('missing initial detection')
    window = packets[index:index+2]
    if len(window) != 2 or window[1]['detections']:
        raise ValueError('expected one detection followed by an empty exposure')
    result = []
    metric = NativeMetricShadow(executable)
    try:
        with (trial/'localization-sensors.jsonl').open() as stream, (trial/'shadow-pairs.jsonl').open() as images:
            for row, packet, info in zip(stream, packets, images, strict=True):
                meta = json.loads(row)
                pair = json.loads(info)
                frame = meta['frame']
                if any(meta[k] != p[k] for p in (packet, pair) for k in ('frame', 'source_ns')):
                    raise ValueError('unmatched camera frame')
                if frame < window[0]['frame']:
                    metric.push(meta, overlapping=True)
                    continue
                files = sorted(trial.glob(f'*/{frame}-depth.bgra'))
                if not files:
                    raise ValueError('missing depth evidence')
                pixels = files[0].read_bytes()
                if any(path.read_bytes() != pixels for path in files[1:]):
                    raise ValueError('conflicting depth evidence')
                if not (len(pixels) == 2560*1536*4 and
                        hashlib.sha256(pixels).hexdigest() == pair['depth_sha256'] == packet['depth_sha256']):
                    raise ValueError('invalid depth evidence')
                scene = metric.ingest(meta, packet, pixels, overlapping=True)
                if not scene['accepted'] or (scene['frame'], scene['source_ns']) != (frame, meta['source_ns']):
                    raise ValueError('scene identity')
                if observe is not None:
                    observe(scene)
                result.append(dict(frame=frame, depth_sha256=pair['depth_sha256'], status=scene['status'],
                                   corridor=scene['corridor']['status'], reason=scene['reason'],
                                   tracks=[t['reason'] for t in scene['tracks']]))
                if len(result) == 2:
                    if after_gap is not None:
                        after_gap(metric, frame)
                    break
    finally:
        metric.close()
    if [a['frame'] for a in result] != [p['frame'] for p in window]:
        raise ValueError('missing pair')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('executable', type=Path)
    parser.add_argument('--previous', type=int, help='detection frame immediately before the gap')
    args = parser.parse_args()
    print(json.dumps(replay(args.trial, args.executable, args.previous), indent=2, allow_nan=False))
