"""M14-0 offline route sizing. No controller, simulator or driving approval."""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path
import subprocess

from m8_reference_feasibility import assess_route
from m8_route_contract import load_route, wall_route
from m8_route_oracle import RouteOracle, rear_pose, wrap

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SCENARIOS = HERE / "scenarios"
PROBE = ROOT / "build/host-test/tests/integration/carla/m7_1f/m14_route_probe"
M13 = ROOT / "deploy/m13-24-active-endurance.json"
TRACE_SHA = "e5680a0ba62ed9d81fbec0093130e5397ffe74293aa67835c3150e4fe4a01d49"

# Study assumptions only. Reference plateau comprises settling and scoring.
SETTLE_S, SCORE_S = 5, 10
REACTION_S, SCENE_S, RESERVE_M = .25, .20, 1.
DECEL, LATERAL, PREVIEW_M = 1., .75, 8.


def probe(executable, points, speed, first, last, advance):
    rows = [f"{speed} {first} {last} {advance} {len(points)}"]
    rows.extend(f"{x} {y}" for x, y in points)
    result = subprocess.run([executable], input="\n".join(rows), text=True,
                            stdout=subprocess.PIPE, check=True)
    return json.loads(result.stdout)


def budget(kmh, ramp, inertia, available, *, delay=REACTION_S + SCENE_S, decel=DECEL):
    """Compare a ramp, cruise window and level straight stop. No inferred safety bound."""
    if not all(math.isfinite(x) and x > 0 for x in (kmh, ramp, inertia, available, decel)):
        raise ValueError("positive finite speed, ramp, inertia, range and deceleration required")
    if not math.isfinite(delay) or delay < 0:
        raise ValueError("invalid response delay")
    speed = kmh / 3.6
    first = speed**2 / (2 * ramp)
    last = first + speed * (SETTLE_S + SCORE_S)
    stop = speed * delay + speed**2 / (2 * decel)
    return dict(speed_mps=speed, inertial_min_ramp_m=speed**2 / (2 * inertia),
                ramp_s=speed / ramp, plateau_start_m=first, plateau_end_m=last,
                two_second_travel_m=2 * speed, stop_m=stop,
                front_margin_before_uncertainty_m=available - stop - RESERVE_M,
                zero_age_stop_m=speed * REACTION_S + speed**2 / (2 * decel),
                route_to_front_with_reserve_m=last + stop + RESERVE_M)


def peak_curvature(route):
    # Match PlanningRoute's adjacent XY segment headings, not map yaw metadata.
    headings = [math.atan2(s[3], s[2]) for s in route.segments]
    return max(abs(wrap(b - a)) * 2 / (route.distances[i + 2] - route.distances[i])
               for i, (a, b) in enumerate(zip(headings, headings[1:])))


def check_map(folder, route):
    import carla
    name = route["map"]
    source = (folder / (name + ".xodr")).read_bytes()
    if hashlib.sha256(source).hexdigest() != route["xodr_sha256"]:
        raise ValueError(f"{name} OpenDRIVE identity")
    world = carla.Map(name, source.decode())
    for p in route["points"]:
        pos = carla.Location(p["x"], p["y"], p["z"])
        wp = world.get_waypoint(pos, project_to_road=False)
        if (not wp or wp.lane_type != carla.LaneType.Driving or
                (wp.road_id, wp.lane_id, wp.is_junction) != (p["road"], p["lane"], p["junction"])):
            raise ValueError(f"{name} lane mismatch at {pos}")


def stop30():
    """Measure progress between actual snapshots bracketing the audited trigger."""
    folder = ROOT / "docs/test-plan/evidence/m8_stop30"
    audit = json.loads((folder / "stop30-01-audit.json").read_text())
    source = folder / "stop30-01"
    trace = source / "trace.jsonl.gz"
    digest = hashlib.sha256()
    with trace.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != TRACE_SHA:
        raise ValueError("STOP30 trace identity (restore the Git LFS object)")
    definition = load_route(source / "frozen-route.json")
    route = RouteOracle(definition)
    trigger = audit["trigger_ns"]
    stop = trigger + round(audit["stop_delay_s"] * 1e9)
    samples = {}
    previous = None
    with gzip.open(trace, "rt") as raw:
        for row in map(json.loads, raw):
            ns = round(row["simulation_seconds"] * 1e9)
            if previous and previous[0] < trigger <= ns:
                samples["before"], samples["after"] = previous, (ns, row)
            if abs(ns - stop) < 5_000_000:
                samples["stopped"] = (ns, row)
            previous = ns, row
    if set(samples) != {"before", "after", "stopped"}:
        raise ValueError("missing STOP30 snapshots")
    if samples["after"][1]["native"]["speed_terminal"]["trigger_ns"] != trigger:
        raise ValueError("STOP30 trigger mismatch")

    def progress(key):
        state = samples[key][1]["vehicle_state"]
        return route.project(rear_pose(state, definition["rear_axle_actor_m"]))["progress_m"]

    return dict(trace_sha256=TRACE_SHA, trigger_speed_kmh=audit["trigger_speed_kmh"],
                trigger_ns=trigger, stop_delay_s=audit["stop_delay_s"],
                frames={k: row["frame"] for k, (_, row) in samples.items()},
                stop_minus_before_m=progress("stopped") - progress("before"),
                stop_minus_after_m=progress("stopped") - progress("after"))


