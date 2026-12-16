"""S01 cruising and braking lead. Actor truth and projections are evaluation-only."""
import math
from statistics import mean

import numpy as np

from audit_m11_localization import p95
from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH, array, bbox_geometry, iou, read_pixels, rotation
from evidence_io import json_rows
from m14_obstacle import verify_far_rechecks
from m14_straight20 import FOLLOW_STOP_NS, STOP_NS
from m8_route_contract import REAR


def check_lead(metadata, target_gt, series):
    expected = dict(name='lead', blueprint='vehicle.audi.a2', x_m=31.5, y_m=0, speed_mps=3.6)
    config = metadata['classical']
    braking = config.get('name') == 's01-20-braking'
    rapid = config.get('name') in ('s01-40-braking', 'flat-60-braking')
    if config.get('name') == 'flat-60-braking':
        expected.update(x_m=320, speed_mps=5.5,
                        deceleration=dict(first_tick=5850, last_tick=5960, speed_mps=0))
    elif rapid:
        expected.update(x_m=148, speed_mps=5.5,
                        deceleration=dict(first_tick=5350, last_tick=5460, speed_mps=0))
    if braking:
        expected['deceleration'] = dict(first_tick=5080, last_tick=5440, speed_mps=0)
    if (config['target'] != expected or config.get('follow_s') != (None if rapid else [38.34, 48.34]) or
            set(metadata['targets']) != {'lead'} or metadata['targets']['lead']['type_id'] != expected['blueprint']
            or len(series) != (8001 if rapid else 6001) or set(target_gt) != {r['frame'] for r in series}):
        raise ValueError('S01 lead fixture')
    x, y, yaw = series[0]['ego_gt']
    c, s = math.cos(yaw), math.sin(yaw)
    previous = prescribed = expected['x_m']
    offsets, lateral, speeds, margins = [], [], [], []
    for tick, row in enumerate(series[1:], 1):
        actors = target_gt[row['frame']]
        if set(actors) != {'lead'} or row['gap'] is None or not math.isfinite(row['gap']):
            raise ValueError('missing S01 lead or gap')
        actor = actors['lead']
        px, py = actor['pose']['location'][:2]
        vx, vy = actor['velocity_ue'][:2]
        station = (px-x)*c - (py+y)*s + REAR[0]
        forward = vx*c - vy*s
        commanded = expected['speed_mps']
        if script := expected.get('deceleration'):
            length = script['last_tick'] - script['first_tick']
            commanded *= 1 - min(length, max(0, tick-script['first_tick']))/length
        prescribed += commanded*.01
        # Allow initial suspension settling. Test positions as well as velocity
        # to reject a frozen or teleported actor with plausible velocity fields.
        if not (abs(station-previous-forward*.01) <= .001 and abs(vx*s+vy*c) <= .05 and
                abs(forward-commanded) <= (.10 if tick <= 300 else .05) and
                row['target_speed'] == math.hypot(vx, vy)):
            raise ValueError(f'S01 lead motion at tick {tick}')
        previous = station
        offsets.append(abs(station-prescribed))
        lateral.append(abs((px-x)*s + (py+y)*c))
        speeds.append(forward)
        v = max(0., row['speed'])
        # Independent physical margin, even if the front vehicle stopped
        # advancing. Charge the full 200 ms scene lifetime on every sample.
        margins.append(row['gap'] - (1 + v*(.25+.20) + v*v/(3 if rapid else 2)))
    if max(offsets) > .30 or max(lateral) > .30:
        raise ValueError('S01 lead displaced from prescribed path')
    gaps = [r['gap'] for r in series[1:]]
    return dict(samples=len(gaps), max_position_error_m=max(offsets), max_lateral_error_m=max(lateral),
                lead_mean_mps=mean(speeds), minimum_gap_m=min(gaps), final_gap_m=gaps[-1],
                minimum_stopping_margin_m=min(margins))


