"""S01 obstacle oracle. Actor geometry is read only after the trial has closed."""
import math

import numpy as np

from audit_m11_localization import p95
from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH, array, bbox_geometry, iou, read_pixels, rotation
from evidence_io import json_rows
from m14_straight20 import STOP_NS
from m8_route_contract import REAR


def check_target(metadata, target_gt, series):
    station = {'s01-40-car': 445, 'flat-60-car': 700}.get(metadata['classical'].get('name'), 145)
    expected = dict(name='stopped-car', blueprint='vehicle.audi.a2', x_m=station, y_m=0)
    if (metadata['classical']['target'] != expected or set(metadata['targets']) != {'stopped-car'} or
            metadata['targets']['stopped-car']['type_id'] != expected['blueprint']):
        raise ValueError('S01 stopped-car fixture')
    # The bind snapshot can predate publication of the new actor. All
    # subsequent physical samples must have a target and an independent OBB gap.
    x, y, yaw = series[0]['ego_gt']
    ahead = expected['x_m'] - REAR[0]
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


def confirmed_plan(plan, track, root, trigger, sequence, *, pedestrian=False):
    """Only a selected, current obstacle candidate may start braking."""
    scene, candidate = plan['scene'], plan['candidate']
    frame, source = scene['stamp'][2:]
    # The planner stops for the first ranged person. A stationary car
    # requires a velocity estimate and at least four observations.
    if pedestrian:
        observed = (track['class'] == 0 and track['status'] in (0, 1) and track['counts'] > 0
                    and scene['corridor'][0] in (0, 1))
    else:
        observed = (track['class'] == 2 and track['status'] == 1 and track['counts'] >= 4
                    and scene['corridor'][0] == 1)
    return bool(observed and root and candidate and not plan['reason'] and candidate['normal_stop']
                and plan['limits'][9:11] == [1, 1]
                and track['identity'][1:3] == [frame, source] and track['relative']
                and candidate['sequence'] == sequence and source <= scene['times'][0] <= plan['release_ns']
                and plan['release_ns'] <= trigger < candidate['expiry_ns'] <= track['identity'][3]
                and root['request_ns'] == trigger and root['frame'] == frame and root['source_ns'] == source
                and trigger < root['expiry_ns'] <= candidate['expiry_ns'])


def visible_surface(trial, pair, box, camera, actor, target):
    # Projection alone cannot distinguish a visible surface from an occluder.
    # Test depth through the projected centre against the actor's bounding volume.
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


