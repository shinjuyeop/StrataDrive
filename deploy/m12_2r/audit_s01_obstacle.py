"""Check identity and original deadlines from the camera receipt to the first stop lease."""
import csv
import json
import math
from pathlib import Path
from audit_s01_wall import rows, require


def confirmed_history(frames, exposures, frame, minimum):
    """Match consecutive camera exposures, including a full five-sample fit."""
    window = frames[-minimum:]
    if (len(window) != minimum or window[-1] != frame or
            any(n not in exposures for n in window) or
            any(b <= a for a, b in zip(window, window[1:]))):
        return False
    tracks = [exposures[n] for n in window]
    return (all(1 <= t['observations'] <= 5 for t in tracks) and
            all(b['observations'] == min(5, a['observations']+1) and
                0 < b['source_ns']-a['source_ns'] <= 150_000_000
                for a, b in zip(tracks, tracks[1:])))


def decision(run, *, crossing=False):
    with (run / 'nx/central-1.events.csv').open() as stream:
        events = [r for r in csv.DictReader(stream) if r['event'] in
                  ('carla-ai-stop', 'normal-stop-requested', 'stop-root-issued')]
    require([r['event'] for r in events[:3]] ==
            ['carla-ai-stop', 'normal-stop-requested', 'stop-root-issued'] and
            all(r['event'] == 'stop-root-issued' for r in events[3:]), 'missing or duplicate stop')
    trigger = int(events[0]['ns'])
    issue = int(events[2]['value'])
    gateway = json.loads((run / 'nx/central-1.json').read_text())
    start = gateway['normal_stop_started']
    require(gateway['pass'] and gateway['orderly_stop'] and
            0 < start <= trigger <= int(events[1]['ns']) <= issue < gateway['normal_stop_complete'],
            'stop lifecycle')
    stops = [r for r in rows(run / 'nx/live-plan.jsonl') if r.get('stop_sent')]
    require(len(stops) == 1, 'expected a single terminal dispatch')
    row = stops[0]
    ref = row['stop_reference']
    epoch, frame, source, release, expiry, native, seq, model, scene, end, force = ref[:11]
    checked, ack = row['dispatch_check']
    require(row['active_stop'] and not row['active_reference'] and row['active_offered'] and
            row['active_pose_frame'] >= frame and [epoch, frame, source] == [row['pose'][0], *row['pose'][2:]]
            and row['native_metric_ack'] == ack and row['timely_selection'][0] == 1 and
            row['scene'][-1] == scene and row['force'][2] == force and model == ref[16] == 0 and
            row['slot'] == release <= row['ready'] <= native == row['native_decision'] <= release+10_000_000 and
            native <= row['observed'] <= checked <= row['dispatch_ns'] <= start and
            checked < min(expiry, row['force'][3], release+50_000_000) and
            end == row['scene_expiry'] == scene+200_000_000 and expiry == min(end, release+80_000_000) and
            int(events[0]['value']) == seq == row['classical']['sequence'] and
            issue < int(events[0]['deadline']) <= expiry, 'terminal decision or original authority changed')
    result = json.loads((run/'trial/result.json').read_text())
    require(row['run'] == result['binding']['run'] and epoch == int(result['binding']['application']),
            'wrong epoch or run')
    samples = json.loads((run/'trial/shadow-transport.json').read_text())
    f, stamp, accepted, received = ack
    matches = [s for s in samples if s['frame'] == f]
    require(len(matches) == 1 and accepted is True and f == row['scene'][2], 'frame mismatch')
    wire = matches[0]
    m = wire['nx_metric']
    require(m['accepted'] and m['status'] == 0 and m['corridor']['status'] == 1 and
            m['frame'] == f and m['source_ns'] == stamp and
            m['expires_ns'] - stamp == end - scene and
            wire['nx_metric_end_ns'] == received <= release, 'no admitted depth evidence')
    # A pedestrian triggers a stop on position alone. A stationary vehicle
    # requires velocity confirmation and four consecutive observations.
    label, minimum = (0, 1) if crossing else (2, 4)
    targets = [t for t in m['tracks'] if t['class_id'] == label and t['frame'] == f and
               t['source_ns'] == stamp and t['observations'] >= minimum and
               (t['status'] == 1 or (crossing and t['status'] == 0))]
    require(len(targets) == 1, 'missing or ambiguous stopping target')
    target = targets[0]
    exposures = {}
    for sample in samples:
        n = sample['frame']
        if n > f:
            continue
        for track in sample['nx_metric']['tracks']:
            if (track['id'] == target['id'] and track['frame'] == n and track['class_id'] == label
                    and track['status'] in (0, 1) and track['observations'] > 0 and
                    2 <= track['range_m'] <= 25 and track['source_ns'] == sample['source_ns']):
                exposures[n] = track
    frames = [sample['frame'] for sample in samples if sample['frame'] <= f]
    require(len(frames) == len(set(frames)) and confirmed_history(frames, exposures, f, minimum) and
            2 <= target['range_m'] <= 25, 'unconfirmed stop target')
    return ref, dict(frame=f, first_frame=min(exposures), observations=target['observations'],
                     range_m=target['range_m'], sequence=seq,
                     capture_to_decision_ms=(native-scene)/1e6,
                     decision_to_dispatch_ms=(row['dispatch_ns']-native)/1e6,
                     decision_to_request_ms=(start-native)/1e6,
                     decision_to_first_root_ms=(issue-native)/1e6)


