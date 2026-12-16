"""S01 stopped-car oracle. Actor geometry is read only after the trial has closed."""
import math

import numpy as np

from audit_m11_localization import p95
from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH, array, bbox_geometry, iou, read_pixels, rotation
from evidence_io import json_rows
from m14_straight20 import STOP_NS
from m8_route_contract import REAR


def check_target(metadata, target_gt, series):
    expected = dict(name='stopped-car', blueprint='vehicle.audi.a2', x_m=145, y_m=0)
    if (metadata['classical']['target'] != expected or set(metadata['targets']) != {'stopped-car'} or
            metadata['targets']['stopped-car']['type_id'] != expected['blueprint']):
        raise ValueError('S01 stopped-car fixture')
    # The bind snapshot can predate publication of the new actor. All 4500
    # subsequent physical samples must have a target and an independent OBB gap.
    x, y, yaw = series[0]['ego_gt']
    ahead = 145 - REAR[0]
    spawn = (x + ahead*math.cos(yaw), -y - ahead*math.sin(yaw))
    offsets = []
    for row in series[1:]:
        targets = target_gt[row['frame']]
        if (set(targets) != {'stopped-car'} or row['gap'] is None or not math.isfinite(row['gap'])
                or not 0 <= row['target_speed'] <= .05):
            raise ValueError('missing or moving S01 stopped car')
        offsets.append(math.dist(spawn, targets['stopped-car']['pose']['location'][:2]))
    if not max(offsets) <= .05:
        raise ValueError('incorrect stopped-car station')
    return dict(max_position_error_m=max(offsets), samples=len(offsets),
                minimum_gap_m=min(r['gap'] for r in series[1:]), final_gap_m=series[-1]['gap'])


def confirmed_plan(plan, track, root, trigger, sequence):
    """Only a selected, current stopped-object candidate may start braking."""
    scene, candidate = plan['scene'], plan['candidate']
    frame, source = scene['stamp'][2:]
    return bool(root and candidate and not plan['reason'] and candidate['normal_stop']
                and plan['limits'][9:11] == [1, 1] and scene['corridor'][0] == 1
                and track['class'] == 2 and track['status'] == 1 and track['counts'] >= 4
                and track['identity'][1:3] == [frame, source] and track['relative']
                and candidate['sequence'] == sequence and source <= scene['times'][0] <= plan['release_ns']
                and plan['release_ns'] <= trigger < candidate['expiry_ns'] <= track['identity'][3]
                and root['request_ns'] == trigger and root['frame'] == frame and root['source_ns'] == source
                and trigger < root['expiry_ns'] <= candidate['expiry_ns'])


def visible_surface(trial, pair, box, camera, actor, target):
    # Projection alone cannot distinguish a visible surface from an occluder.
    # Test depth through the projected centre against the car's bounding volume.
    image = array(read_pixels(trial, pair['depth']))
    x1, y1, x2, y2 = box
    u, v = int((x1+x2)/2), int((y1+y2)/2)
    b, g, r = map(int, image[v, u, :3])
    axial = (r + 256*g + 65536*b) * 1000 / 16777215
    ray = np.array([1., (u+.5-WIDTH/2)/FOCAL, (HEIGHT/2-v-.5)/FOCAL])
    hit = camera[0] + camera[1] @ (ray * axial)
    axes = rotation(*actor['pose']['rotation'])
    center = np.array(actor['pose']['location']) + axes @ target['center']
    local = (axes @ rotation(*target['rotation'])).T @ (hit - center)
    return np.all(np.abs(local) <= np.array(target['extent']))


def verify_far_rechecks(trial, pairs, history):
    """Reproject the original depth wherever an unexpired image ID disappeared."""
    scenes = {}
    for plan in history:
        if plan['scene']:
            scenes.setdefault(plan['scene']['stamp'][2], plan)
    verified = []
    pitch = math.radians(-5)
    previous = []
    for frame, plan in scenes.items():
        scene = plan['scene']
        source = scene['stamp'][3]
        current = scene['tracks']
        ids = {t['identity'][0] for t in current}
        for old in previous:
            track_id, _, acquired, expiry = old['identity']
            if track_id in ids or expiry <= plan['release_ns']:
                continue
            x1, y1, x2, y2 = old['box']
            def covers(t):
                left, top, right, bottom = t['box']
                return (t['class'] in (2, 7) and t['identity'][1:3] == [frame, source]
                        and (t['status'] != 2 or t['reason'] == 3)
                        and left <= (x1+x2)/2 < right and top < y2 and y1 < bottom)
            if (old['reason'] != 3 or old['counts'] or old['class'] not in (2, 7) or
                    not 0 < source - acquired <= 150_000_000 or not any(map(covers, current))):
                raise ValueError('unexplained track loss')
            # Use distinct pixel centres, including every ray of a small box.
            steps = (np.arange(9) + .5) / 9
            u = np.unique((x1 + (x2-x1)*(.35 + .30*steps)).astype(int))
            v = np.unique((y1 + (y2-y1)*(.40 + .35*steps)).astype(int))[:, None]
            image = array(read_pixels(trial, pairs[frame]['depth']))
            axial = (image[v, u, :3] @ [65536., 256., 1.]) * 1000 / 16777215
            forward = axial * (math.cos(pitch) - math.sin(pitch)*(HEIGHT/2 - v - .5)/FOCAL)
            ranges = np.hypot(forward, axial * (WIDTH/2 - u - .5)/FOCAL)
            if axial.size < 20 or np.any(axial >= 999.9) or np.min(ranges) <= 25:
                raise ValueError('missing or near depth at lost box')
            verified.append(dict(frame=frame, track_id=track_id, rays=axial.size,
                                 nearest_m=float(np.min(ranges))))
        previous = current
    return verified


