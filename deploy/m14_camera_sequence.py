"""Replay consecutive exposures before a stop request or from a depth veto."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from deploy.m14_camera_views import LABELS, MODEL, RESIZE, VIEWS

WINDOW_NS = 3_000_000_000
VETO_CASES = {'flat-60-car', 'flat-60-braking'}


def window(pairs, stop_ns):
    selected = [p for p in pairs if stop_ns-WINDOW_NS < p['barrier_source_ns'] <= stop_ns]
    if len(selected) != 30:
        raise ValueError('expected 30 deliveries before the request')
    for i, p in enumerate(selected):
        if (p['barrier_frame'] != p['frame']+4 or
                abs(p['barrier_source_ns']-p['source_ns']-40_000_000) > 2 or
                any(p[k]['frame'] != p['frame'] or p[k]['source_ns'] != p['source_ns']
                    for k in ('rgb', 'depth')) or
                (i and (p['frame'] != selected[i-1]['frame']+10 or
                        abs(p['source_ns']-selected[i-1]['source_ns']-100_000_000) > 4))):
            raise ValueError('missing or mismatched paired exposure')
    return selected


def stage(audits, dest):
    from evidence_io import json_rows, read_json
    from m14_obstacle import bbox_geometry, read_pixels, rotation, visible_surface

    dest.mkdir(parents=True)
    rows, cases = [], set()
    for audit in audits:
        result = read_json(audit/'results.json')
        trial = audit.parent/'trial'
        cfg = read_json(trial/'metric-config.json')
        expected = dict(id='m11-metric-world-v1', calibration_revision=1, camera_width=2560,
                        camera_height=1536, camera_fov_deg=90, camera_pitch_deg=-5,
                        physics_frames_per_exposure=10, delivery_lag_frames=4)
        if any(cfg['profile'].get(k) != v for k, v in expected.items()):
            raise ValueError('unsupported image calibration or cadence')
        case = result['case']
        name, = cfg['targets']
        if (not result['passed'] or name not in LABELS or case in cases or
                cfg['classical']['name'] != case or
                not (case.startswith(('s01-20-', 's01-40-')) or case in VETO_CASES)):
            raise ValueError('expected distinct accepted runs with a single target')
        cases.add(case)
        if case in VETO_CASES:
            if not result['depth_veto']['passed']:
                raise ValueError('invalid veto')
            bound = result['depth_veto']['onset_ns'] + WINDOW_NS
            stamp = dict(veto_exposure_ns=bound-WINDOW_NS)
        else:
            bound = result['tracking']['requested_stop_ns']
            stamp = dict(stop_ns=bound)
        truth = {r['frame']: r for r in json_rows(trial/'metric-gt.jsonl')}
        pairs = window(json_rows(trial/'metric-pairs.jsonl'), bound)
        if case in VETO_CASES and pairs[0]['source_ns'] != stamp['veto_exposure_ns']:
            raise ValueError('window must begin at triggering exposure')
        for pair in pairs:
            frame = pair['frame']
            item = truth[frame]
            pose = item['rgb_pose']
            if pose != item['depth_pose']:
                raise ValueError('exposure geometry')
            camera = np.array(pose['location']), rotation(*pose['rotation'])
            actor = item['targets'][name]
            gt = bbox_geometry(cfg['targets'][name], actor, camera, require_metric_range=False)
            if not gt or gt['range_m'] < 2:
                raise ValueError('outside comparison range')
            read_pixels(trial, pair['rgb'])
            visible = visible_surface(trial, pair, gt['box'], camera, actor, cfg['targets'][name])
            path = (trial/pair['rgb']['path']).resolve(strict=True)
            if not path.is_relative_to((trial/'rgb').resolve()) or not path.is_file():
                raise ValueError('archived RGB outside trial')
            filename = f"{len(cases)}-{frame}.gz"
            (dest/filename).symlink_to(path)
            rows.append(dict(case=case, target=name, frame=frame, source_ns=pair['source_ns'],
                             **stamp, barrier_ns=pair['barrier_source_ns'],
                             sha256=pair['rgb']['sha256'], file=filename, box=gt['box'],
                             visible=bool(visible), range_m=float(gt['range_m']), reference=pair['detections']))
    (dest/'manifest.json').write_text(json.dumps(rows, indent=1, allow_nan=False)+'\n')


def continuity(matches):
    longest = current = count = 0
    for matched in matches:
        count += matched
        current = 0 if matched else current+1
        longest = max(longest, current)
    return dict(matched=count, longest_miss=longest, trailing_miss=current)


def score(manifest, outputs, *, views=VIEWS):
    from audit_m11_metric_world import iou
    from audit_m11_localization import p95

    if not views or 'reference' in views or len(set(views)) != len(views):
        raise ValueError('invalid comparison names')
    expected = json.loads(manifest.read_bytes())
    raw = outputs.read_bytes()
    data = json.loads(raw)
    rows = data['rows']
    if (data['model'] != MODEL or data['library'] != RESIZE or not rows or
            len(rows) != len(expected)):
        raise ValueError('model, input count or resize mismatch')
    groups = {}
    for original, row in zip(expected, rows):
        if {k: v for k, v in row.items() if k not in views} != original:
            raise ValueError('unmatched measurement')
        groups.setdefault(row['case'], []).append(row)
    cases = {}
    for case, frames in groups.items():
        veto = case in VETO_CASES
        event = 'veto_exposure_ns' if veto else 'stop_ns'
        stamp = frames[0][event]
        bound = stamp + WINDOW_NS if veto else stamp
        if (not (veto or case.startswith(('s01-20-', 's01-40-'))) or len(frames) != 30 or
                (veto and frames[0]['source_ns'] != stamp) or
                len({r['target'] for r in frames}) != 1 or
                any(r[event] != stamp or not bound-WINDOW_NS < r['barrier_ns'] <= bound
                    for r in frames) or
                any(b['frame'] != a['frame']+10 for a, b in zip(frames, frames[1:]))):
            raise ValueError('invalid replay sequence')
        limit = 120 if veto else (25 if case.startswith('s01-20-') else 80)
        available = [r for r in frames if 2 <= r['range_m'] <= limit]
        if not available or available != frames[-len(available):]:
            raise ValueError('expected uninterrupted approach into range')
        hits = {}
        for view in ('reference', *views):
            hits[view] = []
            for r in frames:
                boxes = r[view] if view == 'reference' else r[view]['detections']
                hits[view].append(any(b['class_id'] == LABELS[r['target']] and
                                      iou(b['box'], r['box']) >= .30 for b in boxes))
        if veto:
            timing = dict(after_trigger=True, last_source_after_trigger_ms=(frames[-1]['source_ns']-stamp)/1e6,
                          beyond_102m=sum(r['range_m'] >= 102 for r in frames))
        else:
            timing = dict(last_delivery_before_request_ms=(stamp-available[-1]['barrier_ns'])/1e6)
        cases[case] = dict(eligible=len(available), depth_visible=sum(r['visible'] for r in available),
                           first_frame=available[0]['frame'], last_frame=available[-1]['frame'],
                           first_m=available[0]['range_m'], last_m=available[-1]['range_m'],
                           **timing,
                           window_visible=sum(r['visible'] for r in frames),
                           window_matches={v: ''.join('1' if m else '0' for m in seq) for v, seq in hits.items()},
                           views={v: continuity(seq[-len(available):]) for v, seq in hits.items()})
    latency = {}
    for view in views:
        values = [r[view]['times_ms'][3] for r in rows]
        if not all(np.isfinite(x) and x > 0 for x in values):
            raise ValueError('bad detector timing')
        latency[view] = dict(samples=len(values), p95_ms=p95(values), max_ms=max(values))
    return dict(cases=cases, detector=latency, model=MODEL, resize=RESIZE,
                manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
                measured_sha256=hashlib.sha256(raw).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='action', required=True)
    select = subs.add_parser('stage')
    select.add_argument('dest', type=Path)
    select.add_argument('audits', type=Path, nargs='+')
    check = subs.add_parser('score')
    check.add_argument('manifest', type=Path)
    check.add_argument('measurements', type=Path)
    args = parser.parse_args()
    if args.action == 'stage':
        stage(args.audits, args.dest)
    else:
        print(json.dumps(score(args.manifest, args.measurements), indent=2, allow_nan=False))
