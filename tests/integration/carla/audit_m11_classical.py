#!/usr/bin/env python3
"""Independent CARLA evaluation and causal M11-3 teacher export."""
import argparse
from bisect import bisect_left
from collections import Counter, deque
import json
import math
from pathlib import Path
from statistics import mean, median
import subprocess

from audit_m10_simulation_stop import normal_response
from audit_m11_localization import p95, world_xy, wrap
from audit_m11_metric_world import pair_audit
from audit_m7_1q_native import frame as can_frame, wire
from audit_m8_stop import power_status
from evidence_io import json_rows, read_json
from m11_supervisor_evidence import SupervisionEvidence


OFFSETS = (.5, 1, 2, 3, 4, 6, 8, 12)
CLASSES = (0, 1, 2, 3, 5, 7)


class Route:
    def __init__(self, path):
        self.points = [tuple(map(float, line.split())) for line in path.read_text().splitlines()[1:]]
        self.segments = []
        self.arc = [0.]
        for a, b in zip(self.points, self.points[1:]):
            dx, dy = b[0]-a[0], b[1]-a[1]
            length = math.hypot(dx, dy)
            self.segments.append((a, length, dx/length, dy/length))
            self.arc.append(self.arc[-1]+length)

    def project(self, x, y, yaw):
        best = (math.inf, 0, 0, 0)
        for i, ((rx, ry), length, c, s) in enumerate(self.segments):
            dx, dy = x-rx, y-ry
            along = max(0, min(length, c*dx+s*dy))
            cross = c*dy-s*dx
            distance = math.hypot(dx-c*along, dy-s*along)
            if distance < best[0]:
                best = distance, self.arc[i]+along, cross, wrap(yaw-math.atan2(s, c))
        return best[1:]

    def lookahead(self, s, pose, cap):
        x, y, yaw = pose[:3]
        c, sn = math.cos(yaw), math.sin(yaw)
        rows, mask = [], []
        for offset in OFFSETS:
            distance = s+offset
            if distance > self.arc[-1]:
                rows.append([0]*4)
                mask.append(0)
                continue
            i = max(0, bisect_left(self.arc, distance)-1)
            (rx, ry), _, cx, sy = self.segments[i]
            dx, dy = rx+cx*(distance-self.arc[i])-x, ry+sy*(distance-self.arc[i])-y
            rows.append([c*dx+sn*dy, -sn*dx+c*dy, wrap(math.atan2(sy, cx)-yaw), cap])
            mask.append(1)
        return rows, mask


def replay_input(row):
    flags = 0
    values = []
    for bit, key in ((1,'pose'), (2,'capture_pose')):
        pose = row[key]
        if pose:
            flags |= bit
            values.extend([*pose['stamp'], pose['status'], pose['reason'], *pose['sources'],
                           *pose['state'], pose['yaw_rate'], *(v for r in pose['covariance'] for v in r)])
    if row['force']:
        flags |= 4
        values.extend(row['force'])
    if s := row['scene']:
        flags |= 8
        values.extend([*s['stamp'], *s['pair'], *s['times'], s['revision'], s['status'], s['reason'],
                       *[v if v is not None else -1 for v in s['corridor']], len(s['tracks'])])
        for t in s['tracks']:
            values.extend([*t['identity'], t['status'], t['reason'], t['class'], t['counts'], t['confidence'],
                           *t['box'], *t['geometry']])
    return ' '.join(map(str, [row['release_ns'], flags, *values]))


# Independent of the producer's fixture selection.
M14_CASES = {
    's01-40-braking': ('m14-braking40-v1', 'PROFILE M14-2-S01-BRAKING'),
    's01-40-car': ('m14-stopped-car40-v1', 'PROFILE M14-2-S01-CAR'),
    's01-40-dropout': ('m14-dropout40-v1', 'PROFILE M14-2-S01'),
    's01-40-command-loss': ('m14-command-loss40-v1', 'PROFILE M14-2-S01'),
    's01-40-bend': ('m14-bend40-v1', 'PROFILE M14-2-S01-BEND'),
    'flat-60-dropout': ('m14-dropout60-v1', 'PROFILE M14-3-FLAT'),
    'flat-60-command-loss': ('m14-command-loss60-v1', 'PROFILE M14-3-FLAT'),
    'flat-60-braking': ('m14-braking60-v1', 'PROFILE M14-3-FLAT'),
    'flat-60-car': ('m14-veto60-v1', 'PROFILE M14-3-FLAT'),
    'flat-60': ('m14-flat60-v1', 'PROFILE M14-3-FLAT'),
    's01-40': ('m14-straight40-v1', 'PROFILE M14-2-S01'),
    's02-curve': ('m14-curve-v1', 'PROFILE M14-1-S02'),
    's01-20-dropout': ('m14-dropout20-v1', 'PROFILE M14-1-S01'),
    's01-20-command-loss': ('m14-command-loss20-v1', 'PROFILE M14-1-S01'),
    's01-20': ('m14-straight20-v1', 'PROFILE M14-1-S01'),
    's01-20-car': ('m14-stopped-car20-v1', 'PROFILE M14-1-S01-CAR'),
    's01-20-braking': ('m14-braking20-v1', 'PROFILE M14-1-S01-BRAKING'),
    's01-20-follow': ('m14-follow20-v1', 'PROFILE M14-1-S01-FOLLOW'),
    's01-20-crossing': ('m14-crossing20-v1', 'PROFILE M14-1-S01-CROSSING'),
}