def verify_far_rechecks(trial, pairs, history, *, label_changes=()):
    """Reproject the original depth wherever an unexpired image ID disappeared."""
    scenes = {}
    for plan in history:
        if plan['scene']:
            scenes.setdefault(plan['scene']['stamp'][2], plan)
    verified = []
    pitch = math.radians(-5)
    previous, previous_ids = [], set()
    for frame, plan in scenes.items():
        scene = plan['scene']
        source = scene['stamp'][3]
        current = [t for t in scene['tracks'] if t['identity'][1:3] == [frame, source]]
        ids = {t['identity'][0] for t in scene['tracks']}
        detected = {t['identity'][0] for t in current}
        change = next((item for item in label_changes if item['frame'] == frame), None)
        replaced = change['old_id'] if change else None
        missing = previous_ids - detected - {replaced}
        cars = [t for t in current if t['class'] == 2 and t['counts']]
        following = (len(cars) == 1 and cars[0]['status'] == 1 and cars[0]['counts'] >= 4
                     and cars[0]['geometry'][2] >= .40)
        # A peripheral loss is retained on its original expiry. During
        # following, a new detection cannot replace or veto proof about
        # a disappeared ID. Account for every missing ID separately.
        def peripheral(t):
            left, _, right, _ = t['box']
            return t['reason'] == 3 and (left >= .56*WIDTH or right <= .44*WIDTH)
        eligible = missing - {t['identity'][0] for t in previous if following and peripheral(t)}
        if following and cars[0]['identity'][0] in previous_ids:
            # Duplicated labels must still be accounted for on their old
            # expiry. Only the independent far box can consume this scan.
            eligible -= {t['identity'][0] for t in previous if t['reason'] == 8
                         and t['class'] == 7 and t['identity'][0] in ids}
        for old in previous:
            track_id, _, acquired, expiry = old['identity']
            if track_id in ids or expiry <= plan['release_ns'] or track_id == replaced:
                continue
            x1, y1, x2, y2 = old['box']
            def covers(t):
                left, top, right, bottom = t['box']
                return (t['class'] in (2, 7) and t['identity'][1:3] == [frame, source]
                        and (t['status'] != 2 or t['reason'] == 3)
                        and left <= (x1+x2)/2 < right and top < y2 and y1 < bottom)
            expanded = False
            age = source - acquired
            if old['reason'] != 3 or old['counts'] or not 0 < age <= 150_000_000:
                raise ValueError('unexplained track loss')
            if old['class'] in (2, 7) and any(map(covers, current)):
                steps = (np.arange(9) + .5) / 9
                u = np.unique((x1 + (x2-x1)*(.35 + .30*steps)).astype(int))
                v = np.unique((y1 + (y2-y1)*(.40 + .35*steps)).astype(int))[:, None]
            elif (old['class'] in (0, 2, 7) and track_id in previous_ids
                  and (following or detected <= previous_ids | ({change['new_id']} if change else set()))
                  and eligible == {track_id}
                  and len(current) == len(pairs[frame]['detections'])):
                expanded = True
                bound = 3 if old['class'] == 0 else 8
                pad = math.ceil(FOCAL * bound * age / 1e9 / 25)
                lone_car = old['class'] in (2, 7) and len(previous) == 1 and not detected
                vertical = math.ceil(FOCAL * 4 * age / 1e9 / 25) if lone_car else pad
                left, top = math.floor(x1)-pad, math.floor(y1)-vertical
                right, bottom = math.ceil(x2)+pad, math.ceil(y2)+vertical
                if not (0 <= left < right <= WIDTH and 0 <= top < bottom <= HEIGHT
                        and (right-left)*(bottom-top) <= 32768):
                    raise ValueError('incomplete distance recheck region')
                u, v = np.arange(left, right), np.arange(top, bottom)[:, None]
            else:
                raise ValueError('unexplained track loss')
            image = array(read_pixels(trial, pairs[frame]['depth']))
            axial = (image[v, u, :3] @ [65536., 256., 1.]) * 1000 / 16777215
            forward = axial * (math.cos(pitch) - math.sin(pitch)*(HEIGHT/2 - v - .5)/FOCAL)
            ranges = np.hypot(forward, axial * (WIDTH/2 - u - .5)/FOCAL)
            if axial.size < 20 or np.any(axial >= 999.9) or np.any(axial <= 0):
                raise ValueError('missing depth at lost box')
            item = dict(frame=frame, track_id=track_id, rays=axial.size, nearest_m=float(np.min(ranges)))
            near = ranges <= 25
            if np.any(near):
                # The original box must be entirely distant. Only its padding
                # can intersect the still-visible, independently ranged lead.
                if not (expanded and old['class'] in (2, 7) and following):
                    raise ValueError('near depth at lost box')
                lead = cars[0]
                if lead['geometry'][8] != 2.7:
                    raise ValueError('no measured car at lost box')
                px, py, yaw = plan['capture_pose']['state'][:3]
                optical = (px+(1.6-REAR[0])*math.cos(yaw), py+(1.6-REAR[0])*math.sin(yaw))
                distance = math.dist(lead['geometry'][:2], optical)
                inside = (u >= math.floor(x1)) & (u < math.ceil(x2)) & (v >= math.floor(y1)) & (v < math.ceil(y2))
                left, top, right, bottom = lead['box']
                owned = (left <= u+.5) & (u+.5 < right) & (top <= v+.5) & (v+.5 < bottom)
                supported = owned & ~inside & (ranges >= distance-.30) & (ranges <= distance+2.7)
                if np.any(near & ~supported):
                    raise ValueError('unexplained near return at lost box')
                item.update(lead_rays=int(np.sum(near)), nearest_unoccupied_m=float(np.min(ranges[~near])))
            verified.append(item)
        previous, previous_ids = scene['tracks'], detected
    return verified