def score_window(series, origin):
    start, end = origin + FOLLOW_STOP_NS - 10_000_000_000, origin + FOLLOW_STOP_NS
    window = [r for r in series if start <= r['ns'] < end]
    if len(window) != 1000:
        raise ValueError('incomplete S01 follow window')
    gaps = [r['gap'] for r in window]
    mae = mean(abs(r['speed'] - r['target_speed']) for r in window)
    drift = gaps[-1] - gaps[0]
    # Ground-truth OBB spacing includes the planner's uncertainty reserve.
    error = p95([abs(r['gap'] - (1 + 3.6*r['target_speed'])) for r in window])
    return dict(samples=len(window), speed_mae_mps=mae, mean_speed_mps=mean(r['speed'] for r in window),
                gap_p95_m=p95(gaps), gap_error_p95_m=error, gap_change_m=drift,
                passed=mae <= .25 and abs(drift) <= 2.5 and error <= 2.5)


def selected_track(plan, now, detections, yaw):
    """Require a current speed-bearing vehicle track behind the applied limit."""
    candidate, scene = plan['candidate'], plan['scene']
    limits = plan['limits']
    frame, source = scene['stamp'][2:]
    if (plan['reason'] or not candidate or candidate['normal_stop'] or limits[9:11] != [1, 0]
            or limits[8] < .40 or scene['corridor'][0] != 1 or
            not source <= scene['times'][0] <= plan['release_ns'] <= now < candidate['expiry_ns']):
        return None
    for t in scene['tracks']:
        vx, vy = t['geometry'][2:4]
        if (t['class'] == 2 and t['status'] == 1 and t['counts'] >= 4 and t['relative']
                and t['identity'][1:3] == [frame, source] and t['identity'][3] >= candidate['expiry_ns']
                and abs(vx*math.cos(yaw)+vy*math.sin(yaw)-limits[8]) <= .002
                and any(iou(t['box'], d['box']) > .99 for d in detections)):
            return t
    return None


def verify_detections(pairs, *tracks):
    for track in tracks:
        exposure = pairs[track['identity'][1]]
        if (exposure['source_ns'] != track['identity'][2] or
                not any(d['class_id'] == track['class'] and d['box'] == track['box']
                        for d in exposure['detections'])):
            raise ValueError('vehicle label without original detection')


def verify_label_changes(history, pairs):
    """Every new ID carrying a motion fit must explain that fit with the previous physical surface."""
    scenes = {p['scene']['stamp'][2]: p['scene'] for p in history if p['scene']}
    changes = []
    previous = None
    for frame, scene in scenes.items():
        if previous:
            old_ids = {t['identity'][0] for t in previous['tracks']}
            for current in scene['tracks']:
                new_id = current['identity'][0]
                if new_id in old_ids or current['counts'] < 2:
                    continue
                old = [t for t in previous['tracks'] if t['counts']]
                if (len(old) != 1 or sum(t['counts'] > 0 for t in scene['tracks']) != 1
                        or any(s['corridor'][0] != 1 for s in (previous, scene))):
                    raise ValueError('ambiguous vehicle label change')
                prior = old[0]
                age = scene['stamp'][3] - previous['stamp'][3]
                x, y, vx, vy = prior['geometry'][:4]
                error = math.dist((x+vx*age/1e9, y+vy*age/1e9), current['geometry'][:2])
                overlap = iou(prior['box'], current['box'])
                if ({prior['class'], current['class']} != {2, 7} or prior['counts'] < 3
                        or current['counts'] != min(5, prior['counts']+1) or prior['status'] != 1
                        or current['status'] != 1 or prior['identity'][1:3] != previous['stamp'][2:]
                        or current['identity'][1:3] != scene['stamp'][2:] or not 0 < age <= 150_000_000
                        or not vx >= .40 or not overlap >= .90 or not error <= .15):
                    raise ValueError('invalid vehicle motion history')
                verify_detections(pairs, prior, current)
                changes.append(dict(frame=frame, old_id=prior['identity'][0], new_id=new_id,
                                    new_class=current['class'], surface_error_m=error, iou=overlap))
        previous = scene
    return changes


