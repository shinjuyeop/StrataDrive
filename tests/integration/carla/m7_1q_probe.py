#!/usr/bin/env python3
"""Native Actual -> server admission -> NoDrive functional closed loop.

Only this adapter owns CARLA stage/advance. No synthetic command/Actual fixture,
no corrected-wheel fallback, no timestamp repair, no general driving acceptance.
"""
import argparse
import copy
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import select
import signal
import shutil
import socket
import subprocess
import sys
import time
import traceback

import carla
from audit_m7_1r_work import validate as validate_work, f32
from m7_1k_server_probe import FIELDS
from m7_sensor_capture import Capture
from m7_1p_bridge import aligned_snapshot, require, DOMAIN, SOURCE
from m11_localization import native_profile


def native_command(a, actor_id, route, native_route, localization, classical, wall_enable, link_args):
    """Build the existing native wire-client argv for a bound CARLA actor."""
    mode = '--native-solver-work' if a.solver_work else '--native-actual-export'
    command = [str(a.native.resolve()), mode, '1', '42', '7', str(actor_id)]
    if a.scenario:
        command.extend(['--scenario', str(a.scenario)])
    if a.simulation_continuous:
        command.extend(['--sim-horizon-ms', str(route['ticks']*10 if route else 60000)])
    if a.speed_loop:
        profiles = {'none': 'v1', 'normal-stop': 'v1-stop', 'input-loss': 'v1-input-loss',
                    'stop-protection': 'v1-stop-protection',
                    'pedestrian-simulation': f'm10-pedestrian:{wall_enable}' if wall_enable is not None else ''}
        command.extend(['--speed-profile', profiles[a.speed_terminal]])
    if route and (not localization or localization['mode']=='control'):
        command.extend(['--route', str(native_route)])
    if localization:
        command.extend(['--speed-profile', native_profile(localization)])
    if a.classical:
        depth = json.dumps(str(a.output/'live-depth.bgra'))
        wider = int(classical.get('corridor_half_width_m') in (1.45, 1.65))
        command.extend(['--classical', f"{classical['speed_cap_mps']} 1 {depth} {wider}"])
        if classical.get('front_command_loss_ms'):
            command.extend(['--diagnostic-fault', 'front-command-loss'])
    if a.learned_shadow:
        command.extend(['--learned-shadow', str(a.learned_shadow)])
    if a.learned_control:
        command.extend(['--learned-control', f'{a.learned_fault} {json.dumps(str(a.learned_control))}'])
    if a.supervised_speed:
        command.extend(['--supervised-speed', a.supervised_speed])
    if a.diagnostic_fault is not None:
        command.extend(['--diagnostic-fault', a.diagnostic_fault])
    if a.sampled_actual:
        command.extend(['--admission-profile', 'sampled-actual-v1'])
    if a.fault=='wall-gap':
        command.extend(['--wall-watch', str(a.output/'native-wall.csv')])
    if a.terminal_response:
        command.extend(['--wall-response', str(a.output/'terminal.jsonl')])
    return command + link_args


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--native', type=Path, required=True)
    p.add_argument('--model', type=Path, required=True)
    p.add_argument('--fault', choices=('none', 'credit', 'command', 'snapshot','work-missing','work-duplicate','ev-ack-missing','ev-ack-duplicate','ev-ack-energy','rgb-drop','protection','perception-disconnect','wall-gap','client-loss','native-stall','pose-stale'), default='none')
    p.add_argument('--ticks', type=int, default=400)
    p.add_argument('--solver-work', action='store_true')
    p.add_argument('--completed-visual', action='store_true')
    p.add_argument('--parked-low-beams', action='store_true')
    p.add_argument('--compact-work', action='store_true')
    p.add_argument('--scenario', type=Path)
    p.add_argument('--cameras', action='store_true')
    p.add_argument('--m10-functional-camera', nargs=3, type=Path)
    p.add_argument('--record-video', action='store_true')
    p.add_argument('--live-view', action='store_true')
    p.add_argument('--terminal-response', action='store_true')
    p.add_argument('--simulation-continuous', action='store_true')
    p.add_argument('--speed-loop', action='store_true')
    p.add_argument('--route-profile', type=Path)
    p.add_argument('--propulsion-aware', action='store_true')
    p.add_argument("--speed-terminal",choices=("none","normal-stop","input-loss","stop-protection"),default="none")
    p.add_argument('--diagnostic-fault',choices=('none','input-loss','stop-ack-loss','front-command-loss','braking-timeout','front-link-failure'))
    p.add_argument('--sampled-actual',action='store_true')
    p.add_argument('--supervised-speed',help='opt-in state supervisor/governor, fixed road load minimum:maximum in N')
    p.add_argument('--supervised-recovery',action='store_true')
    from m11_localization import LocalizationSensors, profile_args, configure, native_input
    from m11_metric_camera import MetricCamera, M14_PROFILES, metric_args, metric_config
    profile_args(p)
    metric_args(p)
    a = p.parse_args()
    metric = metric_config(a)
    if a.parked_low_beams and not a.completed_visual:
        p.error("--parked-low-beams requires --completed-visual")
    if a.supervised_recovery and not (a.supervised_speed and a.speed_terminal=='none' and a.fault=='none' and a.ticks==6000):p.error('supervised recovery requires supervised speed, no terminal override and 6000 ticks')
    if a.supervised_speed:
        try:
            bounds=tuple(map(float,a.supervised_speed.split(':')))
            if len(bounds)!=2 or not all(map(math.isfinite,bounds)) or bounds[0]>bounds[1]:raise ValueError()
        except ValueError:p.error('supervised-speed requires finite ordered minimum:maximum newtons')
        if not (a.speed_loop and a.simulation_continuous and a.solver_work and a.speed_terminal in ('none','input-loss')):
            p.error('supervised-speed currently requires simulation speed loop, nominal or input-loss')
    require(not a.sampled_actual or (a.diagnostic_fault is not None and a.solver_work),'sampled Actual diagnostic work scope')
    require(not (a.record_video or a.live_view) or (a.cameras and a.fault=='none'), 'video requires nominal cameras')
    require(a.speed_terminal=="none" or (a.speed_loop and a.fault=="none"),"terminal speed scope")
    from m8_route_contract import load_route, pose_from_snapshot
    route=load_route(a.route_profile, collection=a.classical_collection,
              endurance=bool(a.classical and a.metric_camera and a.metric_camera[1].startswith('endurance-'))) if a.route_profile else None
    localization, route = configure(a, route)
    stop30=route is not None and route['schema']=='m8-normal-stop30-v1'
    require(a.diagnostic_fault is None or (stop30 and a.fault=='none' and a.speed_terminal=='none'),'diagnostic STOP30 scope')
    require(not (a.record_video or a.live_view) or stop30, 'video requires fixed STOP30 profile')
    if stop30:
        require(not a.propulsion_aware and a.fault=='none' and a.speed_terminal=='none','stop30 frozen nominal scope')
        a.speed_terminal='normal-stop30'
    feasibility=None
    if a.propulsion_aware:
        require(route is not None and route['schema'].startswith('m8-reference-'),'propulsion-aware route scope')
        from m8_reference_feasibility import require_feasible_route
        feasibility=require_feasible_route(route)
    require(not route or (a.simulation_continuous and not a.speed_loop and not a.scenario and a.ticks==route["ticks"] and a.fault in ("none","snapshot","work-missing","pose-stale")), "route scope")
    require(a.fault!="pose-stale" or route is not None,"pose fault scope")
    require(150 <= a.ticks <= ((route["ticks"] if route else 6000) if a.simulation_continuous else 950), 'bounded functional horizon')
    require(not a.speed_loop or (a.simulation_continuous and not a.scenario and a.ticks==(900 if a.m10_functional_camera else 6000 if a.supervised_recovery else 4000) and a.fault in ('none','snapshot','work-missing')), 'speed loop scope')
    require(not a.simulation_continuous or (a.solver_work and (a.scenario or a.speed_loop or route) and not a.compact_work and (a.fault=='none' or a.speed_loop or route)),
            'continuous simulation requires original work/scenario and streaming raw trace')
    require(not a.compact_work or (a.solver_work and a.fault!='client-loss'), 'compact journal requires surviving owner and work')
    require(a.fault!='rgb-drop' or a.cameras, 'RGB fault requires cameras')
    require(not a.scenario or a.solver_work, 'scenario requires settled work')
    require(a.fault not in ('protection','perception-disconnect') or (a.solver_work and a.ticks==400), 'protection case requires 400 settled intervals')
    require(a.fault!='wall-gap' or a.solver_work, 'wall gap requires observed work')
    require(not a.terminal_response or a.fault=='wall-gap', 'terminal response requires wall gap')
    simulation_camera_profile = None
    if a.m10_functional_camera:
        require(a.solver_work and a.speed_loop and a.cameras and a.simulation_continuous and
                a.speed_terminal=='none' and a.fault=='none' and not a.supervised_speed, "functional camera scope")
        simulation_camera_profile = json.loads(a.m10_functional_camera[0].read_text())
        require(simulation_camera_profile['id']=='m10-functional-stop-sim-v1' and
                simulation_camera_profile['ticks']==a.ticks and simulation_camera_profile['physics_ms']==10 and
                simulation_camera_profile['camera_hz']==10 and simulation_camera_profile['scene_lifetime_ms']==200,
                "functional camera profile")
    a.output.mkdir(parents=True, exist_ok=False)
    report = dict(status='FAIL', normal_driving_enabled=False, interval_work_valid=False,
                  mode='native eight-role functional Actual connection', fault=a.fault, cases=[])
    report['execution_profile']=(route['schema'] if stop30 or route['schema'].startswith('m8-reference-') else 'm8-route-v1') if route else ('m8-speed-v1' if a.speed_loop else 'm7-simulation-time-v1')
    if simulation_camera_profile:
        report['execution_profile']=simulation_camera_profile['id']
        report['camera_profile']=simulation_camera_profile
        a.speed_terminal='pedestrian-simulation'
    if a.supervised_speed:
        report['base_execution_profile']=report['execution_profile']
        report['execution_profile']='m10-native-supervised-recovery-v1' if a.supervised_recovery else 'm10-native-supervised-speed-v1'
        report['road_load_bounds_n']=bounds
        report['learned_model']='NOT_RUN_CLASSICAL_FALLBACK'
    if route:
        report['route_profile']=dict(definition=route,sha256=hashlib.sha256(a.route_profile.read_bytes()).hexdigest())
        (a.output/'frozen-route.json').write_bytes(a.route_profile.read_bytes())
    report['propulsion_aware']=a.propulsion_aware
    if a.propulsion_aware:report['allocation_feedback_schema']=3
    if feasibility:report['reference_feasibility']=feasibility
    report['speed_terminal']=a.speed_terminal
    if a.record_video:report['video_profile']='chase-rgb-960x540-20hz-v1'
    if a.live_view:report['live_view_profile']='chase-rgb-960x540-latest-frame-v1'
    report['speed_loop']=a.speed_loop
    report['continuous_simulation']=a.simulation_continuous
    report['requested_ticks']=a.ticks
    report['wall_runtime_accepted']=False
    if a.scenario:
        report['scenario'] = dict(path=str(a.scenario),sha256=hashlib.sha256(a.scenario.read_bytes()).hexdigest(),text=a.scenario.read_text())
    events = []
    endurance = bool(a.classical and a.metric_camera[1].startswith('endurance-'))
    event_stream = gzip.open(a.output/'events.jsonl.gz', 'xt', compresslevel=1) if endurance else None
    client = carla.Client('127.0.0.1', a.rpc_port)
    client.set_timeout(10)
    link_sender = link_receiver = None
    world = original = actor = process = stderr = collector = collector_stderr = None
    diagnostic_count=0
    capture = Capture(a.output,a.fault=='rgb-drop',1201 if a.simulation_continuous else 256,a.record_video,a.live_view) if a.cameras and not (simulation_camera_profile or metric) else None
    perception = None
    metric_camera = None
    visual = None
    bound = False
    session, run = '0', ''
    key = os.environ['STRATADRIVE_M7_OWNER_KEY']
    history = {}
    count = normal = empty = stopped = 0
    work_sum = [0.,0.,0.,0.]
    ineligible = []
    recovery_dir = os.getenv("STRATADRIVE_M12_LATCH_DIR")
    measure_ledger = os.getenv("STRATADRIVE_M12_LEDGER_TIMING") == "1"
    streamed_plant = os.getenv("STRATADRIVE_M12_STREAM_PLANT") == "1"
    sim_step_wall_ms = int(os.getenv("STRATADRIVE_M12_SIM_STEP_WALL_MS", "0"))
    require(not sim_step_wall_ms or (streamed_plant and 10<=sim_step_wall_ms<=250),
            "declared simulation pacing requires the streamed Plant profile")
    next_advance_ns = 0
    if sim_step_wall_ms:
        report['simulation_pacing_ms']=sim_step_wall_ms
    recovery_receipt = None
    protection_dir = os.getenv("STRATADRIVE_M12_PROTECT_DIR")
    control_lost_ns = None
    if recovery_dir:
        import receipt_ledger
        recovery_dir = Path(recovery_dir)
        require(a.solver_work and a.fault == 'none' and not a.supervised_recovery,
                'Host recovery uses a single solver-work session')
    settlements = 0
    stopped_frame = None
    raw = gzip.open(a.output/'trace.jsonl.gz','wt',compresslevel=1) if a.simulation_continuous else (a.output/'trace.jsonl').open('w')
    deferred_records = []
    native_stopped=False
    loc_sensors=None
    report['compact_solver_work']=a.compact_work

    def case(name, ok, **kw):
        report['cases'].append(dict(name=name, status='PASS' if ok else 'FAIL', **kw))
        require(ok, name)

    def rpc(op, record=True, **kw):
        req = dict(op=op, **kw)
        if op not in ('describe', 'bind'):
            req.update(session=session, run=run)
        req['owner_key'] = key
        result = json.loads(client.m7_nodrive(json.dumps(req)))
        if record:
            event = dict(request={k:v for k,v in req.items() if k not in ('owner_key','protect_key')}, response=result)
            if event_stream:
                event_stream.write(json.dumps(event,separators=(',',':'))+'\n')
            else:
                events.append(event)
        return result

    try:
        report['client_version'] = client.get_client_version()
        report['server_version'] = client.get_server_version()
        case('version', report['client_version'] == report['server_version'] == '294096e-dirty')
        world = client.get_world()
        case('dedicated_world', world.get_map().name.endswith('/'+(route['map'] if route else 'Town03_Opt')) and not list(world.get_actors().filter('vehicle.*')))
        original = world.get_settings()
        report['original_settings'] = {k:getattr(original,k) for k in FIELDS}
        settings = world.get_settings()
        settings.synchronous_mode, settings.fixed_delta_seconds, settings.no_rendering_mode = True, .01, not a.cameras
        settings.substepping, settings.max_substep_delta_time, settings.max_substeps = True, .01, 10
        world.apply_settings(settings)
        world.tick()  # sole unbound initialization tick, before ego creation
        blueprint = world.get_blueprint_library().find('vehicle.lincoln.mkz_2020')
        blueprint.set_attribute('role_name', 'm7_native_actual_functional')
        spawn = None if route else world.get_map().get_spawn_points()[0]
        if route:
            case('route_map',world.get_map().name.split('/')[-1]==route['map'] and hashlib.sha256(world.get_map().to_opendrive().encode()).hexdigest()==route['xodr_sha256'])
            first=route['points'][0]
            spawn=carla.Transform(carla.Location(x=first['x'],y=first['y'],z=first['z']+.3),carla.Rotation(yaw=first['yaw'],pitch=first['pitch']))
            shift=spawn.transform(carla.Location(x=route['rear_axle_actor_m'][0],y=route['rear_axle_actor_m'][1],z=0))
            spawn.location.x+=first['x']-shift.x;spawn.location.y+=first['y']-shift.y
        report['route_fixture'] = dict(map=world.get_map().name,spawn_index=None if route else 0,seed=dict(engine_fixed_seed=0,traffic_randomness='none'),
            weather='ClearNoon',traffic=False,controller='M8 PurePursuit + SpeedPI' if route else ('M8 SpeedPI; no route following' if a.speed_loop else 'fixed requests; no route following'),
            spawn=dict(x=spawn.location.x,y=spawn.location.y,z=spawn.location.z,
                       roll=spawn.rotation.roll,pitch=spawn.rotation.pitch,yaw=spawn.rotation.yaw),
            opendrive_sha256=hashlib.sha256(world.get_map().to_opendrive().encode()).hexdigest())
        world.set_weather(carla.WeatherParameters.ClearNoon)
        actor = world.spawn_actor(blueprint, spawn)
        if a.completed_visual:
            require(a.solver_work and a.fault in ('none','perception-disconnect') and a.ticks==400 and not a.cameras and not route,
                    'completed visual sampling requires the 400-step nominal physical fixture')
            from completed_scene_sample import CompletedSceneSample
            visual=CompletedSceneSample(world,actor,carla,a.output,a.parked_low_beams)
        if route:world.tick()  # unbound initialization: obtain original actor snapshot before bind
        if localization:
            loc_sensors = LocalizationSensors(world, actor, localization, route['rear_axle_actor_m'],
                                             route['points'][0], a.output)
        if capture: capture.attach(world,actor,carla)
        if metric:
            metric_camera = MetricCamera(metric, a.output, world.get_snapshot().frame)
            metric_camera.attach(world, actor, spawn, carla)
        if simulation_camera_profile:
            from m10_simulation_camera import SimulationCamera
            perception = SimulationCamera(
                simulation_camera_profile, *a.m10_functional_camera[1:], a.output, world.get_snapshot().frame)
            perception.attach(world, actor, spawn, carla)
        model_hash = hashlib.sha256(a.model.read_bytes()).hexdigest()
        if a.speed_loop or route:
            model=json.loads(a.model.read_text())
            case('speed_calibration',model['mass_kg']==1696 and all(w['radius_m']==.355 for w in model['wheels']))
        walker_binding = {}
        if a.classical and metric_camera.case in ('f03-pedestrian', 's01-20-crossing'):
            target = metric_camera.classical['target']
            walker_binding = dict(fixture_walker_actor=str(metric_camera.targets[target['name']].id),
                                  fixture_walker_stop_after=str(target['stop_after_ticks']))
            if metric_camera.case == 's01-20-crossing':
                walker_binding.update(fixture_walker_start=str(target['start_tick']),
                                      fixture_walker_mm_per_s=str(round(target['cross_speed_mps'] * 1000)))
        lead_binding = {}
        target = metric_camera.classical.get("target", {}) if a.classical else {}
        if deceleration := target.get("deceleration"):
            lead_binding["fixture_lead"] = {
                "actor": str(metric_camera.targets[target["name"]].id),
                "first_tick": str(deceleration["first_tick"]),
                "last_tick": str(deceleration["last_tick"]),
                "initial_mm_per_s": str(round(target["speed_mps"] * 1000)),
                "final_mm_per_s": str(round(deceleration["speed_mps"] * 1000)),
            }
        binding = rpc('bind', actor=str(actor.id), application='42', model_sha256=model_hash,
                      **walker_binding, **lead_binding)
        bound, session, run = binding['locked'], binding['session'], binding['run']
        report['binding'] = dict(binding)
        if walker_binding:
            case('finite_pedestrian_script', binding.get('fixture_walker_stop_after') ==
                 walker_binding['fixture_walker_stop_after'])
            if 'fixture_walker_start' in walker_binding:
                case('timed_pedestrian_crossing', all(binding.get(k) == v for k, v in walker_binding.items()))
        if lead_binding:
            case('finite_lead_script', binding.get('fixture_lead_actor') == lead_binding['fixture_lead']['actor'])
        report['admission_profile']='sampled-actual-v1' if a.sampled_actual else 'whole-interval-v1'
        case('admission_profile_binding',binding.get('admission_profile','whole-interval-v1')==report['admission_profile'])
        native_route=a.output/'route.txt'
        if route:
            geometry=rpc('geometry');report['route_geometry']=geometry
            rear=geometry['geometry']['wheels'][2:]
            measured=[sum(w['px_rest_actor_m'][j] for w in rear)/2 for j in range(3)]
            case('route_rear_axle_geometry',geometry['ok'] and geometry['geometry']['valid'] and all(abs(x-y)<.001 for x,y in zip(measured,route['rear_axle_actor_m'])))
            if localization:
                report['execution_profile'] = metric_camera.classical['id'] if a.classical else localization['profile']['id']
                if a.classical:
                    report['classical_case'] = metric_camera.classical['name']
            profile = M14_PROFILES.get(report['execution_profile'])
            planned_header = (profile[1] if profile else 'PROFILE M11-3') + '\n'
            native_route.write_text((planned_header if a.classical else 'PROFILE M11\n' if localization else ('PROFILE '+route['scenario']+('v2' if route['schema']=='m8-reference-v2' else '')+('_AW' if a.propulsion_aware else '')+'\n') if stop30 or route['schema'].startswith('m8-reference-') else '')+''.join(f"{p['x']:.17g} {-p['y']:.17g}\n" for p in route['points']))
        case('compact_work_binding',binding.get('compact_solver_work',False)==a.compact_work)
        case('native_binding', binding['ok'] and binding['effort_profile'] == 'virtual-ev-v1-native-functional' and
             binding['model_sha256'] == model_hash and binding['application'] == '42' and binding['physics']['inputs_zero'])
        frame, end = int(binding['frame']), binding['simulation_seconds']
        if perception: case('camera_created_before_exclusive_bind', perception.binding_frame==frame)
        if metric_camera: case('metric_pair_created_before_exclusive_bind', metric_camera.binding_frame==frame)
        ph = binding['physics']
        case('vehicle320_profile', ph['vehicle_substeps_low'] == ph['vehicle_substeps_high'] == 320)
        snapshot, delivery = aligned_snapshot(world.get_snapshot, frame)
        case('initial_clock', snapshot.timestamp.elapsed_seconds == end and
             math.floor(end*1e9+.5) == int(binding['logical_begin_ns']))
        stderr = (a.output/'native.stderr').open('w')
        if a.diagnostic_fault is not None or a.supervised_speed:
            collector_stderr=(a.output/'diagnostic-collector.stderr').open('w')
            collector=subprocess.Popen([str(a.native.resolve()),'--record-diagnostics',str(a.output/'diagnostic-store')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=collector_stderr,text=True)
        link_args = []
        if a.fault == 'perception-disconnect':
            link_sender, link_receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            link_receiver.setblocking(False)
            link_args = ['--perception-link-probe', f'{link_receiver.fileno()}:{world.id}']
        command = native_command(a, actor.id, route, native_route, localization,
                                 metric_camera.classical if metric_camera else None,
                                 perception.wall_enable if perception else None, link_args)
        if os.environ.get('STRATADRIVE_M12_BRIDGE'):
            if not (a.classical and a.simulation_continuous and a.solver_work) or a.learned_shadow or link_args:
                raise ValueError('distributed fixture requires an M11 active planning simulation route')
            bridge = json.loads(Path(os.environ['STRATADRIVE_M12_BRIDGE']).read_text())
            report['runtime_location'] = 'NX: authenticated distributed barrier'
            report['target_binary_sha256'] = bridge['target_binary_sha256']
            command = [sys.executable, bridge['proxy'], *command]
        process = subprocess.Popen(command, pass_fds=(link_receiver.fileno(),) if link_receiver else (), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True)
        if a.classical:
            sensors = metric_camera.sensors
            process.stdin.write(f'METRIC_INIT {world.id} {actor.id} {sensors["rgb"].id} {sensors["depth"].id} {metric_camera.wall_enable_ns}\n')
        receipt = None
        previous_work_record = None
        application=42
        previous_barrier_ns = None
        for i in range(a.ticks+int(a.solver_work)):
            if endurance and i%100==0:
                require(shutil.disk_usage(a.output).free >= 2*(1 << 30), 'Host evidence storage reserve')
            record = dict(index=i, frame=frame, simulation_seconds=end, physics=ph,
                          wall_begin_ns=time.monotonic_ns())
            try:
                if i==200 and a.fault=='native-stall':
                    # Stop ONLY our child at a completed physics barrier. No
                    # further input is sent, so resuming for cleanup cannot drive.
                    process.send_signal(signal.SIGSTOP);native_stopped=True
                    begin=time.monotonic_ns()
                    require(not select.select([process.stdout],[],[],10)[0], 'stalled native produced a reply')
                    record['host_watchdog']=dict(begin_ns=begin,detected_ns=time.monotonic_ns(),timeout_seconds=10,
                        fault='owned native process SIGSTOP; no input/tick while waiting')
                    stopped_frame=frame
                    case('host_watchdog_no_tick',rpc('describe')['frame']==str(frame))
                    report['fault_observed']='host liveness timeout; no fabricated Actual or physical stop claim'
                    break
                if a.fault == 'snapshot' and i == 200:
                    record['fault'] = 'withheld current snapshot; previous object and timestamp retained'
                    # Explicit local delivery fault; no extra tick or timestamp repair.
                    getter = lambda: previous_snapshot
                else:
                    getter = world.get_snapshot
                snapshot, delivery = aligned_snapshot(getter, frame)
                state_received_wall = time.monotonic_ns() if perception or metric_camera else 0
                record['snapshot_delivery'] = delivery
                state=snapshot.find(actor.id)
                require(state is not None or i==0,'missing actor state after first physics tick')
                record['vehicle_state']=dict(frame=snapshot.frame,timestamp=snapshot.timestamp.elapsed_seconds,
                    source_identity='CARLA.ActorSnapshot',valid=state is not None)
                if state is not None:
                    transform=state.get_transform();velocity=state.get_velocity()
                    record['vehicle_state'].update(
                        position_ue_m=[transform.location.x,transform.location.y,transform.location.z],
                        rotation_ue_deg=[transform.rotation.roll,transform.rotation.pitch,transform.rotation.yaw],
                        velocity_ue_m_s=[velocity.x,velocity.y,velocity.z])
                if capture and a.live_view:
                    speed = math.sqrt(sum(v*v for v in record['vehicle_state'].get('velocity_ue_m_s', [0,0,0]))) * 3.6
                    capture.show_live(end, speed)
                require(snapshot.timestamp.elapsed_seconds == end, 'snapshot source timestamp')
                require(ph['generation'] == binding['physics']['generation'] and ph['nodrive'], 'generation')
                require(ph['vehicle_substeps_low'] == ph['vehicle_substeps_high'] == 320, 'profile')
                wheels = ph['wheels']
                require(len(wheels) == 4, 'wheel count')
                for j,w in enumerate(wheels):
                    require(w['index'] == j and w['bone'] == binding['physics']['wheels'][j]['bone'] and
                            w['solver_omega_source'] == SOURCE and math.isfinite(w['solver_omega_rad_s']), 'solver source')
                omega = [w['solver_omega_rad_s'] for w in wheels]
                ns = math.floor(end*1e9+.5)
                history[ns] = (omega[2]+omega[3])/2
                transition=None
                if a.supervised_recovery:
                    controls=[]
                    if i==1500:controls=['FORCE_INPUT 0']
                    if i==1700:controls=['FORCE_INPUT 1']
                    if i==2500:
                        require(previous_barrier_ns is not None, 'missing recovery barrier')
                        transition=previous_barrier_ns;controls=['REINIT 43'];application=43
                    record['control_input']=controls
                    for control in controls:process.stdin.write(control+'\n')
                line = f'WHEEL 1 {application} 7 {DOMAIN} {frame} {end:.17g} 0.01 {actor.id} {frame} {ns} ' + ' '.join(f'{v:.17g}' for v in omega)
                record['native_input'] = line
                if a.solver_work and receipt:
                    work = receipt['solver_work']
                    means = work['rear_mean_rad_s'] if a.compact_work else [(s['after_rad_s'][2]+s['after_rad_s'][3])/2 for s in work['steps']]
                    solver_dt=f32(f32(.01)*f32(1/320)) if a.compact_work or work['sleeping'] else work['steps'][0]['dt_s']
                    packet = (f"WORK {frame} {receipt['logical_begin_ns']} {ns} "
                              f"{solver_dt:.17g} "
                              f"{work['sleeping']} {len(means)} "+' '.join(f'{v:.17g}' for v in means))
                    if i==200 and a.fault=='work-missing': packet=packet.rsplit(' ',1)[0]
                    record['work_input']=packet
                    process.stdin.write(packet+'\n')
                    if i==200 and a.fault=='work-duplicate': process.stdin.write(packet+'\n')
                record['wall_native_begin_ns']=time.monotonic_ns()
                if loc_sensors:
                    sample = loc_sensors.observe(frame, end, omega)
                    if localization['mode'] != 'sensors':
                        omit = a.localization_fault if 720 <= i < 770 else None
                        record['localization_omission'] = omit
                        process.stdin.write(native_input(sample, application, DOMAIN, omit=omit)+'\n')
                if route and not localization:
                    require(state is not None,'route requires original ActorSnapshot')
                    pose=pose_from_snapshot(state.get_transform(),route,carla)
                    pose.update(actor=actor.id,epoch=42,frame=frame,source_ns=ns)
                    record['route_pose']=dict(pose)
                    sent_source=ns-10000000 if i==200 and a.fault=='pose-stale' else ns
                    pose_line=f"POSE {actor.id} 42 {frame} {sent_source} {pose['x_m']:.17g} {pose['y_m']:.17g} {pose['yaw_rad']:.17g}"
                    record['pose_input']=pose_line
                    process.stdin.write(pose_line+'\n')
                if metric_camera:
                    metric_input = metric_camera.observe(snapshot, state_received_wall)
                    if metric_input:
                        omission = metric_camera.classical.get('dropout_ticks') if a.classical else None
                        if omission and omission[0] <= i < omission[1]:
                            record['metric_pair_omitted'] = True
                        else:
                            process.stdin.write(metric_input)
                if perception:
                    if state is not None:
                        camera = perception.observe(snapshot, state_received_wall, state)
                        if camera is not None:
                            record['camera_input'] = camera
                            process.stdin.write(camera['native_input']+'\n')
                if report.get('execution_profile') in M14_PROFILES:
                    record['wall_control_begin_ns'] = time.monotonic_ns()
                process.stdin.write(line+'\n');process.stdin.flush()
                readable = bool(select.select([process.stdout],[],[],10)[0])
                if protection_dir and not readable:
                    control_lost_ns = time.monotonic_ns()
                    process.stdin.close()
                require(readable, 'native reply timeout')
                reply_line = process.stdout.readline()
                if 'wall_control_begin_ns' in record:
                    record['wall_control_end_ns'] = time.monotonic_ns()
                if protection_dir and not reply_line:
                    control_lost_ns = time.monotonic_ns()
                require(bool(reply_line), 'native barrier connection closed before proof')
                native = json.loads(reply_line)
                if protection_dir and native.get('next_frame') is None:
                    control_lost_ns = time.monotonic_ns()
                record['native'] = native
                if collector and 'diagnostics' in native:
                    for event in native['diagnostics']['events']:
                        collector.stdin.write(event+'\n');collector.stdin.flush()
                        require(bool(select.select([collector.stdout],[],[],10)[0]),'bounded diagnostic commit receipt')
                        diagnostic_count+=1
                        require(collector.stdout.readline().strip()==str(diagnostic_count),'original event durable commit')
                    record['diagnostic_committed']=diagnostic_count
                record['wall_native_end_ns']=time.monotonic_ns()
                if i==200 and a.fault in ('work-missing','work-duplicate','pose-stale'):
                    require(native['status']=='FAIL' and native['next_frame'] is None,'native input fail closed')
                    stopped_frame=frame
                    report['fault_observed']='native input rejected before further model jobs/tick'
                    break
                require(native['status'] == 'WHEEL_SHADOW_BARRIER' and native['admission']['ok'], 'native admission')
                require(native['now_ns'] == ns and native['next_frame'] == frame+1 and native['service_mask'] == 255, 'barrier identity')
                previous_barrier_ns = native['now_ns']
                if a.solver_work and receipt:
                    settlement=native['settlement']
                    require(native['energy_basis']=='OBSERVED_SOLVER_WORK_SINGLE_EV' and native['carla_work_valid'] and
                            settlement['frame']==frame and settlement['end_ns']==ns and
                            math.isclose(settlement['total_mechanical_j'],sum(work_sum),rel_tol=1e-12,abs_tol=1e-12),'single EV complete-frame work settlement')
                    if not (i==200 and a.fault=='ev-ack-missing'):
                        ack=dict(ticket=receipt['ticket'],frame=str(frame),end_ns=str(ns),basis=native['energy_basis'],
                                 total_mechanical_j=settlement['total_mechanical_j'],balance_j=settlement['balance_j'])
                        if i==200 and a.fault=='ev-ack-energy': ack['total_mechanical_j']+=1
                        accepted=rpc('settle_work',record=False,**ack)
                        record['settlement_ack']=accepted
                        if accepted['ok']: settlements+=1
                        if i==200 and a.fault=='ev-ack-duplicate':
                            require(accepted['ok'],'first ack');accepted=rpc('settle_work',record=False,**ack)
                            record['duplicate_settlement_ack']=accepted
                        if i==200 and a.fault in ('ev-ack-duplicate','ev-ack-energy'):
                            require(not accepted['ok'] and accepted['latched'] and accepted['reason']=='ev_settlement_rejected','settlement rejection')
                            stopped_frame=frame;report['fault_observed']=accepted['reason'];break
                        require(accepted['ok'] and not accepted['awaiting_ev_settlement'],'settlement ack')
                    if transition is not None:
                        changed=rpc('reinitialize',application=str(application),barrier_ns=str(transition))
                        record['reinitialization']=changed
                        require(changed['ok'] and changed['application']==str(application),'server explicit higher application')
                        binding['application']=str(application)
                    if i==a.ticks:
                        record['terminal_settlement']=True
                        report['final_settlement']=settlement
                        break
                for field in ('sensor_wheel','returned_wheel'):
                    value = native[field]
                    if value is None:
                        require(not native['armed_fixture'], 'missing armed wheel')
                    else:
                        require(value['source_ns'] in history and abs(value['rad_s']-history[value['source_ns']]) <= (0 if field=='sensor_wheel' else .005+1e-12), 'native source/value provenance')
                if capture and capture.snapshot()['errors']:
                    require(a.fault=='rgb-drop' and capture.snapshot()['dropped'], 'unexpected camera delivery gap')
                    stopped_frame=frame
                    report['fault_observed']='RGB missing frame; no reuse or timestamp rewrite; next tick blocked'
                    break
                if i==199 and a.fault=='client-loss':
                    require(native['admission']['normal'] and settlements==count==199,
                            'client loss requires a settled normal barrier')
                    record['client_loss']=dict(exit_code=73,native_pid=process.pid,
                        synchronous_mode=world.get_settings().synchronous_mode,
                        no_stage_pending=True,no_cleanup=True)
                    record['wall_end_ns']=time.monotonic_ns()
                    raw.write(json.dumps(record,separators=(',',':'))+'\n');raw.flush()
                    report.update(status='CLIENT_LOSS_INJECTED_NOT_CLEANUP',receipts=count,
                        settlements=settlements,client_loss=record['client_loss'],frame=frame)
                    (a.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
                    # Deliberate process loss: no finally, pause/reset/close,
                    # apply_settings, sensor cleanup, or extra tick.
                    os._exit(73)
                if i==199 and a.fault=='wall-gap':
                    # Completed receipt+EV settlement; no new stage/advance is
                    # outstanding. The test withholds the next native input.
                    # Independent C++ monitor detects real missing owner slots;
                    # Python never sends PROTECT or a synthetic brake value.
                    require(native['admission']['normal'] and settlements==count, 'wall diagnostic established barrier')
                    process.stdin.write('WALL_ARM\n');process.stdin.flush()
                    require(bool(select.select([process.stdout],[],[],2)[0]), 'wall arm response')
                    arm=json.loads(process.stdout.readline());record['wall_guard_arm']=arm
                    require(arm['status']=='WALL_GUARD_ARMED', 'wall guard window')
                    require(bool(select.select([process.stdout],[],[],2)[0]), 'independent wall fault response')
                    stop=json.loads(process.stdout.readline());record['wall_guard_stop']=stop
                    require(stop['status']=='WALL_GUARD_STOP' and stop['next_frame'] is None and
                            not stop['normal'] and stop['credit_mask']==0 and stop['selected_mask']==255 and
                            stop['logical_barrier_ns']==ns and not stop['actual_exported'], 'terminal native selection without replay')
                    record['wall_stop_received_ns']=time.monotonic_ns()
                    before=rpc('describe');paused=rpc('pause');after=rpc('describe')
                    require(before['frame']==after['frame']==str(frame) and paused['latched'] and
                            after['physics']['inputs_zero'], 'wall containment without another tick')
                    record['wall_containment_ns']=time.monotonic_ns()
                    stopped_frame=frame
                    report['fault_observed']='independent native owner deadline miss; local protection selected; next tick blocked'
                    report['wall_runtime_accepted']=False
                    report['physical_protection_braking_accepted']=False
                    break
                if metric_camera and metric_camera.shadow_camera and native['admission']['normal']:
                    report['shadow_normal_authority_refused_at_frame'] = frame
                    raise RuntimeError('shadow camera cannot authorize a normal CARLA interval')
                proof = copy.deepcopy(native['native_export'])
                for k in ('service_mask','credit_mask','release_mask'):
                    proof[k] = str(native[k])
                if i == 200 and a.fault in ('credit','command'):
                    if a.fault == 'credit': proof['credit'][3] = None
                    else: proof['commands'][0] = None
                    record['fault'] = 'withheld original '+a.fault+' packet; no substitute'
                load=dict(diagnostic_load=bool(native['speed_terminal']['trigger_ns'])) if a.diagnostic_fault=='braking-timeout' else {}
                if streamed_plant:
                    prepare_ns = time.monotonic_ns()
                    receipt_ledger.wait_boundary(recovery_dir, frame + 1, ns)
                    record['host_actuation_ready_ns'] = time.monotonic_ns() - prepare_ns
                staged = rpc('stage_native', record=False, frame=str(frame+1), native=proof, **load)
                record['staged'] = staged
                if not staged['ok']:
                    record['rejection'] = staged['reason']
                    require(i == 200 and a.fault in ('credit','command','ev-ack-missing') and staged['latched'], 'unexpected server rejection')
                    if a.fault=='ev-ack-missing': require(staged['reason']=='ev_settlement_required','missing settlement gate')
                    # Query, don't retry stage/advance after rejection.
                    report['fault_observed'] = staged['reason']
                    stopped_frame = frame
                    break
                require(int(staged['frame']) == frame, 'stage frame')
                if i == 150:
                    # A second unprivileged client tries both writer and tick paths
                    # while a real native Actual is staged but not applied.
                    foreign = carla.Client('127.0.0.1', a.rpc_port)
                    foreign.set_timeout(10)
                    blocked = foreign.apply_batch_sync([carla.command.ApplyVehicleControl(actor.id, carla.VehicleControl(throttle=1))], False)
                    case('foreign_batch_writer_denied', len(blocked)==1 and blocked[0].has_error() and
                         'M7 exclusive zero-probe owner' in blocked[0].error)
                    caught = None
                    try:
                        foreign.get_world().tick()
                    except RuntimeError as exc:
                        caught = str(exc)
                    case('foreign_tick_denied', caught is not None and 'M7 exclusive zero-probe owner' in caught and
                         rpc('describe')['frame']==str(frame), error=caught)
                if i in (198,199) and a.fault=='perception-disconnect':
                    if i==199:
                        closed=time.monotonic_ns()
                        link_sender.close()
                    process.stdin.write('PERCEPTION_LINK_STATUS\n');process.stdin.flush()
                    require(select.select([process.stdout],[],[],2)[0], 'native transport observation timeout')
                    observed=json.loads(process.stdout.readline())
                    require(observed['disconnected']==(i==199), 'native IPC loss readback')
                    record['perception_link']=observed
                    if i==199:
                        require(closed<=observed['detected_wall_ns']<=time.monotonic_ns(), 'original disconnect ordering')
                        report['perception_link_loss']=dict(frame=frame,source_ns=ns,closed_wall_ns=closed,**observed)
                if i==199 and a.fault=='protection':
                    # Submit while native and CARLA still share this frame,
                    # BEFORE physics advances. The next native subjob can then
                    # select protection causally within the following interval.
                    # Sending at i=200 would retroactively affect replayed jobs.
                    process.stdin.write('PROTECT\n');process.stdin.flush()
                    record['protection_request']=dict(kind='trusted local safety selection; no brake value',
                        source_ns=ns,frame=frame,wall_sent_ns=time.monotonic_ns())
                if recovery_dir:
                    timing = receipt_ledger.intent(recovery_dir, frame + 1, staged['ticket'], ns, measure=measure_ledger)
                    if timing is not None:
                        record['intent_io'] = timing
                if sim_step_wall_ms:
                    remaining=next_advance_ns-time.monotonic_ns()
                    if remaining>0:
                        time.sleep(remaining/1e9)
                    next_advance_ns=time.monotonic_ns()+sim_step_wall_ms*1_000_000
                record['wall_advance_begin_ns']=time.monotonic_ns()
                queued = rpc('advance', record=False, ticket=staged['ticket'])
                require(queued['ok'], 'advance not accepted; never retry')
                deadline = time.monotonic()+10
                receipt = None
                while time.monotonic() < deadline:
                    reply = rpc('receipt', record=False)
                    require(not reply['latched'], 'postphysics latch')
                    if reply.get('receipt',{}).get('ticket') == staged['ticket']:
                        receipt = reply['receipt'];break
                    time.sleep(.001)
                require(receipt is not None, 'ambiguous advance; no retry')
                record['receipt'] = receipt
                record['wall_receipt_ns']=time.monotonic_ns()
                if visual: visual.inspect(i,rpc,receipt)
                require(all(receipt[k] == binding[k] for k in ('run','session','actor','application','model_id','model_sha256','effort_profile')), 'receipt scope')
                require(receipt['clock_domain'] == 'm7-native-simulation-elapsed' and
                        receipt['source_identity'] == 'native-eight-role-CAN-P05-Actual; authenticated-local-owner', 'source identity')
                require(int(receipt['frame']) == frame+1 and receipt['simulation_begin_seconds'] == end and
                        abs(receipt['simulation_end_seconds']-end-.01)<1e-6, 'receipt interval')
                require(int(receipt['logical_begin_ns']) == ns and int(receipt['logical_end_ns']) == ns+10000000, 'whole interval')
                require(receipt['original_actual']['native'] == proof and receipt['inputs_cleared_after_physics'] and
                        receipt['interval_work_valid'] == a.solver_work and receipt['solver_substep_work_observed'] == a.solver_work, 'original actual/completion/work')
                if a.solver_work:
                    work = receipt['solver_work']
                    if a.compact_work:
                        require(work['valid'] and work['abi']==2 and work['count']==len(work['rear_mean_rad_s']) and
                                work['count']==(0 if work['sleeping'] else 320) and
                                all(math.isfinite(v) for v in work['rear_mean_rad_s']), 'compact complete work header')
                    else:validate_work(record, previous_work_record)
                    previous_work_record = record
                    for j in range(4): work_sum[j] += work['motor_work_j'][j]
                    if not work['forward_energy_eligible']: ineligible.append(i)
                applied = receipt['original_actual']['admitted_actual']
                if a.sampled_actual:
                    require(receipt['admission_profile']==native['admission']['admission_profile']==report['admission_profile'], 'sampled profile agreement')
                    require(int(applied['command_checked_through_ns'])==int(native['admission']['command_checked_through_ns'])==native['now_ns'], 'current command authority barrier')
                for k in ('angle_rad','torque_nm','pressure_pa','oldest_actuator_ns','oldest_dependency_ns','exclusive_expiry_ns','normal','protection','normal_stop'):
                    require(applied.get(k,False) == native['admission'].get(k,False), 'server/native admission disagreement '+k)
                require(applied['empty_init'] == native['admission']['empty'], 'INIT admission')
                for j,w in enumerate(receipt['physics']['wheels']):
                    require(abs(w['set_drive_nm']-(applied['torque_nm']/2 if j>=2 else 0)) <= 1e-5, 'Actual drive mapping')
                    require(abs(w['set_friction_nm']-applied['pressure_pa']*.001/4) <= 1e-5, 'Actual brake mapping')
                if recovery_dir:
                    timing = receipt_ledger.record(recovery_dir, receipt, ns, history[ns],
                                                   native['admission'], a.compact_work, f32, measure=measure_ledger)
                    if timing is not None:
                        record['receipt_io'] = timing
                    recovery_receipt = receipt
                count += 1;normal += applied['normal'];empty += applied['empty_init']
                if perception or a.classical: stopped += applied.get('normal_stop', False)
                previous_snapshot = snapshot
                frame, end, ph = int(receipt['frame']), receipt['simulation_end_seconds'], receipt['physics']
                if i == 150:
                    replay = rpc('advance', ticket=staged['ticket'])
                    case('ticket_single_use', not replay['ok'] and int(replay['frame'])==frame)
                    before = rpc('describe')['frame'];time.sleep(.25)
                    case('wall_pause_no_tick_or_restamp', rpc('describe')['frame'] == before)
            except Exception:
                record['error'] = traceback.format_exc()
                raise
            finally:
                record['wall_end_ns']=time.monotonic_ns()
                if a.compact_work:deferred_records.append(record)
                else:raw.write(json.dumps(record,separators=(',',':'))+'\n');raw.flush()
        if a.localization_fault:
            case('localization_fault_protected', count==a.ticks and settlements==count and
                 native['admission']['protection'] and native['localization_protection_ns']>0)
            case('localization_fault_stopped', abs(ph['body_forward_velocity_m_s'])<=.05)
            report['status']='PASS_LOCALIZATION_PROTECTION'
        elif a.fault == 'none':
            # Legacy driving scenarios have at least 300 normal intervals.
            # This fixture may complete early and then exclusively hold stop.
            nominal_coverage = normal > 0 if a.classical else normal > 0 and stopped > 0 if perception else normal > 300
            case('native_closed_loop_complete', count == a.ticks and nominal_coverage and
                 empty==(7 if a.supervised_recovery else 4))
            if perception or a.classical: report['normal_hold_intervals'] = stopped
            if a.solver_work: case('all_receipts_settled_once',settlements==count)
            if not a.simulation_continuous:
                case('forward_motion_observed', ph['body_forward_velocity_m_s']>0, final_m_s=ph['body_forward_velocity_m_s'])
            elif a.diagnostic_fault!='braking-timeout' and not localization:
                case('continuous_final_wheel_stop',all(w['solver_omega_rad_s']==0 for w in ph['wheels']))
            rejected = rpc('stage', frame=str(frame+1))
            case('native_profile_rejects_synthetic_stage', not rejected['ok'] and rejected['latched'] and
                 rejected['reason']=='native_actual_only' and rejected['frame']==str(frame))
            m14 = report['execution_profile'] in M14_PROFILES
            if a.speed_terminal!='none' or m14:
                terminal=native['speed_terminal']
                if a.diagnostic_fault not in (None,'none'):
                    case('diagnostic_protection_selected',terminal['detection_ns']>=terminal['trigger_ns']>0 and native['admission']['protection'])
                    report['diagnostic_fault']=a.diagnostic_fault
                    report['physical_stopped_at_end']=all(w['solver_omega_rad_s']==0 for w in ph['wheels']) and abs(ph['body_forward_velocity_m_s'])<=.001
                elif m14 and report['classical_case'] in ('flat-60-car', 'flat-60-braking'):
                    case('depth_veto_protection', bool(native.get('depth_veto')) and terminal['detection_ns'] > 0
                         and not terminal['trigger_ns'] and native['admission']['protection']
                         and abs(ph['body_forward_velocity_m_s']) <= .001
                         and all(w['solver_omega_rad_s'] == 0 for w in ph['wheels']))
                elif m14 and report['classical_case'] in ('s01-20-dropout', 's01-20-command-loss', 's01-40-dropout',
                       's01-40-command-loss', 'flat-60-dropout', 'flat-60-command-loss'):
                    case('input_loss_protection', terminal['detection_ns'] > 0 and not terminal['trigger_ns']
                         and native['admission']['protection'] and abs(ph['body_forward_velocity_m_s']) <= .001
                         and all(w['solver_omega_rad_s'] == 0 for w in ph['wheels']))
                elif m14 or a.speed_terminal in ('normal-stop','normal-stop30','pedestrian-simulation'):
                    case('normal_stop_complete_hv_off',terminal['stop_state']==5 and terminal['stop_fault']==0 and terminal['power_off'] and native['admission']['normal_stop'])
                elif a.speed_terminal=='stop-protection':
                    case('stop_hold_protection',native['stop_handoff_ns']>terminal['trigger_ns']>0 and terminal['detection_ns']==native['stop_handoff_ns']+100000000 and native['admission']['protection'] and not terminal['power_off'])
                else:
                    case('speed_input_loss_protection',terminal['detection_ns']==terminal['trigger_ns']>0 and native['admission']['protection'] and (native['supervised_speed']['reason']==8 if a.supervised_speed else terminal['speed_fault']==3))
                report['terminal_response']=terminal
            report['status'] = 'PASS_FUNCTIONAL_NATIVE_SOLVER_WORK' if a.solver_work else 'PASS_FUNCTIONAL_NATIVE_ACTUAL'
        elif a.fault in ('protection','perception-disconnect'):
            case('protection_continues_physics',count==a.ticks and normal>100 and normal<200 and empty==4)
            case('protection_actual_at_end',native['admission']['protection'] and not native['admission']['normal'] and
                 native['admission']['torque_nm']==0 and native['admission']['pressure_pa']>=1000000)
            case('all_protection_receipts_settled',settlements==count)
            report['final_body_forward_m_s']=ph['body_forward_velocity_m_s']
            report['final_signed_solver_wheels_rad_s']=[w['solver_omega_rad_s'] for w in ph['wheels']]
            report['status']='PASS_FUNCTIONAL_PROTECTION_ACTUAL'
        elif a.fault=='wall-gap':
            case('wall_fault_no_next_tick',stopped_frame is not None and rpc('describe')['frame']==str(stopped_frame))
            case('wall_stop_no_outstanding_work',count==settlements==199)
            report['status']='PASS_EXPECTED_WALL_CONTAINMENT'
        elif a.fault=='rgb-drop':
            case('rgb_drop_before_next_tick',stopped_frame is not None and rpc('describe')['frame']==str(stopped_frame))
            report['status']='PASS_EXPECTED_SENSOR_STOP'
        elif a.fault=='native-stall':
            case('host_stall_before_next_tick',count==200 and stopped_frame is not None and rpc('describe')['frame']==str(stopped_frame))
            report['status']='PASS_EXPECTED_HOST_LIVENESS_STOP'
        elif a.fault in ('credit','command','work-missing','work-duplicate','ev-ack-missing','ev-ack-duplicate','ev-ack-energy','pose-stale'):
            case('server_rejection_before_next_tick', stopped_frame is not None and rpc('describe')['frame']==str(stopped_frame))
            report['status'] = 'PASS_EXPECTED_SERVER_REJECTION'
        else:
            raise AssertionError('snapshot fault was not observed')
    except Exception:
        report['error'] = traceback.format_exc()
        if a.fault == 'snapshot' and count==200 and 'snapshot missing/skipped' in report['error']:
            report['status'] = 'PASS_EXPECTED_SNAPSHOT_STOP'
    finally:
        if recovery_dir and recovery_receipt and settlements < count:
            try:
                # End the failed owner's input before waiting for the Host Plant
                # to finish the last observed work and release its ledger lock.
                if process and process.poll() is None:
                    process.stdin.close()
                    try:
                        process.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=3)
                try:
                    ack = receipt_ledger.wait_ack(recovery_dir, recovery_receipt)
                except TimeoutError:
                    ack = receipt_ledger.recover_ack(
                        recovery_dir, os.environ['STRATADRIVE_M12_HOST_PLANT_BINARY'], recovery_receipt)
                    report['host_terminal_settlement_reopened_ledger'] = True
                receipt_ledger.acknowledge_carla(rpc, recovery_receipt, ack)
                settlements += 1
                report['host_terminal_settlement'] = ack
            except Exception:
                report['host_terminal_settlement_error'] = traceback.format_exc()
        if protection_dir and control_lost_ns and recovery_receipt and count==settlements:
            try:
                from host_protection import run as local_protection
                report['host_local_protection'] = local_protection(
                    Path(protection_dir), recovery_dir, recovery_receipt, rpc, a.output, control_lost_ns)
                report['status'] = 'PASS_HOST_LOCAL_PROTECTION'
            except Exception:
                report['host_local_protection_error'] = traceback.format_exc()
        for ep in (link_sender,link_receiver):
            if ep is not None: ep.close()
        if a.compact_work:
            try:
                previous=None;drained=0
                for record in deferred_records:
                    if 'receipt' not in record:continue
                    r=record['receipt'];reply=rpc('solver_trace',record=False,ticket=r['ticket'])
                    require(reply['ok'] and reply['ticket']==r['ticket'] and reply['trace_frame']==r['frame'] and
                            all(reply[k]==r[k] for k in ('actor','session','run','physics_generation')), 'journal scope binding')
                    steps=reply['trace']['steps'];work=r['solver_work']
                    require(work['rear_mean_rad_s']==[(q['after_rad_s'][2]+q['after_rad_s'][3])/2 for q in steps], 'compact means equal raw solver')
                    work['steps']=steps
                    record['solver_trace_binding']={k:v for k,v in reply.items() if k!='trace'}
                    validate_work(record,previous);previous=record;drained+=1
                case('complete_raw_journal_drain',drained==count)
                report['journal_drained']=drained
            except Exception:
                report['journal_error']=traceback.format_exc();report['status']='FAIL'
            finally:
                for record in deferred_records:raw.write(json.dumps(record,separators=(',',':'))+'\n')
        raw.close()
        if capture:
            try:
                time.sleep(.5)  # bounded drain, no tick and no restamping
                capture.stop()
                if capture.viewer is not None:
                    report['live_view_frames_shown'] = capture.viewer.frames_shown
            except Exception:
                report['sensor_cleanup_error']=traceback.format_exc();report['status']='FAIL'
            finally:
                (a.output/'sensors.json').write_text(json.dumps(capture.snapshot(),indent=2)+'\n')
        report.update(receipts=count, normal_intervals=normal, empty_init_intervals=empty)
        if a.solver_work:
            report.update(solver_work_observed_intervals=count, motor_work_j=work_sum,
                          forward_energy_ineligible_intervals=ineligible, ev_settlement_connected=True,settlements=settlements,
                          interval_work_valid=count>0)
        try:
            if bound:
                before = rpc('describe')['frame']
                paused = rpc('pause')
                time.sleep(.25)
                after = rpc('describe')
                case('containment_pause_clear_no_tick', paused['latched'] and after['frame']==before and after['physics']['inputs_zero'])
                retry = rpc('advance', ticket='0')
                case('latched_no_resume', not retry['ok'] and retry['frame']==before)
                reset = rpc('reset')
                case('reset_requires_new_init', reset['ok'] and reset['latched'] and reset['physics']['inputs_zero'])
                closed = rpc('close')
                case('ego_destroyed', closed['ok'] and not closed['locked'] and not closed['registry_actor_present'])
                bound, actor = False, None
                if a.fault in ('protection','perception-disconnect') and report['status'].startswith('PASS'):
                    actor=world.spawn_actor(blueprint,spawn)
                    rebound=rpc('bind',actor=str(actor.id),application='42',model_sha256=model_hash)
                    old_session=session
                    bound,session,run=rebound['locked'],rebound['session'],rebound['run']
                    case('protection_history_cleared_on_new_init',rebound['ok'] and bound and
                         int(session)>int(old_session) and not rebound['protected_hold_history_valid'] and
                         rebound['physics']['inputs_zero'])
                    rejected=rpc('advance',ticket='0')
                    case('new_init_requires_new_stage',not rejected['ok'] and rejected['frame']==rebound['frame'])
                    closed=rpc('close')
                    case('rebound_ego_destroyed',closed['ok'] and not closed['registry_actor_present'])
                    bound,actor=False,None
            if loc_sensors: loc_sensors.close()
            if capture: capture.destroy()
            if perception: perception.close()
            if metric_camera: metric_camera.close()
            if process:
                if native_stopped:process.send_signal(signal.SIGCONT)
                process.stdin.close()
                report['native_exit'] = process.wait(timeout=10)
                process.stdout.close()
                if report['status'].startswith('PASS') and not report.get('host_local_protection'):
                    case('native_expected_exit', report['native_exit']==(2 if a.fault=='wall-gap' else 1 if a.fault in ('work-missing','work-duplicate','pose-stale') else 0))
            if collector:
                collector.stdin.close();report['diagnostic_collector_exit']=collector.wait(timeout=10);collector.stdout.close()
                report['diagnostic_events_committed']=diagnostic_count
                case('diagnostic_durable_recording',report['diagnostic_collector_exit']==0)
            if world and original and not bound:
                if visual: visual.close()
                if actor: actor.destroy()
                world.apply_settings(original)
                report['restored_settings'] = {k:getattr(world.get_settings(),k) for k in FIELDS}
                case('restored_settings_actors', report['original_settings']==report['restored_settings'] and not list(world.get_actors().filter('vehicle.*')))
                if perception: case('camera_and_walker_destroyed', not list(world.get_actors().filter('sensor.camera.*')) and not list(world.get_actors().filter('walker.*')))
        except Exception:
            report['cleanup_error'] = traceback.format_exc();report['status']='FAIL'
            if process and process.poll() is None:
                process.kill();process.wait(timeout=5);report['forced_native_stop']=True
            if collector and collector.poll() is None:
                collector.kill();collector.wait(timeout=5);report['forced_diagnostic_stop']=True
        if stderr: stderr.close()
        if collector_stderr:collector_stderr.close()
        if event_stream:
            event_stream.close()
        else:
            (a.output/'events.json').write_text(json.dumps(events,indent=2)+'\n')
        (a.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report))
    return 0 if report['status'].startswith('PASS') else 1


if __name__ == '__main__':
    raise SystemExit(main())