def evaluate_stop(trial, metadata, pairs, target_gt, series, history, tracking, roots, brake, stop_actuals):
    result = check_target(metadata, target_gt, series)
    result['far_rechecks'] = verify_far_rechecks(trial, pairs, history)
    origin = tracking['motion_origin_ns']
    trigger = tracking['requested_stop_ns']
    plans = {p['scene']['stamp'][2]: p for p in history if p['scene'] and p['release_ns'] <= trigger}
    first_stop = next((p for p in history if not p['reason'] and p['candidate'] and p['candidate']['normal_stop']), None)
    decision = first_stop['release_ns'] if first_stop else None
    events = {}
    errors = []
    matched = {}
    eligible = longest = missed = 0
    timeline = {row['frame']: row for row in series}
    for image in json_rows(trial/'metric-gt.jsonl'):
        frame = image['frame']
        pair = pairs[frame]
        source = pair['source_ns']
        if source > trigger:
            break
        if image['rgb_pose'] != image['depth_pose'] or image['targets'] != target_gt[frame]:
            raise ValueError('S01 exposure geometry mismatch')
        pose = image['rgb_pose']
        camera = np.array(pose['location']), rotation(*pose['rotation'])
        truth = bbox_geometry(metadata['targets']['stopped-car'], image['targets']['stopped-car'],
                              camera, require_metric_range=False)
        if not truth:
            continue
        distance = float(truth['range_m'])
        event = dict(frame=frame, source_ns=source, from_launch_s=(source-origin)/1e9, range_m=distance, gap_m=timeline[frame]['gap'])
        if 'visible' not in events and visible_surface(trial, pair, truth['box'], camera,
                image['targets']['stopped-car'], metadata['targets']['stopped-car']):
            events['visible'] = event
        detections = [d for d in pair['detections'] if d['class_id']==2 and iou(d['box'], truth['box']) >= .30]
        if detections:
            events.setdefault('rgb', event)
        if not 2 <= distance <= 25 or pair['barrier_source_ns'] > trigger:
            continue
        events.setdefault('in_range', event)
        eligible += 1
        plan = plans.get(frame)
        track = next((t for t in plan['scene']['tracks'] if t['class']==2 and t['status'] in (0, 1)
                      and t['identity'][1:3]==[frame, source] and t['relative'] and
                      any(iou(t['box'], d['box']) > .99 for d in detections)), None) if plan else None
        if not track:
            missed += 1
            longest = max(longest, missed)
            continue
        missed = 0
        matched[frame] = track
        # Surface and capture pose are online estimates. Use the original
        # camera offset from the rear axle, not the later decision pose.
        x, y, yaw = plan['capture_pose']['state'][:3]
        baseline = 1.6 - REAR[0]
        optical = (x+baseline*math.cos(yaw), y+baseline*math.sin(yaw))
        estimated = math.dist(track['geometry'][:2], optical)
        errors.append(abs(estimated-distance))
        events.setdefault('metric', dict(event, estimate_m=estimated, admitted_ns=plan['scene']['times'][0]))
    trigger_row = next(r for r in series if r['ns'] >= trigger)
    evidence = False
    if first_stop and brake:
        frame = first_stop['scene']['stamp'][2]
        track = matched.get(frame)
        if track:
            evidence = confirmed_plan(first_stop, track, roots.get(0), trigger, trigger_row['plan_sequence'])
            events['decision'] = dict(frame=frame, release_ns=decision, track_id=track['identity'][0],
                                      gap_at_request_m=trigger_row['gap'], source_ns=track['identity'][2],
                                      observations=track['counts'], plan_sequence=first_stop['candidate']['sequence'])
    response = (brake['applied_ns'] - decision) / 1e6 if brake and decision else None
    total = ((brake['applied_ns'] - events['metric']['source_ns']) / 1e6
             if brake and 'metric' in events else None)
    if brake:
        root = roots.get(brake['root_sequence'])
        if (not root or root['frame'] != brake['source_frame'] or
                not root['request_ns'] <= brake['applied_ns'] < root['expiry_ns'] or
                timeline[brake['frame']]['ns'] != brake['applied_ns']):
            raise ValueError('brake without matching stop request')
    applied = (set(stop_actuals) == {0, 1, 2} and brake and
               all(trigger <= e['applied_ns'] <= brake['applied_ns'] for e in stop_actuals.values()))
    passed = (evidence and applied and decision > origin + STOP_NS and 0 <= response <= 230 and
              'visible' in events and events['visible']['source_ns'] <= events['metric']['source_ns'] <= decision
              and result['minimum_gap_m'] >= 1)
    return dict(result, passed=bool(passed), matched_stop_plan=evidence, events=events,
                first_stop_actuals=[stop_actuals[k] for k in sorted(stop_actuals)],
                eligible_exposures=eligible, matched_exposures=len(matched), longest_miss=longest,
                range_error_p95_m=p95(errors) if errors else None, first_causal_brake=brake,
                decision_to_brake_ms=response, first_metric_to_brake_ms=total,
                visible_to_brake_s=((brake['applied_ns'] - events['visible']['source_ns']) / 1e9
                                    if brake and 'visible' in events else None))