def duplicate_car_loss(scene, prior, pairs):
    """Both IDs must originate in the same pair before association changes."""
    if (not prior or len(scene['tracks']) != 2 or len(prior['tracks']) != 2
            or scene['status'] != 0 or prior['status'] != 0 or prior['corridor'][0] != 1
            or scene['corridor'][0] != 1 or scene['corridor'][2] != scene['corridor'][7]):
        raise ValueError('unconfirmed duplicate car depth')
    current, lost = scene['tracks']
    earlier = {t['identity'][0]: t for t in prior['tracks']}
    new = earlier.get(current['identity'][0])
    old = earlier.get(lost['identity'][0])
    frame, source = scene['stamp'][2:]
    last_frame, last = prior['stamp'][2:]
    if (not old or not new or new is old or any(t['class'] != 2 for t in (new, old, current, lost))
            or old['identity'][1:3] != [last_frame, last] or new['identity'][1:3] != [last_frame, last]
            or current['identity'][1:3] != [frame, source] or lost['identity'] != old['identity']
            or old['status'] != 1 or old['counts'] < 4 or lost['status'] != 2 or lost['reason'] != 11
            or any(old[k] != lost[k] for k in ('geometry', 'box', 'counts'))
            or lost['identity'][3] != last+200_000_000 or not 0 < source-last <= 150_000_000
            or new['status'] or new['counts'] != 1 or current['status'] or current['counts'] != 2):
        raise ValueError('unconfirmed duplicate car identities')
    verify_detections(pairs, old, new, current)
    x, y, vx, vy = old['geometry'][:4]
    dt = (source-last)/1e9
    overlap = min(iou(old['box'], t['box']) for t in (new, current))
    residual = max(math.dist((x, y), new['geometry'][:2]),
                   math.dist((x+vx*dt, y+vy*dt), current['geometry'][:2]))
    if not (overlap >= .90 and residual <= .15 and math.hypot(vx, vy) < .40):
        raise ValueError('unconfirmed duplicate car surface')
    return dict(frame=frame, lost_car_frame=last_frame, iou=overlap, surface_error_m=residual)


def verify_vehicle_labels(history, pairs, *, long_straight=False):
    """Recheck coincident car/truck labels from the recorded detections and surfaces."""
    scenes = {p['scene']['stamp'][2]: p['scene'] for p in history if p['scene']}
    checked = []
    previous = None
    last = None
    for frame, scene in scenes.items():
        prior, last = last, scene
        if any(t['reason'] == 11 for t in scene['tracks']):
            if not long_straight:
                raise ValueError('unexpected duplicate car scope')
            checked.append(duplicate_car_loss(scene, prior, pairs))
            previous = None
            continue
        marked = [t for t in scene['tracks'] if t['reason'] == 8]
        if not marked:
            previous = None
            continue
        ranged = [t for t in scene['tracks'] if t['counts']]
        if len(marked) != 1 or len(ranged) != 2 or scene['corridor'][0] != 1:
            raise ValueError('ambiguous vehicle labels')
        truck = marked[0]
        car = next(t for t in ranged if t is not truck)
        source = scene['stamp'][3]
        truck_id, old_frame, old_source, expiry = truck['identity']
        age = source - old_source
        x, y, vx, vy = car['geometry'][:4]
        error = math.dist((x-vx*age/1e9, y-vy*age/1e9), truck['geometry'][:2])
        overlap = iou(car['box'], truck['box'])
        same_pair = (car['identity'][0], truck_id, old_frame, old_source, expiry, truck['counts'], truck['geometry'], truck['box'])
        speed_ok = (-.4 <= vx <= 8. and abs(vy)*.15 <= .15) if long_straight else vx >= .4
        motion = {}
        if long_straight and truck['counts'] >= 3:
            tx, ty, tvx, tvy = truck['geometry'][:4]
            residual = math.hypot(vx-tvx, vy-tvy)*.15
            forward = math.dist((tx+tvx*age/1e9, ty+tvy*age/1e9), (x, y))
            half = age/2e9
            midpoint = math.dist((tx+tvx*half, ty+tvy*half), (x-vx*half, y-vy*half))
            if (previous is None or previous[:2] != same_pair[:2] or
                    (not age and truck['status'] != 1) or not residual <= .15 or not midpoint <= .15):
                raise ValueError('independent vehicle motion')
            motion = dict(motion_residual_m=residual, forward_error_m=forward, midpoint_error_m=midpoint)
        if (truck['class'] != 7 or not truck['counts'] or car['class'] != 2 or car['status'] != 1 or
                car['counts'] < 4 or car['identity'][1:3] != [frame, source] or
                not speed_ok or
                not 0 <= age <= 150_000_000 or not overlap >= .90 or not error <= .15 or
                (age and (truck['status'] != 2 or previous != same_pair)) or
                (not age and (old_frame != frame or truck['status'] == 2))):
            raise ValueError('unconfirmed vehicle surface')
        verify_detections(pairs, car, truck)
        checked.append(dict(frame=frame, truck_frame=old_frame, iou=overlap, surface_error_m=error, **motion))
        previous = same_pair if not age else None
    return checked


