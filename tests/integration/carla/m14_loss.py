"""M14 functional protection. The physics clock cannot establish a wall deadline."""
import math

from m14_straight20 import STOP_CONFIG


def confirmed_standstill(samples):
    # A single near-zero body sample can occur while the chassis is settling.
    # Return the start of the FIRST confirmed interval. Never search past a
    # confirmed stop to hide later movement.
    start = None
    for row in samples:
        if not row['stationary']:
            start = None
            continue
        if start is None:
            start = row
        if row['ns']-start['ns'] >= STOP_CONFIG['confirmation_ns']:
            return start
    return None


def loss_metrics(case, series, controls, pairs, history, omitted):
    command = case.endswith('-command-loss')
    road = case.removesuffix('-command-loss' if command else '-dropout')
    profiles = {'s01-20': (4500, 20, 2400), 's01-40': (8000, 40, 4400), 'flat-60': (8000, 60, 6000)}
    if road == case or road not in profiles:
        raise ValueError('unknown loss scenario')
    ticks, target, begin = profiles[road]
    if (len(series) != ticks+1 or not controls or not history or len(pairs) != ticks//10 or
            any(b['frame'] != a['frame'] + 1 or abs(b['ns']-a['ns']-10_000_000) > 2
                for a, b in zip(series, series[1:]))):
        raise ValueError('incomplete M14 loss evidence')
    origin = controls[0]['origin_ns']
    first = next((r for r in series if r['protection']), None)
    if not first:
        return dict(passed=False, reason='no protection')
    detection = first['protection_detection_ns']
    last = series[-1]
    if command:
        # Commands are relative to the first controller release. Camera
        # omissions use the physics grid from the beginning of the trial.
        onset = origin + begin*10_000_000
        traces = [r for r in series if r['ns'] >= onset]
        evidence = bool(not omitted and traces and all(r['front_loss_ns'] == onset for r in traces)
                        and not any(r['front_loss_ns'] or r['omissions'] for r in series if r['ns'] < onset)
                        and all(a['omissions'] <= b['omissions'] for a, b in zip(traces, traces[1:]))
                        and first['omissions'] > 0 and not first['rejection'])
        source = dict(omitted_commands=last['omissions'])
    else:
        barriers = sorted(r['barrier_frame'] for r in pairs.values())
        base = series[0]['frame']
        expected = [f for f in barriers if begin <= f-base < begin+30]
        if len(expected) != 3 or expected != omitted:
            raise ValueError('M14 lost camera barriers')
        onset = series[omitted[0]-base]['ns']
        expiry = max(r['scene']['times'][1] for r in history if not r['reason'])
        resumed = [f for f in barriers if f > omitted[-1]]
        evidence = bool(resumed and resumed[0] == omitted[-1]+10 and first['rejection'] == 3 and
                        expiry-10_000_000 <= detection <= expiry+50_000_000 and
                        all(p['scene']['times'][0] < onset for p in history if not p['reason']))
        source = dict(missed_frames=omitted, resumed_pairs=len(resumed), last_scene_expiry_ns=expiry)
    return protection_metrics(series, first, onset, target, evidence, source)


def protection_metrics(series, first, onset, target, evidence, source):
    """Require the same causal pressure response and latched stop for every veto."""
    detection = first['protection_detection_ns']
    last = series[-1]
    extended = target > 20
    pre = [r for r in series[::5] if onset-3_000_000_000 <= r['ns'] < onset]
    protected = [r for r in series[:-1] if r['ns'] >= first['ns']]
    response = next((r for r in protected if r['pressure_pa'] >= 1_000_000 and
                     abs(r['drive_torque_nm']) <= 1), None)
    initial = next((r for r in protected if r['stationary']), None)
    stopped = confirmed_standstill(protected)
    residual = [r for r in protected if initial and r['ns'] >= initial['ns']]
    peak = max((abs(r['speed']) for r in residual), default=None)
    excursion = (max(r['progress'] for r in residual)-min(r['progress'] for r in residual)
                 if residual else None)
    errors = [abs(r['speed']*3.6-target) for r in pre]
    passed = bool(evidence and len(pre) == 60 and all(r['normal'] for r in pre) and
                  all(math.isfinite(e) and e <= 1 for e in errors) and
                  (not extended or all(abs(r['speed'])*3.6 <= target for r in series)) and
                  0 <= detection-onset <= 100_000_000 and detection <= first['ns'] and
                  response and 0 <= response['ns']-detection <= 230_000_000 and
                  stopped and peak <= .05 and last['ns']-stopped['ns'] >= 1_000_000_000 and
                  all(r['stationary'] for r in series if r['ns'] >= stopped['ns']) and
                  all(r['protection'] and not r['normal'] and not r['normal_stop'] and
                      r['protection_detection_ns'] == detection for r in protected) and
                  not any(r['stop_trigger_ns'] for r in series))
    return dict(passed=passed, onset_ns=onset, detected_ns=detection,
                detection_ms=(detection-onset)/1e6, protection_intervals=len(protected),
                pre_samples=len(pre), pre_max_error_kmh=max(errors, default=None),
                trigger_speed_kmh=first['speed']*3.6, final_speed_mps=last['speed'],
                protection_brake_ms=(response['ns']-detection)/1e6 if response else None,
                first_stationary_sample_s=(initial['ns']-detection)/1e9 if initial else None,
                post_first_sample_peak_mps=peak, post_first_sample_excursion_m=excursion,
                standstill_s=(stopped['ns']-detection)/1e9 if stopped else None,
                stop_distance_m=stopped['progress']-first['progress'] if stopped else None, **source)
