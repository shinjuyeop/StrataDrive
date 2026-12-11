#!/usr/bin/env python3
"""Independent sensor/pose audit using evaluation-only ActorSnapshot evidence."""
import argparse
from bisect import bisect_right
import json
import math
from pathlib import Path
from statistics import mean
import subprocess

from evidence_io import json_rows, read_json
from m11_localization import native_input


def wrap(angle):
    return math.remainder(angle, 2*math.pi)


def p95(values):
    return sorted(values)[math.ceil(.95*len(values))-1]


def world_xy(state, offset):
    roll, pitch, yaw = map(math.radians, state['rotation_ue_deg'])
    sr, cr, sp, cp, sy, cy = (math.sin(roll), math.cos(roll), math.sin(pitch),
                              math.cos(pitch), math.sin(yaw), math.cos(yaw))
    x, y, z = offset
    px, py, _ = state['position_ue_m']
    return (px + cp*cy*x + (cy*sp*sr-sy*cr)*y + (-cy*sp*cr-sy*sr)*z,
           -(py + cp*sy*x + (sy*sp*sr+cy*cr)*y + (-sy*sp*cr+cy*sr)*z))


def audit(directory):
    cfg = read_json(directory/'localization-config.json')
    sensor_rows = list(json_rows(directory/'localization-sensors.jsonl'))
    states = list(json_rows(directory/'trace.jsonl'))
    assert len(sensor_rows) == len(states)
    run = read_json(directory/'result.json')
    endurance_ticks = {f'endurance-{minutes}': minutes * 6000 for minutes in (1, 5, 15, 30)}
    expected_ticks = endurance_ticks.get(run.get('classical_case'))
    sensor_tick = float(cfg['sensors']['gnss']['attributes']['sensor_tick'])
    gnss_period = round(sensor_tick * 100) * 10_000_000
    if gnss_period not in (50_000_000, 100_000_000):
        raise ValueError('unknown GNSS acquisition period')
    start = sensor_rows[0]['source_ns']
    imu_static, imu_accel, gyro_static, gyro_turn, truth_turn = [], [], [], [], []
    fix_errors, wheel_errors, gnss_sources, imu_sources = [], [], [], []
    accepted = []
    releases = set()
    speed_origin = None
    lever = cfg['profile']['gnss']['rear_lever_x_m']
    antenna = cfg['sensors']['gnss']['actor_offset_m']
    rear = [antenna[0]-lever, *antenna[1:]]
    for sensor, state in zip(sensor_rows, states):
        frame = sensor['frame']
        gt = state['vehicle_state']
        ns = sensor['source_ns']
        assert frame == gt['frame'] == state['frame'] and sensor['timestamp'] == gt['timestamp']
        assert math.floor(sensor['timestamp']*1e9+.5) == ns
        truth_x, truth_y = world_xy(gt, rear)
        yaw = -math.radians(gt['rotation_ue_deg'][2])
        v_truth = state['physics']['body_forward_velocity_m_s']
        t = (ns-start)*1e-9
        omega = sensor['wheel_omega_rad_s']
        v_wheel = (omega[2]+omega[3])*.355/2
        assert omega == [wheel['solver_omega_rad_s'] for wheel in state['physics']['wheels']]
        wheel_errors.append(abs(v_wheel-v_truth))
        if gnss := sensor['gnss']:
            assert gnss['frame'] == frame and gnss['timestamp'] == sensor['timestamp']
            gnss_sources.append(ns)
            gx, gy = gnss['project_xy_m']
            ax, ay = world_xy(gt, antenna)
            fix_errors.append(math.hypot(gx-ax, gy-ay))
        if imu := sensor['imu']:
            assert imu['frame'] == frame and imu['timestamp'] == sensor['timestamp']
            imu_sources.append(ns)
            a = imu['acceleration_ue_mps2'][0]
            g = imu['gyro_ue_rad_s'][2]
            if .25 <= t <= 1.1:
                imu_static.append(a)
                gyro_static.append(g)
            if 2.2 <= t <= 4.2:
                imu_accel.append(a)
            if 4.5 <= t <= 7.5:
                gyro_turn.append(g)
                truth_turn.append(yaw)
        assert 'pose_input' not in state
        native = state['native']
        if control := native.get('speed_control'):
            speed_origin = control['origin_ns']
            releases.add(control['release_ns'])
        accepted.append(dict(t=t, ns=ns, truth=[truth_x, truth_y, yaw, v_truth],
                             gnss=sensor['gnss']['project_xy_m'] if sensor['gnss'] else None,
                             estimate=native.get('localization'),
                             control=native.get('localization_control'), admission=native.get('admission', {}),
                             protection_ns=native.get('localization_protection_ns', 0),
                             applied=state.get('receipt', {}).get('original_actual', {}).get('admitted_actual', {})))
    imu_gaps = set(b-a for a,b in zip(imu_sources, imu_sources[1:]))
    gnss_gaps = set(b-a for a,b in zip(gnss_sources, gnss_sources[1:]))
    turn = wrap(truth_turn[-1]-truth_turn[0]) / ((len(truth_turn)-1)*.01)
    bias = mean(gyro_static)
    observed_turn = -(mean(gyro_turn)-bias)
    measurements = dict(imu_samples=len(imu_sources), gnss_samples=len(gnss_sources),
        imu_gap_ms=[i/1e6 for i in sorted(imu_gaps)], gnss_gap_ms=[i/1e6 for i in sorted(gnss_gaps)],
        imu_accel_startup_max_mps2=max(abs(s['imu']['acceleration_ue_mps2'][0])
            for s in sensor_rows[:26] if s['imu']),
        gnss_antenna_error_p95_m=p95(fix_errors), stationary_accel_x_mean=mean(imu_static),
        stationary_gyro_z_mean=bias, acceleration_x_mean=mean(imu_accel),
        gyro_project_turn_mean_rad_s=observed_turn, truth_turn_mean_rad_s=turn,
        wheel_speed_error_p95_mps=p95(wheel_errors), gnss_forward_lever_m=lever)
    checks = dict(cadence=len(imu_sources) == len(sensor_rows)-1 and
                  all(abs(gap-10000000) <= 1 for gap in imu_gaps) and
                  len(gnss_sources) > 1 and all(abs(gap-gnss_period) <= 4 for gap in gnss_gaps),
                  gnss_projection=p95(fix_errors) <= .25,
                  stationary_bias=abs(bias-.005) <= .002 and abs(mean(imu_static)) <= .15,
                  positive_acceleration=mean(imu_accel) >= .2,
                  wheel_speed=p95(wheel_errors) <= .20)
    if cfg['route'] != 'straight':
        checks['yaw_sign'] = observed_turn * turn > 0 and abs(turn) >= .001
    complete = (len(states) == expected_ticks + 1 and run.get('requested_ticks') == expected_ticks
                if expected_ticks else len(states) == cfg['profile']['ticks'] + 1)
    report = dict(mode=cfg['mode'], route=cfg['route'], seed=cfg['seed'], measurements=measurements,
                  checks=checks, completed=complete)
    if cfg['mode'] != 'sensors':
        evaluate_pose(directory, cfg, report, accepted, speed_origin, releases, bool(expected_ticks))
    report['passed'] = all(checks.values())
    return report, accepted