def verify_depth_losses(trial, pairs, history):
    """A single empty detection can support braking, never speed tracking."""
    verified = {}
    previous = None
    for plan in history:
        scene = plan['scene']
        if not scene:
            previous = None
            continue
        frame, source = scene['stamp'][2:]
        for track in scene['tracks']:
            if track['reason'] != 9:
                continue
            limits, candidate = plan['limits'], plan['candidate']
            if (len(scene['tracks']) != 1 or pairs[frame]['detections'] or track['status'] != 2
                    or track['class'] != 2 or track['counts'] < 4 or track['relative']
                    or scene['corridor'][0] != 2 or scene['corridor'][2] != scene['corridor'][7]
                    or not track['identity'][2] < source <= plan['release_ns'] < track['identity'][3]):
                raise ValueError('unverified loss of a moving car')
            if not plan['reason']:
                age = (plan['release_ns']-source)/1e9
                if (limits[8:11] != [0, 1, 0] or limits[5] > limits[4]-.30-8*age+1e-8
                        or limits[5]-8*.25 < 1+limits[7] or not candidate
                        or candidate['target_mps'] >= plan['pose']['state'][3]):
                    raise ValueError('velocity credit or inadequate braking for an unclassified surface')
            if frame in verified:
                continue
            if not previous or previous['corridor'][0] != 1 or len(previous['tracks']) != 1:
                raise ValueError('missing prior vehicle')
            old = previous['tracks'][0]
            if (old['status'] != 1 or old['identity'][1:3] != previous['stamp'][2:] or
                    any(track[k] != old[k] for k in ('identity', 'geometry', 'box', 'class', 'counts'))):
                raise ValueError('stale track renewed or replaced')
            verify_detections(pairs, old)
            dt = (source-old['identity'][2])/1e9
            x, y, vx, vy = old['geometry'][:4]
            left, top, right, bottom = old['box']
            steps = (np.arange(9)+.5)/9
            u = (left+(right-left)*(.35+.30*steps)).astype(int)
            v = (top+(bottom-top)*(.40+.35*steps)).astype(int)
            pixels = array(read_pixels(trial, pairs[frame]['depth']))
            depth = (pixels[v[:, None], u, :3] @ [65536., 256., 1.])*1000/16777215
            pitch = math.radians(-5)
            f = math.cos(pitch)-math.sin(pitch)*(HEIGHT/2-v-.5)/FOCAL
            l = (WIDTH/2-u-.5)/FOCAL
            ranges = np.hypot(depth*f[:, None], depth*l)
            axial = float(np.median(depth))
            dx, dy = 1.6-REAR[0]+axial*f[4], axial*l[4]-7.6293945e-8
            px, py, yaw = plan['capture_pose']['state'][:3]
            surface = (px+dx*math.cos(yaw)-dy*math.sin(yaw), py+dx*math.sin(yaw)+dy*math.cos(yaw))
            error = math.dist(surface, (x+vx*dt, y+vy*dt))
            if not (0 < dt <= .15 and vx >= .40 and len(set(u)) == len(set(v)) == 9
                    and np.min(ranges) >= 2 and np.max(ranges) <= 25 and np.ptp(depth) <= .30
                    and 0 <= dx-scene['corridor'][2] < 1 and error <= .15):
                raise ValueError('unsupported depth continuity')
            verified[frame] = dict(frame=frame, surface_error_m=error, depth_span_m=float(np.ptp(depth)))
        previous = scene
    return list(verified.values())