def pressure_parent(receipt, leases, epoch):
    """Check the original normal stop command at the first physical brake response."""
    from audit_active_plan import stop_parent
    from audit_integrated import frame, nx_wire

    original = receipt['original_actual']
    actual = original['admitted_actual']
    commands = original['native']['commands']
    require(actual['normal'] and not actual['protection'] and len(commands) == 3 and
            not receipt['wall_authority_expired_during_physics'], 'not a normal physical interval')
    for role, raw in enumerate(commands):
        packet = nx_wire(raw, int(role == 2), role + 2, 5)
        owner, _, _, _, operation = packet.get('IQQQI')
        out = frame(packet, role, False)
        require(packet.get('B') == 1, 'no CAN parent')
        parent, seq, root, deadline, acceleration, curvature, braking, hold = packet.get('IIQQdddB')
        oldest, expiry = packet.get('QQ')
        require(operation == 0 and parent == owner == epoch == out['epoch'] and
                seq == out['causal'] and oldest <= root <= out['source'] and
                int(receipt['nx_apply_latest_ns'])+10_000_000 < expiry <= deadline and
                curvature == braking == 0 and
                stop_parent(leases, root, deadline, acceleration, hold, role, out['value']),
                'braking unrelated to the terminal request')


def check_walker(samples, origin, scene, binding, request, capture):
    """Check the physical walker motion, including the full lane crossing."""
    require(scene["requested_right_m"] == -3.5 and
            binding["fixture_walker_actor"] == str(scene["target"]["id"]) and
            binding["fixture_walker_start"] == "2780" and
            binding["fixture_walker_stop_after"] == "3300" and
            binding["fixture_walker_mm_per_s"] == "1200", "wrong crossing binding")
    require(len(samples) > 3325 and all(n == origin+i+1 for i, n in enumerate(samples)),
            "incomplete crossing")
    prev, previous_speed = -3.5, 0.
    occupied = []
    for n, (side, speed, left, right) in samples.items():
        tick = n-origin
        require(all(math.isfinite(v) for v in (side, speed, left, right)) and left < right and
                -.05 <= speed <= 1.25 and abs(side-prev-speed*.01) <= .001,
                f"invalid crossing step at {n}")
        require((tick >= 2780 or (abs(speed) <= .05 and abs(side+3.5) <= .05)) and
                (not 2782 <= tick < 3300 or speed > .01) and
                (tick != 3300 or speed < previous_speed-.05) and
                (not 3300 <= tick < 3325 or speed <= previous_speed+.001) and
                (not 2880 <= tick < 3300 or abs(speed-1.2) <= .05) and
                (tick < 3325 or abs(speed) <= .05), f"invalid crossing speed at {n}")
        if right >= -1.75 and left <= 1.75:
            occupied.append(n)
        prev, previous_speed = side, speed
    require(samples[origin+1][3] < -1.75 and samples[n][2] > 1.75 and
            occupied and occupied == list(range(occupied[0], occupied[-1]+1)), "incomplete lane crossing")
    require(capture in occupied and request in occupied and capture <= request and
            samples[request][1] > 1.,
            "pedestrian not crossing at observation and request")
    return dict(entry_frame=occupied[0], exit_frame=occupied[-1]+1, request_frame=request,
                request_speed_mps=samples[request][1], request_right_m=samples[request][0],
                final_right_m=prev, occupied_samples=len(occupied))


