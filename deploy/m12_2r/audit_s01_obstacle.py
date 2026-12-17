"""Check identity and original deadlines from the camera receipt to the first stop lease."""
import csv
import json
import math
from pathlib import Path
from audit_s01_wall import rows, require


def decision(run):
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
    vehicles = [t for t in m['tracks'] if t['class_id'] == 2 and t['frame'] == f and
                t['source_ns'] == stamp and t['observations'] >= 4 and t['status'] == 1]
    require(len(vehicles) == 1, 'missing four observations or velocity')
    vehicle = vehicles[0]
    exposures = {}
    for sample in samples:
        n = sample['frame']
        if n > f:
            continue
        for track in sample['nx_metric']['tracks']:
            if (track['id'] == vehicle['id'] and track['frame'] == n and track['class_id'] == 2
                    and track['status'] in (0, 1) and track['observations'] > 0 and
                    2 <= track['range_m'] <= 25 and track['source_ns'] == sample['source_ns']):
                exposures[n] = track
    require(len(exposures) >= 4 and max(exposures) == f and
            [t['observations'] for t in list(exposures.values())[-4:]] ==
            list(range(vehicle['observations']-3, vehicle['observations']+1)) and
            2 <= vehicle['range_m'] <= 25, 'unconfirmed stop target')
    return ref, dict(frame=f, first_frame=min(exposures), observations=vehicle['observations'],
                     range_m=vehicle['range_m'], sequence=seq,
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


def car_geometry(run, terminal=None):
    """Project both bounding boxes onto the frozen route's initial tangent."""
    trial = run / 'trial'
    result = json.loads((trial/'result.json').read_text())
    scene = result['obstacle']
    ego, other = scene['ego'], scene['target']
    require(result['target_destroyed'] and other['blueprint'] == 'vehicle.audi.a2' and
            ego['blueprint'] == 'vehicle.lincoln.mkz_2020' and other['id'] != ego['id'] and
            len(ego['vertices']) == len(other['vertices']) == 8 and scene['requested_forward_m'] == 145.,
            'wrong scenario')
    samples = json.loads((trial/'target.json').read_text())
    by_frame = {n:(matrix, v) for n, matrix, v in samples}
    require(len(samples) == len(by_frame), 'duplicate physical target frame')
    if terminal:
        with (run/'nx/central-1.events.csv').open() as stream:
            leases = {int(e['value'])+50_000_001: int(e['value']) for e in csv.DictReader(stream)
                      if e['event'] == 'stop-root-issued' and int(e['epoch']) == terminal[0]}
        start = json.loads((run/'nx/central-1.json').read_text())['normal_stop_started']
    pressure = None
    direction = spawn = None
    gaps = {}
    worst_motion = worst_speed = 0.
    for item in rows(trial/'trace.jsonl'):
        r = item['receipt']
        frame = int(r['frame'])
        require(frame in by_frame and int(r['actor']) == ego['id'] and frame not in gaps, 'frame or actor')
        if terminal and pressure is None and int(r.get('nx_apply_earliest_ns', 0)) >= start:
            actual = r['original_actual']['admitted_actual']
            if actual['pressure_pa'] >= 45_000:
                pressure_parent(r, leases, terminal[0])
                pressure = dict(frame=frame, pressure_pa=actual['pressure_pa'],
                                decision_upper_ms=(int(r['nx_apply_latest_ns'])-terminal[5])/1e6)
        matrix, velocity = by_frame[frame]
        state = r['physics']
        x, y, z = state['body_world_position_m']
        if direction is None:
            theta = -r['rear_axle_yaw_rad']
            direction = math.cos(theta), math.sin(theta)
            spawn = x+145*direction[0], y+145*direction[1]
        dx, dy = direction
        displacement = math.dist(spawn, (matrix[0][3], matrix[1][3]))
        speed = math.hypot(*velocity[:2])
        require(displacement <= .05 and speed <= .05, 'moving or misplaced obstacle')
        worst_motion = max(worst_motion, displacement)
        worst_speed = max(worst_speed, speed)
        # CARLA body quaternion and positions use world Y right. Front and
        # rear support points include the local center offset and body tilt.
        q, b, c, w = state['body_quaternion_xyzw']
        require(abs(q*q+b*b+c*c+w*w-1) < 1e-4, 'body orientation')
        ax = (1-2*(b*b+c*c), 2*(q*b-w*c), 2*(q*c+w*b), x)
        ay = (2*(q*b+w*c), 1-2*(q*q+c*c), 2*(b*c-w*q), y)

        def project(box, mx, my):
            return [sum((dx*u+dy*v)*k for u, v, k in zip(mx, my, [*p, 1])) for p in box['vertices']]

        gap = min(project(other, *matrix[:2])) - max(project(ego, ax, ay))
        require(math.isfinite(gap), 'invalid clearance')
        gaps[frame] = gap
    require(len(gaps) == result['completed_physics'] == max(gaps)-min(gaps)+1, 'physical count')
    require(not terminal or pressure, 'no brake application')
    return dict(samples=len(gaps), brake=pressure, min_clearance_m=min(gaps.values()), final_clearance_m=gaps[max(gaps)],
                max_offset_m=worst_motion, max_speed_mps=worst_speed), gaps


def audit(run):
    from audit_s01_wall import audit as baseline
    verdict = json.loads((run/'bounded-verdict.json').read_text())
    require(verdict['function_passed'], 'missing normal wall verdict')
    ref, plan = decision(run)
    result = baseline(run, terminal=ref)
    geometry, gaps = car_geometry(run, ref)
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
    print(json.dumps(audit(parser.parse_args().run), indent=2, allow_nan=False))