def study(executable, opendrive=None, with_stop30=False):
    routes = {key: wall_route(SCENARIOS / name) for key, name in (
        ("S01", "m8_straight30_v1.json"), ("S02", "m8_curve30_v1.json"),
        ("endurance", "m13_endurance30_v1.json"))}
    reference = assess_route(routes["S01"])
    ramp = reference["ramps"][0]
    slope = ramp["to_mps"] / ramp["duration_s"]
    inertia = reference["propulsion_limit_nm"] / (reference["mass_kg"] * reference["wheel_radius_m"])
    geometry = probe(executable, RouteOracle(routes["S01"]).points, 2., 0., 1., 1.)
    front = geometry["front_from_rear_m"]
    usable = min(25., 25. + geometry["camera_from_rear_m"] - front)
    trial = json.loads(M13.read_text())["trials"]["m1324i"]
    latency = trial["plan"]["latency_ms"]["capture_to_first_physical_apply"]
    cases = {str(k): budget(k, slope, inertia, usable) for k in (20, 40, 60)}
    report = dict(scope="M14-0 offline geometry only", driving_approval=False,
                  map_lanes_checked=opendrive is not None, assumptions=dict(
                      reference_ramp_mps2=slope, inertial_max_mps2=inertia, settling_s=SETTLE_S,
                      scoring_s=SCORE_S, response_s=REACTION_S + SCENE_S, decel_mps2=DECEL,
                      reserve_m=RESERVE_M, lateral_mps2=LATERAL, curvature_preview_m=PREVIEW_M),
                  camera_from_rear_m=geometry["camera_from_rear_m"], front_from_rear_m=front,
                  ideal_forward_range_m=usable, m1324i_capture_to_first_apply_ms=latency,
                  candidates_kmh=cases, routes={})
    if with_stop30:
        report["simulation_time_stop30"] = stop30()
    for key, definition in routes.items():
        if opendrive:
            check_map(opendrive, definition)
        points = definition["points"]
        route = RouteOracle(definition)
        length = route.distances[-1]
        peak = peak_curvature(route)
        summary = dict(map=definition["map"], sha256=definition["original_sha256"],
                       xodr_sha256=definition["xodr_sha256"], start_index=definition["start_index"],
                       points=len(points), junction_points=sum(p["junction"] for p in points),
                       length_m=length, min_lane_width_m=min(p["width"] for p in points),
                       peak_curvature_inv_m=peak, candidates_kmh={})
        report["routes"][key] = summary
        if summary["junction_points"]:
            summary["excluded"] = "junctions"
            continue
        # Compare low speed and 20 km/h at identical stations on each lane.
        window = cases["20"]
        control = probe(executable, route.points, 2., window["plateau_start_m"],
                        window["plateau_end_m"], 2 * REACTION_S + 2**2 / (2 * DECEL))
        summary["same_window_2mps"] = dict(
            route_cap_accepted=control["route_cap_accepted"], sampled=control["sampled"],
            standard_supported=control["standard_supported"], wide_supported=control["wide_supported"],
            front_lateral_extent_m=control["front_lateral_extent_m"])
        for kmh, case in cases.items():
            v = case["speed_mps"]
            endpoint = probe(executable, route.points, v, case["plateau_start_m"],
                             case["plateau_end_m"], case["zero_age_stop_m"])
            speed_limit = min(v, math.sqrt(LATERAL / peak)) if peak else v
            # Worst bend on the route, approached at candidate speed.
            slowdown = (v * (REACTION_S + SCENE_S) + (v**2 - speed_limit**2) / (2 * DECEL)
                        if speed_limit < v else 0.)
            summary["candidates_kmh"][kmh] = dict(
                route_margin_m=length - front - case["route_to_front_with_reserve_m"],
                at_peak_kmh=min(float(kmh), 3.6 * speed_limit), approach_distance_m=slowdown,
                route_cap_accepted=endpoint["route_cap_accepted"],
                plateau_midpoints=endpoint["sampled"], outside_route=endpoint["outside_route"],
                standard_supported=endpoint["standard_supported"], wide_supported=endpoint["wide_supported"],
                front_lateral_extent_m=endpoint["front_lateral_extent_m"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, default=PROBE)
    parser.add_argument("--opendrive", type=Path, help="verify installed maps with the CARLA Python SDK")
    parser.add_argument("--stop30", action="store_true", help="also read the M8 Git LFS trace")
    args = parser.parse_args()
    print(json.dumps(study(args.probe, args.opendrive, args.stop30), indent=2, allow_nan=False))