def car_geometry(run, terminal=None, *, crossing=False, capture=None, lead_log=None):
    """Project both bounding boxes onto the frozen route's initial tangent."""
    trial = run / 'trial'
    result = json.loads((trial/'result.json').read_text())
    scene = result['obstacle']
    ego, other = scene['ego'], scene['target']
    following = lead_log is not None
    require(not (crossing and following), 'mixed actor modes')
    station = 31.5 if following else 143.5 if crossing else 145.
    blueprint = 'walker.pedestrian.0001' if crossing else 'vehicle.audi.a2'
    require(result['target_destroyed'] and 'target_cleanup_error' not in result and
            other['blueprint'] == blueprint and
            ego['blueprint'] == 'vehicle.lincoln.mkz_2020' and other['id'] != ego['id'] and
            len(ego['vertices']) == len(other['vertices']) == 8 and scene['requested_forward_m'] == station,
            'wrong scenario')
    samples = json.loads((trial/'target.json').read_text())
    by_frame = {n:(matrix, v) for n, matrix, v in samples}
    require(len(samples) == len(by_frame), 'duplicate physical target frame')
    if terminal:
        with (run/'nx/central-1.events.csv').open() as stream:
            leases = {int(e['value'])+50_000_001: int(e['value']) for e in csv.DictReader(stream)
                      if e['event'] == 'stop-root-issued' and int(e['epoch']) == terminal[0]}
        start = json.loads((run/'nx/central-1.json').read_text())['normal_stop_started']
    pressure = request = first_pressure = None
    walker = {}
    direction = spawn = None
    gaps = {}
    worst_motion = worst_speed = 0.
    for item in rows(trial/'trace.jsonl'):
        r = item['receipt']
        frame = int(r['frame'])
        require(frame in by_frame and int(r['actor']) == ego['id'] and frame not in gaps, 'frame or actor')
        if terminal and pressure is None and int(r.get('nx_apply_earliest_ns', 0)) >= start:
            if request is None:
                request = frame
            actual = r['original_actual']['admitted_actual']
            if actual['pressure_pa'] >= 45_000:
                latest = int(r['nx_apply_latest_ns'])
                upper = (latest - terminal[5])/1e6
                if first_pressure is None:
                    first_pressure = upper
                # A braking lead can already be under PI braking. Pressure
                # definitely before the first stop root cannot be its effect.
                # At the first possible application require all three parents.
                if not following or latest >= min(leases.values()):
                    pressure_parent(r, leases, terminal[0])
                    pressure = dict(frame=frame, pressure_pa=actual['pressure_pa'],
                                    decision_upper_ms=upper)
                else:
                    require(actual['normal'] and not actual['protection'] and
                            not r['wall_authority_expired_during_physics'], 'invalid existing brake')
        matrix, velocity = by_frame[frame]
        state = r['physics']
        x, y, z = state['body_world_position_m']
        if direction is None:
            theta = -r['rear_axle_yaw_rad']
            direction = math.cos(theta), math.sin(theta)
            spawn = x+station*direction[0], y+station*direction[1]
        dx, dy = direction
        displacement = math.dist(spawn, (matrix[0][3], matrix[1][3]))
        speed = math.hypot(*velocity[:2])
        if following:
            u, v = matrix[0][3]-spawn[0], matrix[1][3]-spawn[1]
            actual = r['original_actual']['admitted_actual']
            lead_log.append(dict(frame=frame, station=dx*u+dy*v, side=dx*v-dy*u,
                                 forward=dx*velocity[0]+dy*velocity[1],
                                 lateral=dx*velocity[1]-dy*velocity[0], target_speed=speed,
                                 speed=state['body_forward_velocity_m_s'],
                                 torque=actual['torque_nm'], normal=actual['normal'],
                                 protection=actual['protection'], stop=actual['normal_stop']))
        elif crossing:
            u, v = matrix[0][3]-spawn[0], matrix[1][3]-spawn[1]
            displacement = abs(dx*u+dy*v)
            require(displacement <= .10 and abs(dx*velocity[0]+dy*velocity[1]) <= .05,
                    'walker left crossing line')
            side = dx*v-dy*u
            lateral = [side+sum((dx*b-dy*a)*k for a,b,k in zip(matrix[0][:3],matrix[1][:3],p))
                       for p in other['vertices']]
            walker[frame] = (side, dx*velocity[1]-dy*velocity[0], min(lateral), max(lateral))
        else:
            require(displacement <= .05 and speed <= .05, 'moving or misplaced obstacle')
        worst_motion = max(worst_motion, displacement)
        worst_speed = max(worst_speed, speed)
        # CARLA body quaternion and positions use world Y right. Front and
        # rear support points include the local center offset and body tilt.
        q, b, c, w = state['body_quaternion_xyzw']
        require(abs(q*q+b*b+c*c+w*w-1) < 1e-4, 'body orientation')
        ax = (1-2*(b*b+c*c), 2*(q*b-w*c), 2*(q*c+w*b), x)
        ay = (2*(q*b+w*c), 1-2*(q*q+c*c), 2*(b*c-w*q), y)

        if following and terminal:
            az = (2*(q*c-w*b), 2*(b*c+w*q), 1-2*(q*q+b*b), z)
            lead_log[-1].update(body=(ax, ay, az), target=matrix)

        def project(box, mx, my):
            return [sum((dx*u+dy*v)*k for u, v, k in zip(mx, my, [*p, 1])) for p in box['vertices']]

        gap = min(project(other, *matrix[:2])) - max(project(ego, ax, ay))
        require(math.isfinite(gap), 'invalid clearance')
        gaps[frame] = gap
        if following:
            lead_log[-1]['gap'] = gap
    require(len(gaps) == result['completed_physics'] == max(gaps)-min(gaps)+1, 'physical count')
    require(not terminal or pressure, 'no brake application')
    metrics = dict(samples=len(gaps), brake=pressure, min_clearance_m=min(gaps.values()), final_clearance_m=gaps[max(gaps)],
                max_offset_m=worst_motion, max_speed_mps=worst_speed)
    if crossing:
        check = check_walker(walker, int(result["binding"]["frame"]), scene, result["binding"], request, capture)
        check["min_clearance_m"] = min(gaps[n] for n in range(check['entry_frame'], check['exit_frame']))
        metrics["crossing"] = check
    if following and terminal:
        metrics["request_frame"] = request
        metrics["first_pressure_upper_ms"] = first_pressure
    return metrics, gaps


def audit(run, *, crossing=False):
    from audit_s01_wall import audit as baseline
    verdict = json.loads((run/'bounded-verdict.json').read_text())
    require(verdict['function_passed'], 'missing normal wall verdict')
    ref, plan = decision(run, crossing=crossing)
    result = baseline(run, terminal=ref)
    geometry, gaps = car_geometry(run, ref, crossing=crossing, capture=plan["frame"])
    require(geometry['min_clearance_m'] >= 1, 'insufficient clearance')
    plan['first_frame_clearance_m'] = gaps[plan['first_frame']]
    plan['capture_clearance_m'] = gaps[plan['frame']]
    plan['decision_to_pressure_upper_ms'] = result['brake_response_upper_ms'] + plan['decision_to_request_ms']
    require(math.isclose(plan['decision_to_pressure_upper_ms'], geometry['brake']['decision_upper_ms'])
            and plan['decision_to_pressure_upper_ms'] <= 230, 'late or mismatched brake pressure')
    return dict(plan=plan, geometry=geometry, control=result)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument("--crossing", action="store_true")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, crossing=args.crossing), indent=2, allow_nan=False))
