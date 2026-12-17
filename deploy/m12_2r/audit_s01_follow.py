"""Independent S01 braking lead diagnostics in the physical frame domain."""
import argparse
import json
import math
from pathlib import Path

from audit_s01_obstacle import car_geometry, require


def motion(samples, origin, *, wall_prep=False):
    from m14_follow import score_window
    start = 5190 if wall_prep else 5080
    end = start+360
    require(len(samples) >= end, 'incomplete lead stop')
    launch = next((r['frame'] for r in samples if r['normal'] and r['torque'] > 0), None)
    require(launch is not None, 'launch missing')
    offset = previous = 0.
    errors = []
    margins = []
    for tick, r in enumerate(samples, 1):
        require(r['frame'] == origin + tick, 'missing or reordered frame')
        expected = 3.6 * (1 - min(360, max(0, tick-start))/360)
        offset += .01*expected
        require(abs(r['station'] - previous - .01*r['forward']) <= .001 and
                abs(r['forward'] - expected) <= (.05*expected if tick == 1 else .05) and
                abs(r['lateral']) <= .05 and abs(r['side']) <= .30, f'unexpected lead at {tick}')
        errors.append(abs(r['station'] - offset))
        previous = r['station']
        require(math.isclose(r['target_speed'], math.hypot(r['forward'], r['lateral'])) and
                math.isfinite(r['speed']) and math.isfinite(r['gap']), 'nonfinite ego or spacing')
        v = max(r['speed'], 0.)
        margins.append(r['gap'] - (1 + .45*v + .5*v*v))
        r['ns'] = tick*10_000_000
    require(max(errors) <= .30, 'wrong lead displacement')
    score = score_window(samples, (launch-origin)*10_000_000)
    window = [r for r in samples if launch+3834 <= r['frame'] < launch+4834]
    active = all(r['normal'] and not r['protection'] and not r['stop'] for r in window)

    def onset(key):
        initial = samples[start-1][key]
        return next((tick for tick, r in enumerate(samples[start:], start+1)
                     if initial-r[key] >= .25), None)

    overlap = sum(r['frame'] > origin+start for r in window)
    return dict(first_tick=start, last_tick=end, launch=launch, first_frame=window[0]['frame'], last_frame=window[-1]['frame'],
                active=active, window=score,
                deceleration_overlap_ticks=overlap, follow_passed=active and not overlap and score['passed'],
                max_position_error_m=max(errors), min_margin_m=min(margins),
                lead_drop_tick=onset('target_speed'), ego_drop_tick=onset('speed'),
                onset_gap_m=samples[start-1]['gap'], gap_at_lead_stop_m=samples[end-1]['gap'])


def projected_box(sample, vertices):
    """Project the physical actor through the S01 camera mount, solely for scoring."""
    import numpy as np

    pose = np.array(sample['body'])
    target = np.array(sample['target'])[:3]
    corners = np.column_stack((vertices, np.ones(8)))
    world = target @ corners.T
    forward, right, up = pose[:, :3].T @ (world - pose[:, 3:4])
    forward -= 1.6
    up -= 1.7
    c, s = math.cos(math.radians(5)), math.sin(math.radians(5))
    depth = forward*c - up*s
    require(np.all(depth > 0), 'lead behind camera')
    u = 480 + 480*right/depth
    v = 288 - 480*(forward*s+up*c)/depth
    return [min(u), min(v), max(u), max(v)]