def evaluate_stop(trial, metadata, pairs, target_gt, series, history, tracking, roots, brake, stop_actuals, status,
                  *, following=None):
    rapid = metadata['classical']['name'] == 's01-40-braking'
    extended = rapid or metadata['classical']['name'] == 's01-40-car'
    pedestrian = metadata['classical']['name'] == 's01-20-crossing'
    if metadata['classical']['name'] == 's01-20-braking':
        if not following:
            raise ValueError('missing lead trajectory')
        name, category = 'lead', 2
        result = {k: following[k] for k in ('minimum_gap_m', 'final_gap_m', 'far_rechecks')}
    elif rapid:
        from m14_follow import check_lead
        name, category = 'lead', 2
        result = check_lead(metadata, target_gt, series)
    elif pedestrian:
        from m14_crossing import check_crossing
        name, category = 'pedestrian', 0
        result = check_crossing(metadata, target_gt, series, status['binding'], tracking['requested_stop_ns'])
    else:
        name, category = 'stopped-car', 2
        result = check_target(metadata, target_gt, series)
    if extended:
        from m14_follow import verify_vehicle_labels
        result['coincident_labels'] = verify_vehicle_labels(history, pairs, long_straight=True)
    if 'far_rechecks' not in result:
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
        truth = bbox_geometry(metadata['targets'][name], image['targets'][name],
                              camera, require_metric_range=False)
        if not truth:
            continue
        distance = float(truth['range_m'])
        event = dict(frame=frame, source_ns=source, from_launch_s=(source-origin)/1e9, range_m=distance, gap_m=timeline[frame]['gap'])
        if 'visible' not in events and visible_surface(trial, pair, truth['box'], camera,
                image['targets'][name], metadata['targets'][name]):
            events['visible'] = event
        detections = [d for d in pair['detections'] if d['class_id'] == category and iou(d['box'], truth['box']) >= .30]
        if detections:
            events.setdefault('rgb', event)
        if not 2 <= distance <= (80 if extended else 25) or pair['barrier_source_ns'] > trigger:
            continue
        events.setdefault('in_range', event)
        eligible += 1
        plan = plans.get(frame)
        track = next((t for t in plan['scene']['tracks'] if t['class'] == category and t['status'] in (0, 1)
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
            evidence = confirmed_plan(first_stop, track, roots.get(0), trigger, trigger_row['plan_sequence'],
                                      pedestrian=pedestrian)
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
    passed = (evidence and applied and decision > origin + (48_340_000_000 if extended else STOP_NS) and 0 <= response <= 230 and
              'visible' in events and events['visible']['source_ns'] <= events['metric']['source_ns'] <= decision
              and result['minimum_gap_m'] >= 1 and (not pedestrian or result['crossing']['passed']))
    return dict(result, passed=bool(passed), matched_stop_plan=evidence, events=events,
                first_stop_actuals=[stop_actuals[k] for k in sorted(stop_actuals)],
                eligible_exposures=eligible, matched_exposures=len(matched), longest_miss=longest,
                range_error_p95_m=p95(errors) if errors else None, first_causal_brake=brake,
                decision_to_brake_ms=response, first_metric_to_brake_ms=total,
                visible_to_brake_s=((brake['applied_ns'] - events['visible']['source_ns']) / 1e9
                                    if brake and 'visible' in events else None))