def route_projection(point, route):
    x, y = point
    nearest = (float('inf'), 0, 0)
    progress = 0
    for a, b in zip(route, route[1:]):
        ax, ay = a['x'], -a['y']
        dx, dy = b['x']-ax, -b['y']-ay
        length = math.hypot(dx, dy)
        t = min(1, max(0, ((x-ax)*dx+(y-ay)*dy)/length**2))
        distance = math.hypot(x-ax-t*dx, y-ay-t*dy)
        if distance < nearest[0]:
            nearest = (distance, progress+t*length, math.atan2(dy, dx))
        progress += length
    return nearest


def errors(estimate, truth):
    x, y, yaw, speed, _ = estimate['state']
    tx, ty, tyaw, tspeed = truth
    return math.hypot(x-tx, y-ty), abs(math.degrees(wrap(yaw-tyaw))), abs(speed-tspeed)


def evaluate_pose(directory, cfg, report, samples, speed_origin, releases, endurance):
    stamps = [row['ns'] for row in samples]
    checked = range(speed_origin+1400000000, stamps[-1]+1, 20000000)
    rows = [samples[bisect_right(stamps, release)-1] for release in checked]
    def fresh(estimate, release):
        return estimate is not None and estimate['status']==1 and all(
            0 <= release-estimate[key] <= age for key, age in (
                ('source_ns', 30000000), ('imu_ns', 20000000), ('gnss_ns', 149999999), ('wheel_ns', 30000000)))
    valid = [(release, row) for release, row in zip(checked, rows) if fresh(row['estimate'], release)]
    if cfg['fault']:
        selected = next(row['protection_ns'] for row in samples if row['protection_ns'])
        invalid_release = next(release for release, row in zip(checked, rows)
                               if not fresh(row['estimate'], release))
        subsequent = [row for row in samples if row['ns']>=selected]
        protected = [row for row in subsequent if row['applied'].get('protection')]
        braking = next(row['ns'] for row in protected if
            abs(row['applied']['torque_nm'])<=1 and row['applied']['pressure_pa']>=1000000)
        stopped = next(row['ns'] for row in subsequent if abs(row['truth'][3])<=.05)
        report['fault'] = dict(kind=cfg['fault'], selected_ns=selected, invalid_release_ns=invalid_release,
            protected_frames=len(protected), final_speed_mps=samples[-1]['truth'][3],
            first_protected_ns=protected[0]['ns'], response_ms=(braking-selected)/1e6,
            stop_ms=(stopped-selected)/1e6, reasons=sorted(set(row['estimate']['reason'] for row in subsequent)))
        report['checks'].update(fault_detected=selected==invalid_release,
            no_estimate_used_after_latch=all(row['control'] is None for row in subsequent),
            no_normal_after_protection=all(not row['applied'].get('normal') for row in subsequent),
            protected_actual=braking-selected<=230000000,
            physical_stop=stopped-selected<=5000000000 and abs(samples[-1]['truth'][3])<=.05)
        return
    differences = [errors(row['estimate'], row['truth']) for _, row in valid]
    report['pose'] = dict(
        planned_releases=len(checked), valid_releases=len(valid), coverage=len(valid)/len(checked),
        position_p95_m=p95([row[0] for row in differences]),
        yaw_p95_deg=p95([row[1] for row in differences]),
        speed_p95_mps=p95([row[2] for row in differences]))
    stat = report['pose']
    report['checks'].update(cadence_and_horizon=report['completed'],
        pose_coverage=stat['coverage']>=.99, position_error=stat['position_p95_m']<=.30,
        yaw_error=stat['yaw_p95_deg']<=3, speed_error=stat['speed_p95_mps']<=.20,
        controller_releases=all(release in releases for release in checked))
    if cfg['mode']=='shadow':
        report['checks']['shadow_no_pose_consumer']=all(row['control'] is None for row in samples)
        return
    route = read_json(directory/'result.json')['route_profile']['definition']['points']
    source_by_ns = {row['estimate']['source_ns']:row['estimate'] for row in samples if row['estimate']['status']==1}
    consumed = set(row['control'] for row in samples if row['control'])
    initial = source_by_ns[min(consumed)]
    distance, progress, heading = route_projection(initial['state'][:2], route)
    initial_yaw = abs(math.degrees(wrap(initial['state'][2]-heading)))
    projections = [route_projection(row['truth'][:2], route) for row in rows]
    plateau_origin = samples[0]['ns'] if endurance else speed_origin
    speed_reference = .5 if endurance else 2
    plateau = [row['truth'][3] for row in rows if 7.0 <= ((row['ns']-plateau_origin)*1e-9) < 10.0]
    report['closed_loop'] = dict(used_estimates=len(consumed), initial_cross_track_m=distance,
        initial_progress_m=progress, initial_heading_deg=initial_yaw, progress_m=max(row[1] for row in projections),
        cross_track_p95_m=p95([row[0] for row in projections]),
        max_cross_track_m=max(row[0] for row in projections),
        route_yaw_p95_deg=p95([abs(math.degrees(wrap(row['truth'][2]-projection[2])))
                              for row, projection in zip(rows, projections)]),
        peak_speed_mps=max(row['truth'][3] for row in rows),
        plateau_speed_mae_mps=mean(abs(v-speed_reference) for v in plateau))
    control = report['closed_loop']
    report['checks'].update(
        estimated_pose_used=len(consumed)==len(checked) and consumed.issubset(source_by_ns),
        initial_route_gate=distance<=.30 and progress<=2 and initial_yaw<=3,
        nominal_authority=all(not row['protection_ns'] for row in samples),
        route_progress=control['progress_m']>=cfg['case']['completion_m'],
        route_tracking=control['cross_track_p95_m']<=.30 and control['max_cross_track_m']<=.60
                        and control['route_yaw_p95_deg']<=3,
        speed_reference=control['peak_speed_mps']<=speed_reference+(.1 if endurance else .2) and
                        control['plateau_speed_mae_mps']<=(.10 if endurance else .20))


