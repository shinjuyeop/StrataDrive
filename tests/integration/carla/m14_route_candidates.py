"""Screen CARLA route geometry and sight distances without enabling higher speeds."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from m14_route_study import (DECEL, PROBE, REACTION_S, RESERVE_M, SCENARIOS, SCENE_S,
                             assess_route, budget, probe)
from m8_route_contract import load_route, wall_route
from m8_route_oracle import RouteOracle


def extend(start, count, driving_type):
    """Follow unique successors from the actual S01 start, including the original part."""
    result = []
    current = start
    for i in range(count):
        if i:
            successors = current.next(.5)
            if len(successors) != 1:
                raise ValueError('branched or missing continuation')
            current = successors[0]
        t = current.transform
        if (current.is_junction or current.lane_type != driving_type or
                (current.road_id, current.lane_id) != (40, -7) or not current.lane_width >= 3.5 or
                not all(math.isfinite(v) for v in (t.location.x, t.location.y, t.location.z,
                                                     t.rotation.yaw, t.rotation.pitch, current.lane_width)) or
                abs(t.location.z) > .01 or abs(t.rotation.pitch) > .01):
            raise ValueError(f'not the flat S01 driving lane at index {i}')
        row = dict(x=t.location.x, y=t.location.y, z=t.location.z, yaw=t.rotation.yaw,
                   pitch=t.rotation.pitch, road=current.road_id, lane=current.lane_id, width=current.lane_width,
                   junction=False, lane_type='Driving')
        if result:
            last = result[-1]
            delta_yaw = math.remainder(math.radians(row['yaw']-last['yaw']), 2*math.pi)
            length = math.hypot(row['x']-last['x'], row['y']-last['y'])
            if not .48 < length < .53 or abs(delta_yaw)/length > 1e-5:
                raise ValueError(f'not a straight half-metre segment at index {i}')
        result.append(row)
    return result


def screen(kmh, length, front, camera, slope, inertia, horizon=25., *, decel=DECEL):
    if not (math.isfinite(length) and length > 0 and 0 < camera < front and math.isfinite(front)):
        raise ValueError('invalid geometry')
    available = horizon + camera-front
    b = budget(kmh, slope, inertia, available, decel=decel)
    speed = b['speed_mps']
    after_reaction = available-RESERVE_M-speed*(REACTION_S+SCENE_S)
    return dict(speed_kmh=kmh, stop_m=b['stop_m'],
                minimum_camera_range_m=front-camera+RESERVE_M+b['stop_m'],
                range_margin_m=b['front_margin_before_uncertainty_m'],
                minimum_deceleration_at_current_range_mps2=(
                    speed**2/(2*after_reaction) if after_reaction > 0 else None),
                route_required_m=front+b['route_to_front_with_reserve_m'],
                route_margin_m=length-front-b['route_to_front_with_reserve_m'])


def candidates(maps, executable):
    import carla
    reference = load_route(SCENARIOS/'m8_straight30_v1.json')
    name = reference['map']
    source = (maps/(name+'.xodr')).read_bytes()
    if hashlib.sha256(source).hexdigest() != reference['xodr_sha256']:
        raise ValueError('S01 OpenDRIVE mismatch')
    world = carla.Map(name, source.decode())
    first = world.get_waypoint_xodr(40, -7, 50)
    if not first:
        raise ValueError("missing S01 start")
    points = extend(first, 821, carla.LaneType.Driving)
    if points[:len(reference['points'])] != reference['points']:
        raise ValueError('S01 prefix mismatch')
    route = RouteOracle(dict(reference, points=points))
    length = route.distances[-1]
    geometry = probe(executable, route.points, 2., 0., 1., 1.)
    front, camera = geometry['front_from_rear_m'], geometry['camera_from_rear_m']
    base = assess_route(reference)
    ramp = base['ramps'][0]
    slope = ramp['to_mps']/ramp['duration_s']
    inertia = base['propulsion_limit_nm']/(base['mass_kg']*base['wheel_radius_m'])
    curve = RouteOracle(wall_route(SCENARIOS/'m8_curve30_v1.json'))
    samples = []
    for kmh in (10.8, 12., 13., 14., 20.):
        speed = kmh/3.6
        # Use the larger of two seconds of preview and the complete stop.
        advance = max(2*speed, speed*(REACTION_S+SCENE_S)+speed**2/(2*DECEL))
        trial = probe(executable, curve.points, speed, 0., 160., advance)
        samples.append(dict(speed_kmh=kmh, advance_m=advance, sampled=trial['sampled'],
                            supported=trial['wide_supported'], beyond_route=trial['outside_route'],
                            peak_unbuffered_lateral_extent_m=trial['front_lateral_extent_m'][1]))
    return dict(scope='offline-only', driving_approval=False, map=name,
                xodr_sha256=reference['xodr_sha256'], original_points=len(reference['points']),
                points=len(points), original_length_m=route.distances[len(reference['points'])-1],
                length_m=length, road=40, lane=-7, start_s_m=50, end_xy_m=route.points[-1],
                points_sha256=hashlib.sha256(json.dumps(points, sort_keys=True).encode()).hexdigest(),
                assumptions=dict(ramp_mps2=slope, deceleration_mps2=DECEL, reaction_s=REACTION_S,
                                 scene_s=SCENE_S, reserve_m=RESERVE_M, camera_range_m=25.,
                                 front_m=front, camera_m=camera),
                straight=[screen(v, length, front, camera, slope, inertia) for v in (20, 40, 60)],
                curve_first_160m=samples)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--opendrive', required=True, type=Path)
    parser.add_argument('--probe', type=Path, default=PROBE)
    args = parser.parse_args()
    print(json.dumps(candidates(args.opendrive, args.probe), indent=2, allow_nan=False))