def replay(rows, executable, route, config, output):
    inputs = '\n'.join(replay_input(row) for row in rows)+'\n'
    args = [str(executable), str(route), str(config['speed_cap_mps'])]
    first = subprocess.run(args, input=inputs, capture_output=True, check=True, text=True).stdout
    second = subprocess.run(args, input=inputs, capture_output=True, check=True, text=True).stdout
    if first != second:
        raise ValueError('non-deterministic native replay')
    actual = [json.loads(line) for line in first.splitlines()]
    if actual != rows:
        mismatch = next((i for i, (a,b) in enumerate(zip(actual,rows)) if a!=b), 'count')
        raise ValueError(f'native replay differs from online at release {mismatch}')
    name = 'classical-replay-input.txt' if config.get('name') in M14_CASES else 'teacher-replay-input.txt'
    (output/name).write_text(inputs)
    return len(actual)


def feature_history(rows, route, sensors, episode, output):
    history = deque(maxlen=12)
    zero = dict(ego=[0]*10, route=[[0]*4]*8, objects=[[0]*18]*8,
                route_mask=[0]*8, object_mask=[0]*8, velocity_mask=[0]*8, history_mask=0)
    exports = valid = 0
    with (output/'teacher-features.jsonl').open('w') as file:
        for row in rows:
            now = row['release_ns']
            pose, scene, force, candidate = (row[k] for k in ('pose','scene','force','candidate'))
            entry = zero
            if row['reason']==0:
                assert scene['stamp'][3] <= scene['times'][0] <= now < scene['times'][1]
                assert pose['stamp'][3] <= now and force[2] <= now < force[3]
                assert 0 < candidate['expiry_ns']-now <= 80000000
                imu = sensors[pose['sources'][0]]['imu']
                state = pose['state']
                s, cross, heading = route.project(*state[:3])
                cap = row['limits'][1]
                route_rows, route_mask = route.lookahead(s,state,cap)
                objects, object_mask, velocity_mask = [], [], []
                tracks = sorted((t for t in scene['tracks'] if t['relative']),
                                key=lambda t:(math.hypot(*t['relative'][:2]),t['identity'][0]))
                for track in tracks[:8]:
                    x,y,sx,sy,_,vx,vy = track['relative']
                    source = track['identity'][2]
                    assert source <= scene['stamp'][3] and now < track['identity'][3]
                    velocity = int(vx is not None and vy is not None)
                    _,_,_,_,_,_,svx,svy,length,width,_ = track['geometry']
                    objects.append([x,y,vx if velocity else 0,vy if velocity else 0,sx,sy,
                                    svx if velocity else 0,svy if velocity else 0,track['confidence'],
                                    (now-source)*1e-9,width,length,*[int(track['class']==k) for k in CLASSES]])
                    object_mask.append(1)
                    velocity_mask.append(velocity)
                padding = 8-len(objects)
                entry = dict(ego=[state[3],imu['acceleration_ue_mps2'][0],pose['yaw_rate'],cross,heading,cap,*force[4:8]],
                             route=route_rows, objects=objects+[[0]*18]*padding, route_mask=route_mask,
                             object_mask=object_mask+[0]*padding, velocity_mask=velocity_mask+[0]*padding,
                             history_mask=1)
                valid += 1
            history.append(entry)
            window = [zero]*(12-len(history))+list(history)
            data = {key:[[item[key] for item in window]] for key in zero}
            teacher = None
            if row['reason']==0:
                teacher = {key:candidate[key] for key in ('trajectory','target_mps','risk','normal_stop')}
            data.update(episode=episode, release_ns=now, reason=row['reason'], teacher=teacher,
                        pose=pose['stamp'] if pose else None, scene=scene['stamp'] if scene else None,
                        original_scene_expiry_ns=scene['times'][1] if scene else None)
            file.write(json.dumps(data,allow_nan=False,separators=(',',':'))+'\n')
            exports += 1
    return dict(rows=exports, valid=valid, complete_histories=max(0,valid-11))


def obb(position,yaw,center,extent):
    c,s=math.cos(yaw),math.sin(yaw)
    x,y=position
    return [(x+c*(center[0]+dx)-s*(center[1]+dy),y+s*(center[0]+dx)+c*(center[1]+dy))
            for dx,dy in ((-extent[0],-extent[1]),(extent[0],-extent[1]),
                          (extent[0],extent[1]),(-extent[0],extent[1]))]


def box_distance(a,b):
    edges = lambda p: list(zip(p,p[1:]+p[:1]))
    separated = False
    for q,r in edges(a)+edges(b):
        nx,ny=q[1]-r[1],r[0]-q[0]
        aa,bb=([nx*x+ny*y for x,y in p] for p in (a,b))
        separated |= min(aa)>max(bb) or min(bb)>max(aa)
    if not separated:
        return 0.
    def point_distance(p,q,r):
        dx,dy=r[0]-q[0],r[1]-q[1]
        x,y=p[0]-q[0],p[1]-q[1]
        t=max(0,min(1,(x*dx+y*dy)/(dx*dx+dy*dy)))
        return math.hypot(x-t*dx,y-t*dy)
    return min(point_distance(p,q,r) for first,second in ((a,b),(b,a))
               for p in first for q,r in edges(second))


