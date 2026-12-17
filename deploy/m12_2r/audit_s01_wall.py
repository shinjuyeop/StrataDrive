"""Extra checks on the S01 Classical wall trial, after the normal operating audits."""
import argparse
import json
import math
from pathlib import Path

TARGET = 20 / 3.6
RADIUS = .355


def require(valid, message):
    if not valid:
        raise ValueError(message)


def rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def references(path, terminal=None):
    """Check the actual preview sent to Central, including the vehicle force conversion."""
    count = 0
    propulsion = braking = previous = 0
    min_reserve = None
    for row in rows(path):
        if not row.get('active_offered'):
            continue
        ref, candidate = row['active_reference'], row['classical']
        if row.get('stop_sent'):
            require(terminal and terminal == row['stop_reference'] and not ref and
                    candidate and candidate['normal_stop'], 'unexpected terminal plan')
            ref = terminal
        force = row['force']
        require(candidate and bool(candidate['normal_stop']) == bool(row.get('stop_sent')) and not row['classical_reason'] and
                candidate['route_revision'] == 1401 and ref[7] == 0 and
                candidate['sequence'] == ref[6] > previous and
                candidate['expiry_ns'] == ref[4] and force[2] == ref[10],
                'unexpected route, authority or plan identity')
        preview = [knot[3] for knot in candidate['trajectory'][:11]]
        require(len(preview) == 11 and all(math.isfinite(v) and v >= 0 for v in preview)
                and 0 <= ref[16] <= min(TARGET, max(preview)), 'invalid Classical preview')
        require(0 <= force[4] <= 300 / RADIUS + 1e-6 and 0 <= force[5] <= 1500 / RADIUS + 1e-6
                and (.9 * force[5] + force[6]) / 1696 + 1e-6 >= ref[17] >= .2,
                'S01 wheel radius or available force mismatch')
        propulsion = max(propulsion, force[4])
        braking = max(braking, force[5])
        reserve = ref[4] - row['native_decision']
        min_reserve = reserve if min_reserve is None else min(reserve, min_reserve)
        previous = ref[6]
        count += int(not row.get('stop_sent'))
    require(count and min_reserve > 0, 'no live plans')
    return dict(offered=count, max_propulsion_n=propulsion, max_braking_n=braking,
                min_plan_reserve_ms=min_reserve / 1e6)


def audit(run, *, terminal=None, braking_lead=False):
    active = json.loads((run / 'active-plan-audit.json').read_text())
    stable = json.loads((run / 'stability.json').read_text())
    gateway = json.loads((run / 'nx/central-1.json').read_text())
    start = gateway['normal_stop_started']
    timing_only = False
    if braking_lead and not stable['passed']:
        verdict = json.loads((run / 'bounded-verdict.json').read_text())
        timing_only = (verdict['profile'] == 'bounded-v1' and verdict['function_passed']
                       and not verdict['strict_passed'] and not verdict['function_errors']
                       and stable['errors'] and all(
                           e.startswith('4ms ') or (e == 'NX fixture' and verdict['timing_only_nx_fixture_exit'])
                           for e in stable['errors']))
    require((stable['passed'] or timing_only) and active['mode'] == 'classical' and active['plateau_verified']
            and active['control']['passed'] and active['control']['target_band_s'] >= 10
            and gateway['normal_stop_complete'] > start > 0, 'missing normal controlled cruise or stop')
    plans = references(run / 'nx/live-plan.jsonl', terminal)
    require(plans['offered'] == active['references_offered'], 'unmatched plan count')
    band = active['control']['band']
    errors = []
    before = trigger = stopped = None
    for row in rows(run / 'trial/trace.jsonl'):
        r = row['receipt']
        state = r['physics']
        speed = state['body_forward_velocity_m_s']
        if band['first_frame'] <= int(r['frame']) <= band['last_frame']:
            errors.append(abs(speed - TARGET))
        # Bracket the request by the last application definitely before it
        # and the first definitely after. Use both samples for distance.
        position = r['rear_axle_x_m'], r['rear_axle_y_m']
        if 0 < int(r.get('nx_apply_latest_ns', 0)) < start:
            before = position
        if int(r.get('nx_apply_earliest_ns', 0)) >= start:
            if trigger is None:
                trigger = position, speed
            if stopped is None and abs(speed) <= .001 and len(state['wheels']) == 4 and all(
                    w['solver_omega_rad_s'] == 0 for w in state['wheels']):
                stopped = position
    require(len(errors) == band['classical_frames'] == band['last_frame'] - band['first_frame'] + 1
            and max(errors) <= .05 and not band['learned_frames'], 'incorrect target band')
    require(before and trigger and stopped and
            ((terminal and .15 < trigger[1] <= 3.6 + 1/3.6) if braking_lead
             else abs(trigger[1] - TARGET) * 3.6 <= 1),
            'stop missing or approach speed outside the S01 band')
    return dict(plans=plans, target_frames=len(errors), max_target_error_kmh=max(errors) * 3.6,
                trigger_speed_kmh=trigger[1] * 3.6, brake_response_upper_ms=stable['brake_45kpa_upper_ns'] / 1e6,
                standstill_upper_ms=stable['standstill_upper_ns'] / 1e6,
                from_pre_request_sample_m=math.dist(before, stopped),
                from_post_request_sample_m=math.dist(trigger[0], stopped))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    print(json.dumps(audit(parser.parse_args().run), indent=2, allow_nan=False))