def evaluate_follow(trial, metadata, pairs, target_gt, series, history, tracking):
    result = check_lead(metadata, target_gt, series)
    changes = result['label_changes'] = verify_label_changes(history, pairs)
    result['depth_confirmed_losses'] = verify_depth_losses(trial, pairs, history)
    result['far_rechecks'] = verify_far_rechecks(trial, pairs, history, label_changes=changes)
    result['coincident_labels'] = verify_vehicle_labels(history, pairs)
    origin = tracking['motion_origin_ns']
    end = origin + FOLLOW_STOP_NS
    start = end - 10_000_000_000
    score = result['window'] = score_window(series, origin)
    # Match raw RGB detections against independently projected actor geometry
    # at capture. The controller never sees these labels.
    exposures = {}
    for image in json_rows(trial/'metric-gt.jsonl'):
        frame = image['frame']
        pair = pairs[frame]
        if not origin + STOP_NS <= pair['source_ns'] < end:
            continue
        if image['rgb_pose'] != image['depth_pose'] or image['targets'] != target_gt[frame] or frame in exposures:
            raise ValueError('S01 lead exposure geometry')
        pose = image['rgb_pose']
        camera = np.array(pose['location']), rotation(*pose['rotation'])
        truth = bbox_geometry(metadata['targets']['lead'], image['targets']['lead'], camera)
        if truth:
            detections = [d for d in pair['detections'] if d['class_id'] == 2 and iou(d['box'], truth['box']) >= .30]
            exposures[frame] = (float(truth['range_m']), detections)
    plans = {p['candidate']['sequence']: p for p in history if p['candidate'] and not p['reason']}
    matched, ranges, velocities = set(), {}, []
    first, reduction = None, None
    yaw = series[0]['ego_gt'][2]
    for r in series:
        if not origin + STOP_NS <= r['ns'] < end or not r['normal']:
            continue
        plan = plans.get(r['plan_sequence'])
        if not plan:
            continue
        frame = plan['scene']['stamp'][2]
        if frame not in exposures:
            continue
        distance, detections = exposures[frame]
        track = selected_track(plan, r['ns'], detections, yaw)
        if not track:
            continue
        event = dict(frame=frame, from_launch_s=(r['ns']-origin)/1e9, gap_m=r['gap'],
                     plan_sequence=r['plan_sequence'], lead_mps=plan['limits'][8])
        if not first:
            first = event
        if not reduction and plan['candidate']['target_mps'] < 19/3.6 and r['selected_speed'] < 19/3.6:
            reduction = event
        if r['ns'] < start:
            continue
        matched.add(r['frame'])
        velocities.append(abs(plan['limits'][8] - r['target_speed']))
        x, y, angle = plan['capture_pose']['state'][:3]
        baseline = 1.6 - REAR[0]
        optical = (x+baseline*math.cos(angle), y+baseline*math.sin(angle))
        ranges[frame] = abs(math.dist(track['geometry'][:2], optical) - distance)
    result.update(first_selected=first, speed_reduction=reduction, matched_samples=len(matched),
                  matched_exposures=len(ranges), range_error_p95_m=p95(list(ranges.values())) if ranges else None,
                  velocity_error_p95_mps=p95(velocities) if velocities else None)
    result['passed'] = bool(first and reduction and reduction['from_launch_s'] < 38.34
                            and len(matched) == score['samples'] and score['passed']
                            and result['minimum_stopping_margin_m'] >= 0)
    return result


