"""Independent M14 speed oracle. Use original body samples and the fixed mission clock."""
import math

from audit_m11_localization import p95

PREP_NS = 1_400_000_000
STEADY_NS = 18_340_000_000
STOP_NS = 28_340_000_000
FOLLOW_STOP_NS = 48_340_000_000
PERIOD_NS = 20_000_000
STOP_CONFIG = dict(id='normal-stop20-a1-t10-v1', deceleration_mps2=1, braking_timeout_ns=10_000_000_000,
                   confirmation_ns=60_000_000, shutdown_timeout_ns=2_000_000_000)


STOP_CONFIG_40 = dict(STOP_CONFIG, id='normal-stop40-a2-t10-v1', deceleration_mps2=2)


STOP_CONFIG_60 = dict(STOP_CONFIG_40, id='normal-stop60-a2-t10-v1')


def mission_kmh(elapsed_ns, cap=20.):
    return min(cap, max(0., (1.2 if cap in (40, 60) else 1.5) * elapsed_ns / 1e9))


def gnss_evidence(settings, sensor_rows, ages, outliers, *, ticks=4500, route='straight'):
    tick = float(settings['sensors']['gnss']['attributes']['sensor_tick'])
    period = round(tick * 100)
    if (period not in (5, 10) or tick != settings['profile']['gnss']['sensor_tick'] or
            settings['mode'] != 'control' or settings['route'] != route or not ages):
        raise ValueError('M14 GNSS profile')
    frames = []
    for row in sensor_rows.values():
        if fix := row['gnss']:
            if (fix['frame'] != row['frame'] or fix['timestamp'] != row['timestamp'] or
                    (frames and fix['frame'] - frames[-1] != period)):
                raise ValueError('M14 GNSS source clock')
            frames.append(fix['frame'])
    if len(frames) != ticks // period or min(ages) < 0 or max(ages) >= 150_000_000:
        raise ValueError('M14 GNSS acquisition or valid-pose age')
    return dict(seed=settings['seed'], gnss_hz=100 // period, fixes=len(frames),
                rejected_outliers=outliers, valid_pose_max_fix_age_ms=max(ages) / 1e6)


def ground_support(trial, pairs, history):
    """Reproject the two extra columns from the archived BGRA, once per used exposure."""
    from audit_m11_metric_world import FOCAL, HEIGHT, WIDTH, read_pixels

    scenes = {r['scene']['stamp'][2]: r['scene']['corridor'] for r in history if r['scene']}
    if not scenes:
        raise ValueError('missing M14 ground evidence')
    c, s = math.cos(math.radians(-5)), math.sin(math.radians(-5))
    dz = -.355 - 1.3404590606689453
    checked = 0
    for frame, corridor in scenes.items():
        if corridor[4] != 1.45 or corridor[6] != 161 or corridor[1] != 4.9886322021484375:
            raise ValueError('unexpected M14 ground grid')
        raw = read_pixels(trial, pairs[frame]['depth'])
        count = round(corridor[2] - corridor[1])
        if not 0 <= count <= 23 or abs(count - (corridor[2] - corridor[1])) > 1e-8:
            raise ValueError('unexpected M14 clear range')
        for i in range(count):
            dx = 2.5 + i
            axis = c * dx + s * dz
            v = int(HEIGHT/2 - FOCAL * (c * dz - s * dx) / axis)
            for edge in (-1.39, 1.39):
                u = int(WIDTH/2 - FOCAL * (edge + 7.6293945e-8) / axis)
                offset = (v * WIDTH + u) * 4
                depth = int.from_bytes(raw[offset:offset+3], 'big') * 1000 / 16777215
                up = depth * (HEIGHT/2 - (v + .5)) / FOCAL
                if (abs(s * depth + c * up - dz) > .15 or
                        abs(c * depth - s * up - dx) > .35 + .025 * (dx + 2.9886322021484376)):
                    raise ValueError(f'unsupported M14 edge at exposure {frame}, cell {i}')
                checked += 1
    return dict(scenes=len(scenes), additional_ground_samples_verified=checked,
                minimum_supported_cells=min(r[5] for r in scenes.values()),
                minimum_clear_to_m=min(r[2] for r in scenes.values()))