def replay(directory, executable):
    cfg=read_json(directory/'localization-config.json')
    rows=list(json_rows(directory/'localization-sensors.jsonl'))
    clock=0x4D3746554E435449
    results={}
    for fault in ('none','gnss','imu','wheel','epoch','clock','reverse'):
        packets=[]
        for i,row in enumerate(rows):
            active=650<=i<700
            epoch=41 if active and fault=='epoch' else 42
            domain=clock+1 if active and fault=='clock' else clock
            source=rows[i-1] if i==650 and fault=='reverse' else row
            packets.append(native_input(source, epoch, domain, omit=fault if active else None, replay=True))
        process=subprocess.run([str(executable),'--localization-replay',
                                str(cfg['initial_yaw_rad']),str(cfg['profile']['gnss']['rear_lever_x_m'])],
                               input='\n'.join(packets)+'\n', text=True, capture_output=True, check=True)
        estimates=[json.loads(line) for line in process.stdout.splitlines()]
        assert len(estimates)==len(rows) and estimates[649]['status']==1
        if fault=='none':
            live=[row['native']['localization'] for row in json_rows(directory/'trace.jsonl')]
            assert live==estimates
            results[fault]={'identical_native_records': len(estimates)}
            continue
        first=next(q for q in estimates[650:] if q['status']==3)
        assert all(q['status']==3 for q in estimates[710:])
        if fault in ('imu','wheel','gnss'):
            source=first[fault+'_ns']
            bound={'imu':20000000, 'wheel':30000000, 'gnss':250000000}[fault]
            assert bound <= first['source_ns']-source <= bound+10000001
        result = dict(first_unavailable=first['source_ns'], reason=first['reason'])
        if fault in ('imu','wheel','gnss'):
            result['source_age_at_unavailable_ns'] = first['source_ns']-source
        if fault=='gnss':
            degraded = next(q for q in estimates[650:] if q['status']==2)
            age = degraded['source_ns']-degraded['gnss_ns']
            assert 150000000<=age<=160000001
            result['source_age_at_degraded_ns'] = age
        results[fault]=result
    return results