def braking_response(series, tracking, obstacle, status, actor_id):
    """Bind braking to the observed lead, after the entire fixed cruise window."""
    first, last = series[5080], series[5440]
    decision = obstacle['events'].get('decision')
    origin = first['ns']
    trigger = tracking['requested_stop_ns']
    window = [r for r in series[5081:] if r['ns'] < trigger]
    # A 0.25 m/s change exceeds both the cruise MAE limit and fixture jitter.
    slower = next((r for r in window if r['speed'] <= first['speed']-.25), None)
    lead_slower = next((r for r in window if r['target_speed'] <= first['target_speed']-.25), None)
    pressure = next((r for r in window if r['pressure_pa'] >= 45_000), None)
    bound = status['binding']
    valid = bool(origin >= tracking['motion_origin_ns'] + FOLLOW_STOP_NS and
                 int(bound['frame']) == series[0]['frame'] and bound.get('fixture_lead_actor') == str(actor_id) and
                 decision and decision['source_ns'] > origin and decision['release_ns'] <= trigger and
                 lead_slower and slower and lead_slower['ns'] <= slower['ns'] and
                 all(r['target_speed'] <= .05 for r in series[5440:]) and
                 all(r['speed'] <= 3.6 + 1/3.6 for r in window) and
                 all(r['stationary'] for r in series[-100:]))
    def delay(row):
        return (row['ns']-origin)/1e6 if row else None
    return dict(passed=valid, onset_ns=origin, lead_stopped_ns=last['ns'], gap_at_onset_m=first['gap'],
                initial_ego_mps=first['speed'], initial_lead_mps=first['target_speed'],
                lead_reduction_ms=delay(lead_slower), ego_reduction_ms=delay(slower),
                first_pressure_ms=delay(pressure), stop_request_ms=(trigger-origin)/1e6 if decision else None,
                final_gap_m=series[-1]['gap'])


def ramp_clock_valid(ramp):
    if len(ramp) != 111:
        return False
    # Require one clock throughout the 110 intervals. CARLA accumulates
    # a float32 fixed step. Subtracting two timestamps independently
    # rounded to integer ns contributes at most 1 ns to each offset.
    begin = ramp[0]
    return any(all(row['frame'] == begin['frame'] + i and
                   abs(row['ns'] - begin['ns'] - i*step) <= 1
                   for i, row in enumerate(ramp))
               for step in (10_000_000, float(np.float32(.01))*1e9))


def rapid_response(series, tracking, obstacle, status, actor_id):
    """High-speed approach and sudden braking, without a paced-follow window."""
    begin, end = series[5350], series[5460]
    ramp = series[5350:5461]
    clock_ok = ramp_clock_valid(ramp)
    origin = begin['ns']
    decision = obstacle['events'].get('decision')
    root = tracking['requested_stop_ns']
    binding = status['binding']
    window = series[5351:]
    lead_slower = next((r for r in window if r['target_speed'] <= begin['target_speed']-.25), None)
    slower = next((r for r in window if r['speed'] <= begin['speed']-.25), None)
    pressure = next((r for r in window if r['pressure_pa'] >= 45_000), None)
    def delay(row):
        return (row['ns']-origin)/1e6 if row else None
    passed = bool(origin >= tracking['motion_origin_ns'] + FOLLOW_STOP_NS and
                  int(binding['frame']) == series[0]['frame'] and binding.get('fixture_lead_actor') == str(actor_id) and
                  39 <= begin['speed']*3.6 <= 40 and abs(begin['target_speed']-5.5) <= .05 and
                  clock_ok and
                  all(r['target_speed'] <= .05 for r in series[5460:]) and
                  decision and origin < decision['source_ns'] <= decision['release_ns'] <= root and
                  obstacle['minimum_stopping_margin_m'] >= 0 and lead_slower and slower and pressure and
                  lead_slower['ns'] <= slower['ns'] and all(r['stationary'] for r in series[-100:]))
    return dict(passed=passed, onset_ns=origin, lead_stopped_ns=end['ns'], gap_at_onset_m=begin['gap'],
                lead_intervals=len(ramp)-1, lead_duration_ns=end['ns']-origin, lead_clock_valid=clock_ok,
                initial_ego_mps=begin['speed'], initial_lead_mps=begin['target_speed'],
                lead_reduction_ms=delay(lead_slower), ego_reduction_ms=delay(slower),
                first_pressure_ms=delay(pressure), stop_request_ms=(root-origin)/1e6 if decision else None,
                final_gap_m=series[-1]['gap'])