def tracking(series, controls, *, stop_plan_ns=None, following=False, braking=False, curve=False, extended=False, bend=False, flat60=False):
    if not controls:
        raise ValueError('missing M14 speed controls')
    origin = controls[0]['origin_ns']
    start = origin + PREP_NS
    if flat60 and (not extended or curve or following or braking or bend):
        raise ValueError('flat road profile')
    cap = 60. if flat60 else 40. if extended else 10.8 if curve else 20.
    steady_start = start + (55_000_000_000 if flat60 else 38_340_000_000 if extended else 12_200_000_000 if curve else STEADY_NS)
    end_of_plateau = start + (65_000_000_000 if flat60 else 43_340_000_000 if bend else 48_340_000_000 if extended else 22_200_000_000 if curve else STOP_NS)
    stop = start + 70_000_000_000 if bend else start + FOLLOW_STOP_NS if following else end_of_plateau
    if following and not braking and stop_plan_ns is not None:
        raise ValueError('unexpected stop plan during M14 following')
    if stop_plan_ns is not None:
        # The first approved stop plan becomes effective at the next 20 ms release.
        # Reconstruct this independently from the 50 ms planner clock.
        stop = origin + ((stop_plan_ns - origin + PERIOD_NS - 1) // PERIOD_NS) * PERIOD_NS
    if len(series) != (8001 if extended else 6001 if following else 3501 if curve else 4501) or any(b['frame'] != a['frame'] + 1 or
            abs(b['ns'] - a['ns'] - 10_000_000) > 2 for a, b in zip(series, series[1:])):
        raise ValueError('incomplete M14 physical timeline')
    for i, c in enumerate(controls):
        if (c['origin_ns'] != origin or c['sequence'] != i or c['release_ns'] != origin + i * PERIOD_NS or
                not 0 <= c['target_mps'] * 3.6 <= mission_kmh(c['release_ns'] - start, cap) + 1e-8):
            raise ValueError('M14 control clock or mission ceiling')
    # CARLA samples and controller releases have different phases. Keep the original
    # 20 Hz state grid, including launch. NormalStop has no positive v_ref.
    route = [r for r in series[::5] if start <= r['ns']]
    drive = [r for r in route if r['ns'] < stop]
    steady = [r for r in route if steady_start <= r['ns'] < end_of_plateau]
    if len(steady) != (100 if bend else 200) or not all(math.isfinite(r[k]) for r in route for k in ('speed','cross','heading_deg')):
        raise ValueError('incomplete M14 measurements')
    cross = [abs(r['cross']) for r in route]
    heading = [abs(r['heading_deg']) for r in route]
    errors = [abs(r['speed'] * 3.6 - cap) for r in steady]
    ramp = [r for r in drive if mission_kmh(r['ns'] - start, cap) < cap]
    overshoot = [max(0., 360 * r['speed'] / mission_kmh(r['ns'] - start, cap) - 100)
                 for r in drive if r['ns'] > start]
    # Also report overshoot against the lower force-limited setpoint actually sent.
    limited = [max(0., 100 * (r['speed'] / r['selected_speed'] - 1))
               for r in drive if (r['selected_speed'] or 0) > 0]
    reached = next((r for r in drive if r['speed'] * 3.6 >= cap-1), None)
    def aligned(row):
        i = (row['ns'] - origin) // PERIOD_NS
        return (0 <= i < len(controls) and row['selected_speed'] == controls[i]['target_mps']
                and controls[i]['expiry_ns'] > row['ns'] + 10_000_000)

    valid = (stop >= end_of_plateau and len(controls) * PERIOD_NS == stop - origin and
             all(r['normal'] and not r['normal_stop'] and not r['rejection'] and
                 aligned(r) for r in series if start <= r['ns'] < stop) and
             all(r['stop_trigger_ns'] == (stop if r['ns'] >= stop else 0) for r in series) and
             reached is not None and reached['ns'] <= steady_start and
             (not extended or all(abs(r['speed'])*3.6 <= cap for r in series)) and
             max(errors) <= 1 and p95(cross) <= .30 and p95(heading) <= 3 and max(overshoot) <= 10 and
             max(limited, default=math.inf) <= 10)
    return dict(passed=valid, motion_origin_ns=start, requested_stop_ns=stop, control_count=len(controls),
                route_samples=len(route), drive_samples=len(drive), plateau_samples=len(steady),
                first_in_band_s=(reached['ns'] - start) / 1e9 if reached else None,
                plateau_max_error_kmh=max(errors), plateau_p95_error_kmh=p95(errors),
                ramp_max_error_kmh=max(abs(r['speed'] * 3.6 - mission_kmh(r['ns'] - start, cap)) for r in ramp),
                overspeed_percent=max(overshoot), limited_overspeed_percent=max(limited, default=None),
                cross_p95_m=p95(cross), cross_max_m=max(cross), heading_p95_deg=p95(heading),
                heading_max_deg=max(heading))


def normal_stop(series, trigger, roots, brake, span, complete, power_off, fault, *, approach_mps=20/3.6, braking=False):
    stop_config = STOP_CONFIG_60 if approach_mps == 60/3.6 else STOP_CONFIG_40 if approach_mps == 40/3.6 else STOP_CONFIG
    at_trigger = next(r for r in series if r['ns'] >= trigger)
    physical = next((r for r in series if r['ns'] >= trigger and r['stationary']), None)
    confirm = series[-1]['confirmation_ns']
    handoff = series[-1]['handoff_ns']
    delay = (brake['applied_ns'] - trigger) / 1e6 if brake else None
    ack = any(r['stop_ack'] and r['ns'] >= trigger for r in series)
    held = bool(complete and series[-1]['ns'] - complete >= 1_000_000_000 and
                all(r['stationary'] and r['normal_stop'] for r in series[:-1] if r['ns'] >= complete)
                and series[-1]['stationary'])
    passed = bool(roots and all(r['request_ns'] == trigger + i * PERIOD_NS and r['sequence'] == i
                                for i, r in enumerate(roots.values())) and
                  (.15 < at_trigger['speed'] <= approach_mps + 1/3.6 if braking else
                   abs(at_trigger['speed'] - approach_mps) * 3.6 <= 1) and
                  delay is not None and 0 <= delay <= 230 and physical and span and span >= 60_000_000 and
                  physical['ns'] <= confirm <= trigger + stop_config['braking_timeout_ns'] and
                  complete and confirm <= handoff <= complete <= handoff + 2_000_000_000 and ack and
                  held and power_off and not fault and series[-1]['stop_state'] == 5)
    return dict(passed=passed, brake_response_ms=delay, stop_ack=ack, stop_requests=len(roots),
                trigger_speed_kmh=at_trigger['speed'] * 3.6,
                trigger_sample_offset_ms=(at_trigger['ns'] - trigger) / 1e6,
                distance_to_standstill_m=physical['progress'] - at_trigger['progress'] if physical else None,
                first_standstill_s=(physical['ns'] - trigger) / 1e9 if physical else None,
                confirmation_span_ms=span / 1e6 if span is not None else None, handoff_ns=handoff,
                confirmation_ns=confirm, complete_ns=complete, bms_off=power_off, final_hold=held, fault=fault)
