"""Geometry-only check for a proposed isolated speed-study lane. Never loads a world."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from m14_route_candidates import screen
from m14_route_study import SCENARIOS, PROBE, assess_route, probe
from m8_route_contract import load_route
from m8_route_oracle import RouteOracle


def inspect(path, executable):
    import carla
    data = path.read_bytes()
    world = carla.Map('M14Flat', data.decode())
    points = []
    for n in range(2001):
        station = 25+.5*n
        wp = world.get_waypoint_xodr(1, -1, station)
        if wp is None or wp.is_junction or wp.lane_type != carla.LaneType.Driving or wp.lane_width < 3.5:
            raise ValueError('unsupported lane')
        t = wp.transform
        if (math.dist((t.location.x, t.location.y, t.location.z), (station, 1.8, 0.)) > .001 or
                max(abs(t.rotation.yaw), abs(t.rotation.pitch), abs(t.rotation.roll)) > .001):
            raise ValueError('unexpected grade or curvature')
        points.append((t.location.x, t.location.y))
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    reference = load_route(SCENARIOS/'m8_straight30_v1.json')
    base = assess_route(reference)
    inertia = base['propulsion_limit_nm']/(base['mass_kg']*base['wheel_radius_m'])
    ramp = .9*inertia - 200/base['mass_kg']
    geometry = probe(executable, RouteOracle(reference).points, 2., 0., 1., 1.)
    front, camera = geometry['front_from_rear_m'], geometry['camera_from_rear_m']
    # Same force ceiling and planning credit as the dry 40 km/h approach.
    # Drag and actual tire slip at higher speeds require physical trials.
    return dict(xodr_sha256=hashlib.sha256(data).hexdigest(), samples=len(points), length_m=length,
                ramp_mps2=ramp, road_load_max_n=200, deceleration_mps2=1.5, camera_from_rear_m=camera, front_from_rear_m=front,
                topology_edges=len(world.get_topology()), driving_test=False,
                candidates=[dict(horizon_m=h, **screen(speed, length, front, camera, ramp, inertia, h, decel=1.5))
                            for speed, h in ((40, 80), (60, 80), (60, 120))])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe', type=Path, default=PROBE)
    parser.add_argument('--xodr', type=Path, default=Path(__file__).with_name('scenarios')/'m14_flat_road_v1.xodr')
    args = parser.parse_args()
    print(json.dumps(inspect(args.xodr, args.probe), indent=2, allow_nan=False))
