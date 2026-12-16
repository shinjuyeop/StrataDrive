"""Post-run proof of a depth-triggered protective stop on the isolated flat road."""
import math

import numpy as np

from audit_m11_metric_world import array, bbox_geometry, iou, read_pixels, rotation
from evidence_io import json_rows
from m14_long_range import CAMERA_X, first_raised_cell, projection
from m14_loss import protection_metrics
from m14_obstacle import check_target, visible_surface


def verify_veto(series, pair, cell):
    """Bind the latched event to original pixels, before any new plan."""
    first = next((r for r in series if r['protection']), None)
    if first is None or cell is None:
        raise ValueError('missing depth protection or unoccupied depth frame')
    event = dict(frame=pair['frame'], source_ns=pair['source_ns'], admitted_ns=pair['barrier_source_ns'],
                 first_obstacle_m=CAMERA_X + 2 + cell)
    detected = first['protection_detection_ns']
    if (not 0 <= cell < 118 or pair['barrier_frame'] != pair['frame']+4 or
            abs(event['admitted_ns']-event['source_ns']-40_000_000) > 2 or
            not 0 <= detected-event['admitted_ns'] <= 10_000_000 or
            not 0 <= first['ns']-detected <= 10_000_000 or
            any(r['depth_veto'] != (event if r['ns'] >= detected else None) for r in series) or
            any(r['rejection'] or r['normal_stop'] or r['stop_trigger_ns'] for r in series)):
        raise ValueError('unbound, delayed or superseded depth veto')
    return first


def verify_braking_lead(ramp, observed, detected, stopped):
    """The raised surface must belong to a lead still braking at exposure."""
    from m14_follow import ramp_clock_valid
    if not ramp_clock_valid(ramp):
        raise ValueError('incomplete lead deceleration clock')
    start, end = ramp[0], ramp[-1]
    offset = observed['frame'] - start['frame']
    if not (0 < offset < len(ramp)-1 and ramp[offset] is observed and
            start['ns'] < observed['ns'] <= detected < end['ns'] and
            59 <= start['speed']*3.6 <= 60 and abs(start['target_speed']-5.5) <= .05 and
            .05 < observed['target_speed'] <= start['target_speed']-.25 and
            end['target_speed'] <= .05 and all(row['target_speed'] <= .05 for row in stopped)):
        raise ValueError('expected an approaching, decelerating lead before standstill')
    return dict(onset_ns=start['ns'], lead_stopped_ns=end['ns'], duration_ns=end['ns']-start['ns'],
                gap_at_onset_m=start['gap'], lead_at_capture_mps=observed['target_speed'],
                onset_to_capture_ms=(observed['ns']-start['ns'])/1e6,
                onset_to_detection_ms=(detected-start['ns'])/1e6)


def evaluate(trial, metadata, target_gt, series, pairs, history, omitted, status):
    if (omitted or len(pairs) != 800 or len(series) != 8001 or not history or
            any(p['reason'] or p['candidate']['normal_stop'] for p in history) or
            any(b['frame'] != a['frame']+1 or abs(b['ns']-a['ns']-10_000_000) > 2
                for a, b in zip(series, series[1:]))):
        raise ValueError('incomplete or contaminated obstacle evidence')
    moving = metadata['classical']['name'] == 'flat-60-braking'
    if moving:
        from m14_follow import check_lead
        target = check_lead(metadata, target_gt, series)
        name = 'lead'
        binding = status['binding']
        if (int(binding['frame']) != series[0]['frame'] or
                binding.get('fixture_lead_actor') != str(metadata['targets'][name]['id'])):
            raise ValueError('unbound lead actor')
    else:
        target = check_target(metadata, target_gt, series)
        name = 'stopped-car'
    spec = metadata['targets'][name]
    timeline = {r['frame']: r for r in series}
    # Use every exposure after planning begins. No new plan is needed for
    # the exposure which causes the veto, so audit it here as well.
    start = history[0]['scene']['stamp'][2]
    images = {r['frame']: r for r in json_rows(trial/'metric-gt.jsonl')}
    checked = 0
    for frame in sorted(pairs):
        if frame < start:
            continue
        pair, image = pairs[frame], images[frame]
        if (image['rgb_pose'] != image['depth_pose'] or image['targets'] != target_gt[frame] or
                pair['depth']['frame'] != frame or pair['depth']['source_ns'] != timeline[frame]['ns']):
            raise ValueError('exposure geometry or time mismatch')
        depth = array(read_pixels(trial, pair['depth']))
        fit = projection(depth, horizon=120)
        if not fit:
            raise ValueError('unmeasured road before veto')
        checked += 1
        cell = first_raised_cell(depth, fit, horizon=120)
        if cell is not None:
            break
    else:
        return dict(passed=False, reason='no depth obstacle')
    first = verify_veto(series, pair, cell)
    pose = image['rgb_pose']
    camera = np.array(pose['location']), rotation(*pose['rotation'])
    actor = image['targets'][name]
    truth = bbox_geometry(spec, actor, camera, require_metric_range=False)
    if not truth or not visible_surface(trial, pair, truth['box'], camera, actor, spec):
        raise ValueError('raised cell does not establish visibility of the target')
    distance = float(truth['range_m'])
    near = 2 + cell
    gap = timeline[frame]['gap']
    matched = any(d['class_id'] == 2 and iou(d['box'], truth['box']) >= .30 for d in pair['detections'])
    v = 60/3.6
    required = 1 + v*.45 + v*v/3
    margin = min(gap, near+CAMERA_X-3.86) - required
    # Full-cell lower edge, plus half a metre for the depth surface
    # relative to the enclosing box. Never use this tolerance for braking.
    evidence = (math.isfinite(distance) and near-.5 <= distance <= near+1.5 and
                margin >= 0 and target['minimum_gap_m'] >= 1 and
                history[-1]['release_ns'] < first['protection_detection_ns'] and
                all(abs(r['cross']) <= .3 and abs(r['heading_deg']) <= 3 for r in series))
    source = dict(target=target, exposure_frame=frame, checked_exposures=checked, rgb_matched=matched,
                  depth_lower_m=near, visible_range_m=distance, gap_at_capture_m=gap,
                  reserved_margin_m=margin, admission_ns=pair['barrier_source_ns'])
    if moving:
        source['lead_braking'] = verify_braking_lead(
            series[5850:5961], timeline[frame], first['protection_detection_ns'], series[5961:])
        evidence = evidence and target['minimum_stopping_margin_m'] >= 0
    return protection_metrics(series, first, pair['source_ns'], 60, evidence, source)