def check_images(run, samples, motion, vertices, capture):
    from audit_m11_metric_world import iou

    start, end = motion['first_frame'], motion['last_frame']
    physical = {r['frame']: r for r in samples}
    packets = json.loads((run/'trial/shadow-transport.json').read_text())
    images = {}
    for q in packets:
        f = q['frame']
        require(f not in images, 'duplicate exposure')
        images[f] = q
    frames = [f for f in images if start <= f <= end]
    require(frames and frames[0]-start < 7 and end-frames[-1] < 7 and
            all(b-a == 7 for a, b in zip(frames, frames[1:])) and capture > end,
            'incomplete follow camera cadence')
    overlaps, ids = [], set()
    for frame in [*frames, capture]:
        q = images[frame]
        m = q['nx_metric']
        require(m['accepted'] and m['frame'] == frame and m['source_ns'] == q['source_ns'],
                'wrong lead scene')
        truth = projected_box(physical[frame], vertices)
        tracks = [t for t in m['tracks'] if t['class_id'] == 2 and t['frame'] == frame and
                  t['status'] == 1 and t['observations'] >= 4 and 2 <= t['range_m'] <= 25 and
                  t['source_ns'] == m['source_ns'] and
                  any(k == 2 and score >= .60 and iou(box, t['box']) > .99
                      for k, score, box in q['detections'])]
        require(len(tracks) == 1, f'no unique measured lead at {frame}')
        overlaps.append(iou(truth, tracks[0]['box']))
        if frame != capture:
            ids.add(tracks[0]['id'])
    require(min(overlaps) >= .30, 'detected car does not match physical lead')
    return dict(follow_exposures=len(frames), follow_ids=sorted(ids),
                min_follow_iou=min(overlaps[:-1]), stop_iou=overlaps[-1])


def measure(run, *, wall_prep=False, terminal=None, capture=None):
    trial = json.loads((run/'trial/result.json').read_bytes())
    origin = int(trial['binding']['frame'])
    require(trial['binding']['fixture_lead_actor'] == str(trial['obstacle']['target']['id']), 'wrong lead')
    samples = []
    geometry, _ = car_geometry(run, terminal, lead_log=samples)
    geometry['max_displacement_m'] = geometry.pop('max_offset_m')
    report = dict(origin=origin, geometry=geometry, motion=motion(samples, origin, wall_prep=wall_prep))
    if terminal:
        report['projection'] = check_images(run, samples, report['motion'],
                                            trial['obstacle']['target']['vertices'], capture)
    return report


def check_stop(report, plan, control):
    geometry, m = report['geometry'], report['motion']
    capture = plan['frame'] - report['origin']
    require(m['follow_passed'] and m['min_margin_m'] >= 0 and geometry['min_clearance_m'] >= 1,
            'tracking or physical margin')
    require(m['lead_drop_tick'] and m['ego_drop_tick'] and
            m['first_tick'] < m['lead_drop_tick'] < m['ego_drop_tick'] <= capture <=
            geometry['request_frame'] - report['origin'] and geometry['request_frame'] <= geometry['brake']['frame'],
            'unconfirmed braking response')
    response = control['brake_response_upper_ms'] + plan['decision_to_request_ms']
    require(math.isclose(response, geometry['first_pressure_upper_ms']) and
            0 <= response <= geometry['brake']['decision_upper_ms'] + 1e-9 and
            geometry['brake']['decision_upper_ms'] <= 230,
            'late or mismatched brake pressure')


def audit(run, *, wall_prep=False):
    from audit_s01_obstacle import decision
    from audit_s01_wall import audit as baseline
    verdict = json.loads((run/'bounded-verdict.json').read_text())
    active = json.loads((run/'active-plan-audit.json').read_text())
    trial = json.loads((run/'trial/result.json').read_text())
    journal = json.loads((run/'journal-audit.json').read_text())
    require(verdict['function_passed'] and verdict['evidence_ok'] and trial['skipped_wall_releases'] == journal['expired'] ==
            active['physical']['protected_frames'] == 0 and journal['frames'] == trial['completed_physics'],
            'missing clean normal wall verdict')
    ref, plan = decision(run)
    control = baseline(run, terminal=ref, braking_lead=True)
    report = measure(run, wall_prep=wall_prep, terminal=ref, capture=plan['frame'])
    check_stop(report, plan, control)
    return dict(**report, plan=plan, control=control, function=True,
                bounded=verdict['acceptance'], strict=verdict['strict_passed'],
                strict_errors=verdict['strict_errors'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--wall-prep', action='store_true', help='use the 2.50 s fixture schedule')
    parser.add_argument('--diagnostics', action='store_true', help='motion only, no acceptance verdict')
    args = parser.parse_args()
    check = measure if args.diagnostics else audit
    print(json.dumps(check(args.run, wall_prep=args.wall_prep), indent=2, allow_nan=False))