def evaluate(trial, output, executable):
    metadata = read_json(trial/'metric-config.json')
    config = metadata['classical']
    m14 = config['name'] in M14_CASES
    bend = config['name'] == 's01-40-bend'
    loss_time_ms = {'s01-20-command-loss': 24000, 's01-40-command-loss': 44000,
                    'flat-60-command-loss': 60000}.get(config['name'])
    depth_stop = config['name'] in ('flat-60-car', 'flat-60-braking')
    flat60 = depth_stop or config['name'] in ('flat-60', 'flat-60-dropout', 'flat-60-command-loss')
    extended = flat60 or bend or config['name'] in ('s01-40', 's01-40-dropout', 's01-40-command-loss', 's01-40-car', 's01-40-braking')
    curve = config['name'] == 's02-curve'
    rapid_stop = config['name'] == 's01-40-braking'
    braking_lead = config['name'] == 's01-20-braking'
    following = braking_lead or config['name'] == 's01-20-follow'
    obstacle = rapid_stop or braking_lead or config['name'] in ('s01-20-car', 's01-40-car', 's01-20-crossing')
    controls = []
    gnss_ages = []
    outliers = 0
    if m14:
        import m14_straight20 as s01
        from m8_route_contract import load_route
        frozen = load_route(trial/'frozen-route.json')
        profile, header = M14_CASES[config['name']]
        if curve:
            import hashlib
            if (hashlib.sha256((trial/'frozen-route.json').read_bytes()).hexdigest() !=
                    'd21f0bf96b7572373995e95bb8ad6bd2f2902c2d63a75ee6ce1a073f93e1ee1c' or
                    config['first'] != 160 or config['last'] != 720 or config['route'] != 'curve'):
                raise ValueError('S02 route identity')
        if (config['id'] != profile or config['speed_cap_mps'] != (60/3.6 if flat60 else 40/3.6 if extended else 3 if curve else 20/3.6) or
                config['plateau_s'] != ([55, 65] if flat60 else [38.34, 43.34] if bend else [38.34, 48.34] if extended else [12.2, 22.2] if curve else [18.34, 28.34]) or
                config['ticks'] != (8000 if extended else 6000 if following else 3500 if curve else 4500) or
                config['corridor_half_width_m'] != (1.65 if extended else 1.45) or not config['near_field'] or
                config.get('dropout_ticks') != ([6000, 6030] if config['name'] == 'flat-60-dropout' else
                                               [4400, 4430] if config['name'] == 's01-40-dropout' else
                                               [2400, 2430] if config['name'] == 's01-20-dropout' else None) or
                config.get('front_command_loss_ms') != loss_time_ms or
                (not curve and (frozen['scenario'] != ('Flat-60' if flat60 else 'S01-Bend' if bend else 'S01-40' if extended else 'S01') or
                                config['first'] != 0 or config['last'] != (2000 if flat60 else 910 if bend else 920 if extended else 720) or
                                config['route'] != 'straight')) or bool(metadata['targets']) != (obstacle or following or depth_stop)):
            raise ValueError('M14 fixture scope')
    server_receipt=trial.parent/'server-trial.json'
    learned=read_json(server_receipt).get('learned_manifest',{}) if server_receipt.exists() else {}
    route_path = trial/'route.txt'
    route = Route(route_path)
    definition = frozen if m14 else read_json(trial/'frozen-route.json')
    if m14 and (not route_path.read_text().startswith(header+'\n') or
            route.points != [(p['x'], -p['y']) for p in definition['points'][160 if curve else 0:]]):
        raise ValueError('M14 route transport')
    target_gt = {r['frame']:r['targets'] for r in json_rows(trial/'classical-target-gt.jsonl')}
    sensor_rows = {r['source_ns']:r for r in json_rows(trial/'localization-sensors.jsonl')}
    pairs = {r['frame']:r for r in json_rows(trial/'metric-pairs.jsonl')}
    camera = pair_audit(trial,list(pairs.values()),metadata)
    episode_origin = min(sensor_rows)
    bridge = trial.parent/'bridge.json'
    cruise = config['name'].startswith('endurance-') and bridge.is_file() and read_json(bridge).get('cruise_reference') is True
    supervisor = SupervisionEvidence(learned['fault'], episode_origin if cruise else None) if learned.get('control') else None
    history, series, plans = [], [], {}
    omitted, command_intervals = [], 0
    pair_ages, controller_ages, selected_plan_ages = [], [], []
    issued = set()
    clearance_at_spawn = None
    stop_confirmation_span = None
    raw_standing = []
    first_complete_ns = None
    first_causal_brake = None
    stop_actuals = {}
    confirmed_power_off = False
    stop_roots = {}
    corridor_widths = set()
    stop_intent_ns = terminal = None
    for row in json_rows(trial/'trace.jsonl'):
        native = row['native']
        now = native['now_ns']
        frame = row['frame']
        if m14:
            if (row['index'] != len(series) or not row['vehicle_state']['valid'] or
                    row['vehicle_state']['source_identity'] != 'CARLA.ActorSnapshot' or
                    row['vehicle_state']['frame'] != frame or row['vehicle_state']['timestamp'] != row['simulation_seconds'] or
                    abs(row['simulation_seconds'] * 1e9 - now) > 1):
                raise ValueError('M14 original physical state')
            loc = native['localization']
            if loc['status'] == 1:
                gnss_ages.append(now - loc['gnss_ns'])
            outliers += int(loc['reason'] == 6)
            if native.get('stop_configuration') != (s01.STOP_CONFIG_60 if flat60 else s01.STOP_CONFIG_40 if extended else s01.STOP_CONFIG):
                raise ValueError('M14 stop configuration')
            if control := native.get('speed_control'):
                if not controls or controls[-1]['sequence'] != control['sequence']:
                    controls.append(control)
                if control != controls[-1] or not control['release_ns'] <= now:
                    raise ValueError('M14 control lineage')
        if row.get('metric_pair_omitted'):
            omitted.append(frame)
        if 'pose_input' in row:
            raise ValueError("GT pose entered native controller")
        gt = row['vehicle_state']
        ego_xy = world_xy(gt,(0,0,0))
        rear = world_xy(gt,definition['rear_axle_actor_m'])
        yaw = -math.radians(gt['rotation_ue_deg'][2])
        progress,cross,heading = route.project(*rear,yaw)
        physical = row['physics']
        speed = physical['body_forward_velocity_m_s']
        call = row.get('receipt',{}).get('original_actual',{}).get('admitted_actual',{})
        plan_origin = native.get('classical_control',[0,0,0])
        selected=supervisor.observe(native,row.get('receipt',{})) if supervisor else None
        if selected and selected['stop'] and stop_intent_ns is None:
            stop_intent_ns=selected['release_ns']
        if sample := native.get('classical'):
            if history:
                assert sample['release_ns']-history[-1]['release_ns']==50_000_000
            history.append(sample)
            scene = sample['scene']
            if scene and scene['status'] != 2:
                raw = pairs[scene['stamp'][2]]
                assert raw['source_ns']==scene['stamp'][3]
                assert raw['barrier_source_ns']==scene['times'][0]
                assert scene['times'][1]-scene['stamp'][3]==200000000
                width = scene['corridor'][4]
                assert width==config.get('corridor_half_width_m',1.25)
                corridor_widths.add(width)
            c = sample['candidate']
            if c and sample['reason']==0:
                assert c['expiry_ns']==min(sample['release_ns']+80000000,scene['times'][1])
                plans[c['sequence']] = dict(c, release_ns=sample['release_ns'])
                pair_ages.append((sample['release_ns']-scene['stamp'][3])/1e6)
                if not supervisor and c['normal_stop'] and stop_intent_ns is None:
                    stop_intent_ns=sample['release_ns']
        if plan_origin[0] and native['speed_terminal']['trigger_ns']==0 and not plan_origin[2]:
            plan=({'expiry_ns':selected['plan_expiry_ns'],'release_ns':selected['release_ns']}
                  if selected else plans[plan_origin[0]])
            assert 0<plan_origin[1]<=plan['expiry_ns']
            control = native.get('speed_control')
            if control and control['sequence'] not in issued:
                controller_ages.append((control['release_ns']-control['source_ns'])/1e6)
                selected_plan_ages.append((control['release_ns']-plan['release_ns'])/1e6)
                assert control['expiry_ns']==plan_origin[1]
                assert control['input_expiry_ns']<=plan['expiry_ns']
                issued.add(control['sequence'])
            if call.get('normal'):
                if not supervisor:
                    assert now+10_000_000<=int(call['exclusive_expiry_ns'])<=plan_origin[1]
                command_intervals += 1
        terminal = native.get('speed_terminal',terminal)
        if terminal['trigger_ns']:
            if root := native.get('simulation_stop_request'):
                if root['sequence'] not in stop_roots:
                    exposure = pairs[root['frame']]
                    assert exposure['source_ns']==root['source_ns']
                    assert exposure['barrier_source_ns']<=root['request_ns']<=now<root['expiry_ns']
                    assert root['expiry_ns']<=root['scene_expiry_ns']==root['source_ns']+200_000_000
                    assert root['expiry_ns']-root['request_ns']>=10_000_000
                    if terminal['stop_state']<4:
                        assert root['expiry_ns']<=(selected['plan_expiry_ns'] if selected else plans[plan_origin[0]]['expiry_ns'])
                    stop_roots[root['sequence']] = root
            if (first_causal_brake is None and stop_roots and call.get('normal') and
                    (obstacle or call.get('pressure_pa', 0) >= 45000)):
                roots = list(stop_roots.values())
                roles = (0, 1, 2) if obstacle else (1,)
                for response in normal_response(row, roots, [r['request_ns'] for r in roots], roles=roles):
                    stop_actuals.setdefault(response['role'], response)
                    if response['role'] == 1 and response['value'] >= 45000 and call['pressure_pa'] >= 45000:
                        first_causal_brake = response
            snapshot = native.get('native_export',{})
            if snapshot.get('actual') and all(snapshot['actual']):
                sources = [can_frame(wire(value,int(i==2),7,9),i,True,require_wheel=False)
                           for i,value in enumerate(snapshot['actual'])]
                brake, drive = sources[1:]
                if abs(speed)<=.05 and drive['wheel_valid'] and drive['wheel']<=.01 and abs(drive['value'])<=.1 and brake['value']>=100000:
                    oldest = min(brake['source'], drive['source'], drive['wheel_source'])
                    raw_standing.append(oldest)
                elif stop_confirmation_span is None:
                    raw_standing.clear()
            confirm = native.get('stop_confirmation_ns',0)
            if confirm and stop_confirmation_span is None:
                observed = [source for source in raw_standing if source<=confirm]
                stop_confirmation_span = max(observed)-min(observed) if observed else 0
            if terminal['stop_state']==5 and first_complete_ns is None:
                first_complete_ns = now
                confirmed_power_off = bool(terminal['power_off'] and power_status(terminal['power_status'],now)['off'])
        target_speed = gap = None
        for name, actor in target_gt.get(frame,{}).items():
            body = metadata['targets'][name]
            target = obb(actor['pose']['location'][:2],math.radians(actor['pose']['rotation'][2]),body['center'],body['extent'])
            ego = obb((ego_xy[0],-ego_xy[1]),-yaw,metadata['ego_center'],metadata['ego_extent'])
            gap = box_distance(ego,target)
            if clearance_at_spawn is None:
                clearance_at_spawn = min((x-rear[0])*math.cos(yaw)+(-y-rear[1])*math.sin(yaw) for x,y in target)
            target_speed = math.hypot(*actor['velocity_ue'][:2])
        series.append(dict(frame=frame,t=(now-episode_origin)*1e-9,ns=now,speed=speed,progress=progress,
                           cross=cross,heading_deg=math.degrees(heading),target_speed=target_speed,gap=gap,
                           pressure_pa=call.get('pressure_pa'),steer=call.get('angle_rad'),drive_torque_nm=call.get('torque_nm'),protection=call.get('protection',False),
                           normal=call.get('normal',False),normal_stop=call.get('normal_stop',False),
                           stop_ack=all(bool(a) for a in native.get('native_export',{}).get('stop_results',[])) and
                               len(native.get('native_export',{}).get('stop_results',[]))>=3,
                           stop_state=terminal['stop_state'],power_off=terminal['power_off'],
                           stop_trigger_ns=terminal['trigger_ns'], protection_detection_ns=terminal['detection_ns'],
                           selected_speed=native.get('speed_control',{}).get('target_mps')
                               if not terminal['trigger_ns'] and not call.get('protection') else None,
                           rejection=plan_origin[2],confirmation_ns=native.get('stop_confirmation_ns',0),
                           handoff_ns=native.get('stop_handoff_ns',0),ego_gt=[*rear,yaw]))
        if m14:
            series[-1]['stationary'] = abs(speed) <= .001 and all(
                w['solver_omega_rad_s'] == 0 for w in physical['wheels'])
        if depth_stop:
            series[-1]['depth_veto'] = native.get('depth_veto')
        if loss_time_ms is not None:
            if native['diagnostics']['fault'] != 4:
                raise ValueError('wrong fault at front command link')
            series[-1].update(front_loss_ns=native.get('front_command_loss_ns', 0),
                              omissions=native['diagnostics']['omissions'])
        if obstacle or following:
            series[-1]['plan_sequence'] = plan_origin[0]
        if supervisor:
            series[-1]['authority']=native.get('plan_supervisor',{}).get('authority',0)
            series[-1]['plan_request']=selected
            series[-1]['valid_pose']=(native.get('localization') or {}).get('status')==1
    output.mkdir(parents=True,exist_ok=True)
    (output/'evaluation-only.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in series))
    advances = [r['progress'] for r in series]
    steering = [r['steer'] for r in series if r['normal'] and r['steer'] is not None]
    after = [r for r in series if r['t']>=2.25]
    steady = [r for r in series if config.get('plateau_s',[0,0])[0]<=r['t']<config.get('plateau_s',[0,0])[1]]
    case = config['name']
    def distribution(values):
        if not values:
            return None
        ordered = sorted(values)
        return dict(min=ordered[0], p50=median(ordered), p95=ordered[math.ceil(.95*len(ordered))-1],
                    p99=ordered[math.ceil(.99*len(ordered))-1], max=ordered[-1])
    pair_wall = [(row['completed_wall_ns']-row['state_wall_ns'])/1e6
                 for row in pairs.values() if 'completed_wall_ns' in row]
    result = dict(case=case, epoch=history[0]['pose']['stamp'][0] if history else None,
                  frames=len(series), observed_plan_releases=len(history), camera_pairs=len(pairs), camera_lineage=camera,
                  protection_intervals=sum(r['protection'] for r in series),
                  first_protection=next((r for r in series if r['protection']),None),
                  plan_scene_age_ms=distribution(pair_ages),
                  controller_wheel_age_ms=distribution(controller_ages),
                  controller_plan_age_ms=distribution(selected_plan_ages),
                  camera_barrier_wall_ms=distribution(pair_wall), authority_audited_intervals=command_intervals,
                  corridor_half_width_m=sorted(corridor_widths),
                  near_blind_spawn_target_forward_m=clearance_at_spawn,
                  rejections=dict(Counter(str(row['reason']) for row in history if row['reason'])),
                  progress_m=max(advances)-advances[0], speed_max_mps=max(r['speed'] for r in series))
    if len(history):
        try:
            result['replay_matching_rows'] = replay(history,executable,route_path,config,output)
        except ValueError as error:
            if not supervisor:
                raise
            result['replay_error']=str(error)
        if not m14:
            result['teacher'] = feature_history(history,route,sensor_rows,metadata['episode'],output)
    else:
        result['replay_matching_rows'] = 0
    if m14:
        status = read_json(trial/'result.json')
        server = read_json(server_receipt)
        result['localization'] = s01.gnss_evidence(read_json(trial/'localization-config.json'),
                                                    sensor_rows, gnss_ages, outliers, ticks=config['ticks'],
                                                    route=config['route'])
        completed = (not supervisor and status['classical_case'] == case and
                     status['execution_profile'] == config['id'] and status['native_exit'] == 0 and
                     status['status'] == 'PASS_FUNCTIONAL_NATIVE_SOLVER_WORK' and not status['wall_runtime_accepted']
                     and status['settlements'] == status['receipts'] == config['ticks']
                     and server['status'] == 'COMPLETE_ISOLATED_RUN' and server['probe_exit'] == 0
                     and server['server_exit'] == 130 and not server.get('forced_stop'))
    if extended:
        from m14_long_range import braking_budget, ground_audit
        if result['localization']['gnss_hz'] != 20:
            raise ValueError('extended S01 fix rate')
        result['observed_ground'] = ground_audit(trial, pairs, [h for h in history if not h['reason']], horizon=120 if flat60 else 80)
    if depth_stop:
        from m14_depth_veto import evaluate
        event = result['depth_veto'] = evaluate(trial, metadata, target_gt, series, pairs, history, omitted, status)
        result['passed'] = completed and event['passed'] and camera['coverage'] == 1
        if event['passed']:
            result['braking_budget'] = braking_budget(series, event['detected_ns'])
            result['passed'] = result['passed'] and result['braking_budget']['passed']
        (output/'results.json').write_text(json.dumps(result, indent=2)+'\n')
        return result
    if case in ('s01-20-dropout', 's01-20-command-loss', 's01-40-dropout',
               's01-40-command-loss', 'flat-60-dropout', 'flat-60-command-loss'):
        from m14_loss import loss_metrics
        result['loss'] = loss_metrics(case, series, controls, pairs, history, omitted)
        result['passed'] = completed and result['loss']['passed'] and camera['coverage'] == 1
        if extended and result['loss']['passed']:
            result['braking_budget'] = braking_budget(series, result['loss']['detected_ns'])
            result['passed'] = result['passed'] and result['braking_budget']['passed']
        (output/'results.json').write_text(json.dumps(result, indent=2)+'\n')
        return result
    if config.get('dropout_ticks'):
        first = result['first_protection']
        resumed = [r for r in pairs.values() if omitted and r['barrier_frame']>omitted[-1]
                   and 'missing_or_misaligned' not in r]
        if first:
            before = [r for r in series if r['ns']<first['ns']]
            after = [r for r in series if r['ns']>=first['ns'] and r['pressure_pa'] is not None]
            last_scene = max(row['scene']['times'][1] for row in history if row['reason']==0)
            observed = first['protection_detection_ns']
            braking = next((r for r in after if r['pressure_pa']>=1_000_000 and abs(r['drive_torque_nm'])<=1),None)
            verify = (bool(resumed) and len(omitted)==3 and any(r['normal'] for r in before) and
                      all(r['protection'] and not r['normal'] for r in after) and
                      abs(series[-1]['speed'])<=.05 and first['rejection']==3 and
                      last_scene-10_000_000<=observed<=last_scene+50_000_000 and
                      braking and braking['ns']-observed<=230_000_000)
            result['dropout'] = dict(missed_frames=omitted, resumed_pairs=len(resumed),
                last_scene_expiry_ns=last_scene, detected_ns=observed,
                protection_brake_ms=(braking['ns']-observed)/1e6 if braking else None,
                final_speed_mps=series[-1]['speed'], passed=bool(verify))
        else:
            result['dropout'] = dict(passed=False)
        result['passed'] = result['dropout']['passed'] and camera['coverage']>=.95
        (output/'results.json').write_text(json.dumps(result,indent=2)+'\n')
        return result
    if m14:
        m = result['tracking'] = s01.tracking(series, controls, following=following, braking=braking_lead, curve=curve, extended=extended, bend=bend, flat60=flat60,
                                              stop_plan_ns=stop_intent_ns if obstacle else None)
        stop = result['normal_stop'] = s01.normal_stop(series, m['requested_stop_ns'], stop_roots,
            first_causal_brake, stop_confirmation_span, first_complete_ns, confirmed_power_off, terminal['stop_fault'],
            approach_mps=60/3.6 if flat60 else 40/3.6 if extended else 3.6 if following else 3. if curve else 20/3.6, braking=braking_lead or rapid_stop or bend)
        if not extended:
            result['observed_ground'] = s01.ground_support(trial, pairs, history)
        if following:
            from m14_follow import evaluate_follow
            result['following'] = evaluate_follow(trial, metadata, pairs, target_gt, series, history, m)
            cause_verified = stop_intent_ns is None and result['following']['passed']
        if obstacle:
            from m14_obstacle import evaluate_stop
            result['obstacle'] = evaluate_stop(trial, metadata, pairs, target_gt, series, history, m,
                                               stop_roots, first_causal_brake, stop_actuals, status,
                                               following=result.get('following'))
            cause_verified = result['obstacle']['passed']
            if rapid_stop:
                from m14_follow import rapid_response
                response = result['rapid_stop'] = rapid_response(
                    series, m, result['obstacle'], status, metadata['targets']['lead']['id'])
                cause_verified = cause_verified and response['passed']
            if braking_lead:
                from m14_follow import braking_response
                response = result['braking_lead'] = braking_response(
                    series, m, result['obstacle'], status, metadata['targets']['lead']['id'])
                cause_verified = cause_verified and result['following']['passed'] and response['passed']
        elif not following:
            cause_verified = stop_intent_ns is None and not any(target_gt.values())
        if bend:
            from m14_bend import assess_bend
            result['bend'] = assess_bend(frozen, series, m)
            cause_verified = cause_verified and result['bend']['passed']
        if obstacle and stop_intent_ns is None:
            # The end of the scoring window is not a normal-stop request.
            # In particular a protection stop cannot supply its timestamp.
            m.update(passed=False, requested_stop_ns=None)
            stop.update(passed=False, brake_response_ms=None, trigger_speed_kmh=None,
                        trigger_sample_offset_ms=None, distance_to_standstill_m=None, first_standstill_s=None)
        if extended and stop['passed']:
            result['braking_budget'] = braking_budget(series, m['requested_stop_ns'])
            cause_verified = cause_verified and result['braking_budget']['passed']
        passed = completed and m['passed'] and stop['passed'] and not result['rejections'] and cause_verified and not omitted
    elif case=='f01':
        mae = mean(abs(r['speed']-2) for r in steady) if steady else None
        result.update(plateau_mae_mps=mae, plateau_frames=len(steady))
        passed = len(steady)>=299 and result['progress_m']>=10 and mae<=.20 and result['speed_max_mps']<=2.2
    elif case=='f02':
        p_cross=p95([abs(r['cross']) for r in after])
        max_cross=max(abs(r['cross']) for r in after)
        p_heading=p95([abs(r['heading_deg']) for r in after])
        angle=max(map(abs,steering),default=0)
        slew=max((abs(a-b)/.01 for a,b in zip(steering,steering[1:])),default=0)
        result.update(cross_p95_m=p_cross,cross_max_m=max_cross,heading_p95_deg=p_heading,
                      steer_max_rad=angle,steer_slew_rad_s=slew)
        passed = result['progress_m']>=10 and p_cross<=.30 and max_cross<=.60 and p_heading<=3 and angle<=.3001 and slew<=1.001
    elif case.startswith('endurance-'):
        cap=config['speed_cap_mps']
        mae=mean(abs(r['speed']-cap) for r in steady) if steady else None
        cross=p95([abs(r['cross']) for r in after])
        result.update(plateau_mae_mps=mae, plateau_frames=len(steady), cross_p95_m=cross,
                      cross_max_m=max(abs(r['cross']) for r in after),
                      heading_p95_deg=p95([abs(r['heading_deg']) for r in after]),
                      steer_max_rad=max(map(abs,steering),default=0),
                      steer_slew_rad_s=max((abs(a-b)/.01 for a,b in zip(steering,steering[1:])),default=0),
                      normal_stop_intervals=sum(r['normal_stop'] for r in series))
        mission = {}
        for label, begin, until, target in (
                ('initial', 7, 10, .5), ('reduced', 19, 22, .3),
                ('hold', 31, 34, 0.), ('restart', 41, 44, .5)):
            consecutive = longest = 0
            for row in series:
                if not begin <= row['t'] < until:
                    continue
                speed_good = abs(row['speed']-target) <= (.01 if label=='hold' else .05)
                if label=='hold':
                    speed_good = (speed_good and row['drive_torque_nm'] is not None and
                        abs(row['drive_torque_nm'])<=1 and (row['pressure_pa'] or 0)>=100000)
                consecutive = consecutive+1 if speed_good and row['normal'] and not row['protection'] else 0
                longest = max(consecutive,longest)
            mission[label] = longest*.01
        result['mission_uninterrupted_s'] = mission
        # The one-minute checkpoint includes the entire initial hold and ramps.
        # Its commanded distance is 22 m at the case's declared speed profile.
        minimum_progress = 17.6 if case == 'endurance-1' else config['ticks'] * .004
        passed = (len(steady)>=config['ticks']-4501 and mae is not None and mae<=.10 and result['speed_max_mps']<=.60 and
                  result['progress_m']>=minimum_progress and cross<=.30 and result['cross_max_m']<=.60 and
                  not result['normal_stop_intervals'] and all(duration>=2 for duration in mission.values()))
    elif case.startswith('f03'):
        stop=next((r for r in series if stop_intent_ns and r['ns']>=stop_intent_ns and abs(r['speed'])<=.05),None)
        delay=(first_causal_brake['applied_ns']-stop_intent_ns)/1e6 if first_causal_brake and stop_intent_ns else None
        stopped=(stop['ns']-stop_intent_ns)/1e3/1e3/1e3 if stop else None
        remaining=[r['gap'] for r in series if r['gap'] is not None]
        gap=min(remaining) if remaining else None
        last=[r for r in series if series[-1]['t']-r['t']<=1]
        stopped_before_end = (all(abs(r['speed'])<=.05 and (r['normal_stop'] or r is series[-1]) for r in last)
                              and len(last)>=99 and first_complete_ns is not None and
                              series[-1]['ns']-first_complete_ns>=1_000_000_000)
        pedestrian_stopped = case!='f03-pedestrian' or (all((r['target_speed'] or 0)<.05 for r in last) and
            any((r['target_speed'] or 0)>.10 for r in series))
        approach = next((r['speed'] for r in series if stop_intent_ns and r['ns']>=stop_intent_ns),None)
        result.update(first_stop_plan_ns=stop_intent_ns, approach_speed_mps=approach,
                      brake_response_ms=delay, first_causal_brake=first_causal_brake, stop_response_s=stopped,
                      minimum_gap_m=gap, final_hold=stopped_before_end, pedestrian_script_verified=pedestrian_stopped,
                      stop_root_renewals=len(stop_roots), distinct_stop_source_frames=len({r['frame'] for r in stop_roots.values()}),
                      stop_ack=any(r['stop_ack'] for r in series), handoff_ns=series[-1]['handoff_ns'],
                      confirmation_ns=series[-1]['confirmation_ns'],
                      stop_confirmation_original_span_ms=stop_confirmation_span/1e6 if stop_confirmation_span is not None else None,
                      complete_ns=first_complete_ns, bms_off=confirmed_power_off,
                      stop_state=series[-1]['stop_state'], stop_fault=terminal['stop_fault'])
        passed = (delay is not None and delay<=230 and stopped is not None and stopped<=5 and gap is not None and gap>=1 and
            result['stop_ack'] and result['handoff_ns'] and result['confirmation_ns'] and result['bms_off'] and
            result['stop_state']==5 and stop_confirmation_span>=60_000_000 and stopped_before_end and pedestrian_stopped)
    else:
        gaps=[r['gap'] for r in series if r['gap'] is not None]
        steady_gaps=[r['gap'] for r in steady if r['gap'] is not None]
        mae=mean(abs(r['speed']-r['target_speed']) for r in steady if r['target_speed'] is not None) if steady_gaps else None
        lead=mean(r['target_speed'] for r in steady if r['target_speed'] is not None) if steady_gaps else None
        p_gap=p95(steady_gaps) if steady_gaps else None
        gap=min(gaps) if gaps else None
        result.update(follow_speed_mae_mps=mae, lead_plateau_mps=lead, plateau_gap_p95_m=p_gap,
                      minimum_gap_m=gap, plateau_frames=len(steady_gaps),
                      normal_stop_intervals=sum(r['normal_stop'] for r in series))
        passed = (len(steady_gaps)>=299 and mae is not None and mae<=.25 and abs(lead-1)<=.05 and gap>=1 and
                  p_gap<=5 and not result['normal_stop_intervals'] and not terminal['trigger_ns'])
        if case == 'f04-30':
            slower = [r for r in series if 27 <= r['t'] < 30 and r['target_speed'] is not None]
            slowed_lead = mean(r['target_speed'] for r in slower) if slower else None
            slowed_ego = mean(r['speed'] for r in slower) if slower else None
            slower_mae = mean(abs(r['speed'] - r['target_speed']) for r in slower) if slower else None
            result['lead_deceleration'] = dict(samples=len(slower), lead_mps=slowed_lead,
                                               ego_mps=slowed_ego, speed_mae_mps=slower_mae)
            passed = bool(passed and len(slower) >= 299 and abs(slowed_lead - .65) <= .05
                          and slowed_ego < .9 and slower_mae <= .25)
    result['passed'] = bool(passed and result['protection_intervals']==0 and result['observed_plan_releases'] and
                            len(series)>=config['ticks'] and camera['coverage']>=.95 and
                            (clearance_at_spawn is None or clearance_at_spawn>=4.99))
    if supervisor:
        result['nominal_physics_passed']=result['passed']
        authority=supervisor.summarize(series,pairs.values())
        authority['inference_wall_ms']=distribution(
            [row['wall_ns']/1e6 for row in supervisor.learned.values() if row['wall_ns']])
        result['supervisor']=authority
        result['passed']=bool(authority['passed'] and 'replay_error' not in result and
            (result['passed'] or supervisor.fault in ('both','shared')))
    (output/'results.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--native-replay',type=Path,required=True)
    options=parser.parse_args()
    result=evaluate(options.trial,options.output,options.native_replay)
    print(json.dumps(result,indent=2))
    return 0 if result['passed'] else 2


if __name__=='__main__':
    raise SystemExit(main())
