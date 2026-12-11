"""Pack the causal M11 input and join independent, future-only risk labels."""
from collections import Counter, deque
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
import subprocess

import numpy as np

from audit_m11_classical import CLASSES, Route, replay, replay_input
from audit_m11_localization import world_xy
from evidence_io import json_rows, read_json


SHAPES = dict(ego=(12, 10), route=(12, 8, 4), objects=(12, 8, 18), history_mask=(12,),
              route_mask=(12, 8), object_mask=(12, 8), velocity_mask=(12, 8))
VELOCITY_COLUMNS = [2, 3, 6, 7]
PERIOD_NS = 50_000_000
FUTURE_NS = 2_000_000_000


def sha256(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as file:
        for block in iter(lambda: file.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def features(release, route, imu):
    # The audit is a record of original producer inputs. Candidate is read separately.
    now = release['release_ns']
    pose, capture, scene, force = (release[key] for key in ('pose', 'capture_pose', 'scene', 'force'))
    if not all((pose, capture, scene, force)) or release['limits'][1] <= 0:
        return None
    stamp, scene_stamp = pose['stamp'], scene['stamp']
    if (pose['status'] != 1 or scene['status'] == 2 or stamp[:2] != scene_stamp[:2] or
            capture['stamp'] != scene_stamp or force[0] != stamp[0] or
            not scene_stamp[3] <= scene['times'][0] <= now < scene['times'][1] or
            not stamp[3] <= now or not force[2] <= now < force[3]):
        return None
    source = pose['sources'][0]
    if source not in imu or not 0 <= now-source <= 20_000_000:
        return None
    state = pose['state']
    progress, cross, heading = route.project(*state[:3])
    cap = release['limits'][1]
    waypoints, route_mask = route.lookahead(progress, state, cap)
    ranked = []
    c, s = math.cos(heading), math.sin(heading)
    supported = [(c*x-s*y, s*x+c*y) for (x,y,_,_), valid in zip(waypoints, route_mask) if valid]
    for track in scene['tracks']:
        if not track['relative']:
            continue
        identity = track['identity']
        if not identity[2] <= scene_stamp[3] <= now < identity[3]:
            raise ValueError('non-causal metric track')
        x, y, sx, sy, _, vx, vy = track['relative']
        velocity = vx is not None and vy is not None
        _, _, _, _, _, _, svx, svy, length, width, unknown_speed = track['geometry']
        age = (now-identity[2])*1e-9
        along = c*x-s*y
        lateral = s*x+c*y
        motion = 0 if velocity else unknown_speed*age
        lateral_route = min(supported, key=lambda p: abs(p[0]-along))[1] if supported else 0
        intersects = along+length+2*sx+motion >= 0 and abs(lateral-lateral_route) <= .94+width+2*sy+motion
        key = (not intersects, max(0., along-2*sx-motion), identity[0])
        ranked.append((key, [x, y, vx if velocity else 0, vy if velocity else 0, sx, sy,
                           svx if velocity else 0, svy if velocity else 0, track['confidence'],
                           age, width, length, *[float(track['class']==k) for k in CLASSES]], velocity))
    selected = sorted(ranked)[:8]
    return dict(ego=[state[3], imu[source], pose['yaw_rate'], cross, heading, cap, *force[4:8]],
                route=waypoints, objects=[item[1] for item in selected]+[[0]*18]*(8-len(selected)),
                history_mask=1, route_mask=route_mask, object_mask=[1]*len(selected)+[0]*(8-len(selected)),
                velocity_mask=[int(item[2]) for item in selected]+[0]*(8-len(selected)))


class History:
    def __init__(self):
        self.rows = deque(maxlen=12)
        self.previous = None
        self.zero = {key: np.zeros(shape[1:], dtype=np.float32) for key, shape in SHAPES.items()}

    def append(self, release, row):
        pose = release['pose']
        identity = tuple(pose['stamp'][:2]) if pose else ()
        now = release['release_ns']
        if self.previous and (identity != self.previous[0] or now-self.previous[1] != PERIOD_NS):
            self.rows.clear()
        self.previous = identity, now
        self.rows.append(row if row is not None else self.zero)
        if len(self.rows) != 12 or not all(entry['history_mask'] for entry in self.rows):
            return None
        return {k: np.asarray([entry[k] for entry in self.rows], dtype=np.float32) for k in SHAPES}


def route_poses(route, distances):
    indices = np.clip(np.searchsorted(route.arc, distances)-1, 0, len(route.segments)-1)
    segments = np.asarray([[*origin, c, s] for origin, _, c, s in route.segments])
    start = segments[indices]
    step = (distances-np.asarray(route.arc)[indices])[:, None]
    return start[:, :2]+step*start[:, 2:], start[:, 2:]


def boxes_touch(ego, forward, extent, target):
    """Vectorized SAT with four axes, one inflated ego OBB at each original tick."""
    right = np.column_stack((-forward[:, 1], forward[:, 0]))
    t_forward, t_right = target[:, 2:4], target[:, 4:6]
    delta = target[:, :2]-ego
    def dot(a, b):
        return np.abs(np.einsum('ij,ij->i', a, b))
    touches = np.ones(len(ego), dtype=bool)
    for axis in (forward, right, t_forward, t_right):
        radius = (extent[0]*dot(forward, axis)+extent[1]*dot(right, axis)+
                  target[:, 6]*dot(t_forward, axis)+target[:, 7]*dot(t_right, axis))
        touches &= dot(delta, axis) <= radius
    return np.any(touches)


class RiskOracle:
    def __init__(self, trial, route, metadata, trace):
        self.route = route
        self.rear = read_json(trial/'frozen-route.json')['rear_axle_actor_m']
        self.center = np.array([metadata['ego_center'][0]-self.rear[0],
                                -(metadata['ego_center'][1]-self.rear[1])])
        self.extent = np.asarray(metadata['ego_extent'][:2])+1.
        self.times = np.asarray([row['native']['now_ns'] for row in trace])
        self.frames = [row['frame'] for row in trace]
        if np.any(np.diff(self.times) <= 0) or np.any(np.diff(self.frames) != 1):
            raise ValueError('invalid independent ego timeline')
        self.trace = trace
        ground_truth = {r['frame']: r['targets'] for r in json_rows(trial/'classical-target-gt.jsonl')}
        self.targets = {}
        for name, body in metadata['targets'].items():
            values = {}
            for frame, actors in ground_truth.items():
                if name not in actors:
                    continue
                actor = actors[name]['pose']
                yaw = -math.radians(actor['rotation'][2])
                c, s = math.cos(yaw), math.sin(yaw)
                bx, by = body['center'][0], -body['center'][1]
                yaw -= math.radians(body.get('rotation', [0, 0, 0])[2])
                cr, sr = math.cos(yaw), math.sin(yaw)
                values[frame] = [actor['location'][0]+c*bx-s*by, -actor['location'][1]+s*bx+c*by,
                                 cr, sr, -sr, cr, *body['extent'][:2]]
            self.targets[name] = values

    def label(self, now):
        first, last = np.searchsorted(self.times, [now, now+FUTURE_NS])
        if first == 0 or last >= len(self.times):
            return None
        outer = self.times[first-1:last+1]-now
        samples = np.unique(np.r_[0, self.times[first:last]-now, FUTURE_NS])
        progress, speed = [], []
        for index in (first-1, first):
            state = self.trace[index]['vehicle_state']
            yaw = -math.radians(state['rotation_ue_deg'][2])
            progress.append(self.route.project(*world_xy(state, self.rear), yaw)[0])
            speed.append(self.trace[index]['physics']['body_forward_velocity_m_s'])
        velocity = max(0., np.interp(0, outer[:2], speed))
        start = np.interp(0, outer[:2], progress)
        distances = start+velocity*samples*1e-9
        if distances[-1] > self.route.arc[-1]:
            return None
        ego, forward = route_poses(self.route, distances)
        ego += self.center[0]*forward+self.center[1]*np.column_stack((-forward[:, 1], forward[:, 0]))
        frames = self.frames[first-1:last+1]
        if any(frame not in source for source in self.targets.values() for frame in frames):
            return None
        for source in self.targets.values():
            recorded = np.array([source[frame] for frame in frames])
            target = np.column_stack([np.interp(samples, outer, col) for col in recorded.T])
            target[:, 2:4] /= np.linalg.norm(target[:, 2:4], axis=1)[:, None]
            target[:, 4:6] = np.column_stack((-target[:, 3], target[:, 2]))
            if boxes_touch(ego, forward, self.extent, target):
                return 1.
        return 0.


def replay_with_cap(releases, executable, route, cap, force_envelope=None):
    """Recalculate the native Teacher and PlanGate on unchanged acquisitions."""
    # The alternate force envelope is a training intervention with the same
    # recorded observation times and dynamics inputs. It is never exported as
    # physical runtime evidence.
    replay_rows = releases
    if force_envelope is not None:
        replay_rows = [dict(row, force=[*row['force'][:4], *force_envelope, *row['force'][6:]])
                       if row['force'] else row for row in releases]
    inputs = ''.join(replay_input(row)+'\n' for row in replay_rows)
    result = subprocess.run([str(executable), str(route), str(cap)], input=inputs,
                            capture_output=True, text=True, check=True)
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    if len(rows) != len(releases):
        raise ValueError('Teacher changed the release count')
    for original, variant in zip(replay_rows, rows):
        for key in ('release_ns', 'pose', 'capture_pose', 'scene', 'force'):
            if original[key] != variant[key]:
                raise ValueError(f'Teacher changed the original {key} for cap {cap}')
    return rows


def pack_trial(trial, output, name, group, replay_binary=None, speed_caps=(), low_speed_force=None):
    metadata = read_json(trial/'metric-config.json')
    route = Route(trial/'route.txt')
    trace = list(json_rows(trial/'trace.jsonl'))
    if any('pose_input' in row for row in trace):
        raise ValueError('controller received a GT pose')
    releases = list({entry['release_ns']: entry for row in trace
                     if (entry := row['native'].get('classical'))}.values())
    imu = {row['source_ns']: row['imu']['acceleration_ue_mps2'][0]
           for row in json_rows(trial/'localization-sensors.jsonl') if row.get('imu')}
    output.mkdir(exist_ok=True, parents=True)
    pairs = capture_receipts(trial, metadata)
    if replay_binary:
        replay_directory = output/'replay'/name
        replay_directory.mkdir(exist_ok=True, parents=True)
        replay(releases, replay_binary, trial/'route.txt', metadata['classical'], replay_directory)
    if speed_caps and not replay_binary:
        raise ValueError('speed cap variants require native Teacher replay')
    packed = {key: [] for key in (*SHAPES, 'trajectory', 'target_speed', 'risk', 'release_ns')}
    cap_counts = {}

    def append_campaign(rows):
        history = History()
        start = len(packed['release_ns'])
        for release in rows:
            now = release['release_ns']
            window = history.append(release, features(release, route, imu))
            if window is None or release['reason'] != 0:
                continue
            scene = release['scene']
            pair = pairs.get(scene['stamp'][2])
            if (not pair or scene['stamp'] != [pair['epoch'], pair['source_clock'], pair['frame'], pair['source_ns']]
                    or scene['times'][0] != pair['barrier_source_ns']
                    or scene['pair'] != [metadata['episode'], metadata['ego'], pair['rgb_sensor'], pair['depth_sensor']]):
                raise ValueError(f'plan scene has no matching capture receipt in {name}')
            label = release['candidate']
            if label['expiry_ns'] != min(now+80_000_000, scene['times'][1]):
                raise ValueError('unexpected Teacher expiry')
            trajectory = np.asarray(label['trajectory'], dtype=np.float32)
            if (trajectory.shape != (21, 4) or not np.isfinite(trajectory).all() or
                    abs(label['target_mps']-trajectory[2, 3]) > 1e-6):
                raise ValueError('invalid Teacher output')
            for key, value in window.items():
                packed[key].append(value)
            packed['trajectory'].append(trajectory)
            packed['target_speed'].append([label['target_mps']])
            packed['release_ns'].append(now)
        return len(packed['release_ns']) - start

    # Variants belong to the original episode and use its independent split.
    # Each cap gets a fresh history over the same causal sensor acquisitions.
    original_cap = metadata['classical']['speed_cap_mps']
    cap_counts[str(original_cap)] = append_campaign(releases)
    for cap in speed_caps:
        if cap < original_cap:
            variant = replay_with_cap(releases, replay_binary, trial/'route.txt', cap)
            cap_counts[str(cap)] = append_campaign(variant)
            if low_speed_force is not None and cap <= .5:
                variant = replay_with_cap(releases, replay_binary, trial/'route.txt', cap, low_speed_force)
                cap_counts[f'{cap}/alternate-force'] = append_campaign(variant)
    if not packed['release_ns']:
        raise ValueError(f'no complete causal histories in {name}')
    # Open independent targets only after constructing causal input windows.
    oracle = RiskOracle(trial, route, metadata, trace)
    risk_by_release = {}
    for now in packed['release_ns']:
        if now not in risk_by_release:
            risk_by_release[now] = oracle.label(now)
        risk = risk_by_release[now]
        packed['risk'].append([risk if risk is not None else -1.])
    path = output/(name+'.npz')
    np.savez_compressed(path, **packed)
    frames = [[pair['rgb']['sha256'], pair['depth']['sha256']] for pair in pairs.values()]
    return dict(name=name, case=metadata['case'], group=group, file=path.name, sha256=sha256(path),
                epoch=next(iter(pairs.values()))['epoch'], episode=metadata['episode'], total_releases=len(releases),
                nominal=sum(x['reason']==0 for x in releases), complete=len(packed['release_ns']), cap_counts=cap_counts,
                risk_counts=dict(Counter(int(x[0]) for x in packed['risk'])), frame_hashes=frames)


def capture_receipts(trial, metadata):
    pairs = {}
    previous = (-1, -1)
    clock = None
    for pair in json_rows(trial/'metric-pairs.jsonl'):
        identity = (pair['epoch'], pair['source_clock'])
        frame, time = pair['frame'], pair['source_ns']
        if (clock and identity != clock) or frame <= previous[0] or time <= previous[1]:
            raise ValueError(f'duplicate, reordered or cross-epoch frame in {trial}')
        clock, previous = identity, (frame, time)
        for channel in ('rgb', 'depth'):
            image = pair[channel]
            if (image['frame'] != frame or image['source_ns'] != time or len(image['sha256']) != 64
                    or pair[channel+'_sensor'] != metadata['sensors'][channel]['id']
                    or not (trial/image['path']).is_file()):
                raise ValueError(f'incomplete {channel} capture receipt in {trial} frame {frame}')
        pairs[frame] = pair
    if not pairs or len(pairs) != metadata['pairs'] or metadata['errors']:
        raise ValueError(f'incomplete capture receipts in {trial}')
    return pairs


def overlap(split_rows):
    keys = ['route', 'road', 'actor_script', 'seed']
    for split, rows in split_rows.items():
        if (len({row['name'] for row in rows}) != len(rows) or len({row['group']['seed'] for row in rows}) != len(rows)
                or len({(row['episode'], row['epoch']) for row in rows}) != len(rows)):
            raise ValueError(f'duplicate episode identity in {split}')
    for a, b in combinations(split_rows, 2):
        left, right = split_rows[a], split_rows[b]
        for key in keys:
            if {row['group'][key] for row in left} & {row['group'][key] for row in right}:
                raise ValueError(f'{key} overlaps {a} and {b}')
        for channel in (0, 1):
            left_hashes = {p[channel] for row in left for p in row['frame_hashes']}
            right_hashes = {p[channel] for row in right for p in row['frame_hashes']}
            if left_hashes & right_hashes:
                raise ValueError(f'original frame hashes overlap {a} and {b}, channel={channel}')
        if {(str(x['episode']), x['epoch']) for x in left} & {(str(x['episode']), x['epoch']) for x in right}:
            raise ValueError(f'episode/epoch overlaps {a} and {b}')


def verify_counts(rows, split):
    conditions = Counter(x['case'] for x in rows)
    risk = Counter()
    for row in rows:
        risk.update({int(k): v for k, v in row['risk_counts'].items()})
    minimum = 48 if split == 'train' else 12
    expected = {'f01', 'f02', 'f03-car', 'f03-pedestrian', 'f04'}
    if (len(rows) < minimum or conditions.keys() != expected or
            (split != 'train' and (min(conditions.values()) < 2 or min(risk[0], risk[1]) < 100))):
        raise ValueError(f'{split} incomplete: {dict(conditions)}, risk={dict(risk)}')
    return dict(episodes=len(rows), conditions=dict(conditions), risk=dict(risk))


def arrays(directory, rows):
    groups = {key: [] for key in (*SHAPES, 'trajectory', 'target_speed', 'risk', 'release_ns', 'case', 'episode')}
    for row in rows:
        path = directory/row['file']
        if sha256(path) != row['sha256']:
            raise ValueError(f'artifact changed: {path}')
        with np.load(path) as data:
            for key in data.files:
                groups[key].append(np.asarray(data[key], dtype=np.int64 if key=='release_ns' else np.float32))
        groups['case'].append(np.repeat(row['case'], row['complete']))
        groups['episode'].append(np.repeat(row['name'], row['complete']))
    return {key: np.concatenate(values) for key, values in groups.items()}


def normalization(data):
    result = {}
    for key in ('ego', 'route', 'objects'):
        value = data[key]
        mask = data[{'ego': 'history_mask', 'route': 'route_mask', 'objects': 'object_mask'}[key]].astype(bool)
        means, scales = [], []
        for col in range(value.shape[-1]):
            valid = data['velocity_mask'].astype(bool) if key=='objects' and col in VELOCITY_COLUMNS else mask
            observed = value[..., col][valid].astype(np.float64)
            means.append(float(observed.mean()) if observed.size else 0.)
            scales.append(max(float(observed.std()), .01) if observed.size else 1.)
        result[key] = [means, scales]
    return result