def plot(samples, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    valid = [row for row in samples if row['estimate']['status'] in (1, 2)]
    t = [row['t'] for row in valid]
    fig, axes = plt.subplots(2, 2, figsize=(11, 7), layout='constrained')
    ax = axes[0, 0]
    origin_x, origin_y, origin_yaw, _ = samples[0]['truth']
    c, s = math.cos(origin_yaw), math.sin(origin_yaw)
    def route_axes(values):
        coordinates = ((x-origin_x, y-origin_y) for x, y in values)
        return zip(*((c*x+s*y, -s*x+c*y) for x, y in coordinates))
    ax.plot(*route_axes(row['truth'][:2] for row in samples), label='Ground truth', color='#182b49', linewidth=2)
    ax.plot(*route_axes(row['estimate']['state'][:2] for row in valid), label='EKF', color='#0c8067')
    ax.scatter(*route_axes(row['gnss'] for row in samples if row['gnss']), s=8,
               label='GNSS antenna', color='#a64000', alpha=.45)
    ax.set(title='Rear-axle path and GNSS fixes', xlabel='Forward from start (m)', ylabel='Left from start (m)')
    ax.legend()
    error = list(zip(*(errors(row['estimate'], row['truth']) for row in valid)))
    ax = axes[0, 1]
    ax.plot(t, error[0], label='Position (m)')
    ax.plot(t, error[2], label='Speed (m/s)')
    twin = ax.twinx()
    twin.plot(t, error[1], color='#a64000', label='Yaw (deg)')
    ax.set(title='Absolute errors', xlabel='Simulation time (s)')
    twin.set_ylabel('Yaw (deg)')
    ax.legend(loc='upper left')
    twin.legend(loc='upper right')
    ax = axes[1, 0]
    ax.plot(t, [math.sqrt(row['estimate']['covariance'][0][0]+row['estimate']['covariance'][1][1])
                for row in valid], label='sqrt(var x + var y) (m)', color='#0c8067')
    twin = ax.twinx()
    nis = [(row['t'], row['estimate']['gnss_nis']) for row in valid if row['estimate']['gnss_nis'] is not None]
    twin.scatter(*zip(*nis), s=8, color='#a64000')
    twin.axhline(9.21, linestyle='--', linewidth=1, color='#a64000')
    twin.set_ylabel('GNSS NIS')
    ax.set(title='Covariance and GNSS innovation', xlabel='Simulation time (s)')
    ax.legend()
    ax = axes[1, 1]
    ax.step([row['t'] for row in samples], [row['estimate']['status'] for row in samples], where='post')
    ax.set(yticks=[0, 1, 2, 3], yticklabels=['Initializing', 'Valid', 'Degraded', 'Unavailable'],
           title='Localization state', xlabel='Simulation time (s)')
    for row in samples:
        if row['protection_ns']:
            ax.axvline(row['t'], color='#a64000', linestyle='--', label='Protection')
            ax.legend()
            break
    fig.savefig(path, dpi=140)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--plot', type=Path)
    parser.add_argument('--replay', type=Path, help='native wheel probe executable')
    args = parser.parse_args()
    report, samples = audit(args.trial)
    if args.plot:
        plot(samples, args.plot)
    if args.replay:
        report['replay'] = replay(args.trial, args.replay)
    args.output.write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
