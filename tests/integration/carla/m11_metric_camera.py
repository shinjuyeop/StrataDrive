"""Owned RGB/depth acquisition and a separate evaluation-only geometry stream."""
from dataclasses import asdict
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
from threading import Condition
import time


def metric_args(parser):
    parser.add_argument('--classical', type=Path, metavar='PROFILE')
    parser.add_argument('--classical-dropout', action='store_true')
    parser.add_argument('--classical-collection', action='store_true')
    parser.add_argument('--learned-shadow', type=Path)
    parser.add_argument('--learned-control', type=Path)
    parser.add_argument('--learned-fault', choices=('none','timeout','invalid','both','shared'), default='none')
    parser.add_argument('--rpc-port', type=int, default=2200)
    parser.add_argument('--metric-camera', nargs=4, metavar=('PROFILE', 'CASE', 'MODEL', 'MANIFEST'))


def metric_config(options):
    if not options.metric_camera:
        if (options.classical or options.classical_dropout or options.classical_collection or options.learned_shadow
                or options.learned_control or options.learned_fault!='none' or options.rpc_port!=2200):
            raise ValueError("classical fixture requires the metric camera")
        return None
    path, case, model, manifest = options.metric_camera
    profile = json.loads(Path(path).read_text())
    fixed = dict(id='m11-metric-world-v1', calibration_revision=1, camera_width=2560, camera_height=1536,
                 camera_fov_deg=90, camera_actor_x_m=1.6, camera_actor_z_m=1.7, camera_pitch_deg=-5,
                 sensor_tick_seconds=.099999, physics_frames_per_exposure=10, delivery_lag_frames=4,
                 scene_lifetime_ms=200)
    classical = classical_case(options)
    if ((options.learned_shadow or options.learned_control) and (not options.classical or getattr(options, 'wall_native', False))
            or (options.learned_control and (options.learned_shadow or options.classical_collection or options.classical_dropout))):
        raise ValueError('learned planning requires its exclusive classical simulation-time profile')
    if options.learned_fault!='none' and (not options.learned_control or case!='f01'):
        raise ValueError('learned fault injection requires the straight closed-loop fixture')
    if options.classical_collection and not classical:
        raise ValueError('collection requires classical planning')
    distributed = bool(classical and os.environ.get("STRATADRIVE_M12_BRIDGE"))
    if not (1024<=options.rpc_port<=65533) or (options.rpc_port!=2200 and not (
            options.classical_collection or options.learned_shadow or options.learned_control or distributed)):
        raise ValueError('isolated classical collection RPC port')
    loc_valid = (options.localization and
                 (options.localization[1:3] == ['control', classical['route']] if classical else
                  options.localization[1:3] == ['shadow', 'straight']))
    if options.classical_dropout and (not classical or case != 'f01'):
        raise ValueError('dropout requires the classical straight fixture')
    if (any(profile.get(key)!=value for key,value in fixed.items()) or not options.cameras or
            not loc_valid or options.m10_functional_camera or options.localization_fault or
            (classical is None and case not in ('plane', 'static', 'moving'))):
        raise ValueError('metric camera fixture scope')
    return profile, case, Path(model), Path(manifest), classical


M14_PROFILES = {
    'm14-braking40-v1': ('s01-40-braking', 'PROFILE M14-2-S01-BRAKING'),
    'm14-stopped-car40-v1': ('s01-40-car', 'PROFILE M14-2-S01-CAR'),
    'm14-dropout40-v1': ('s01-40-dropout', 'PROFILE M14-2-S01'),
    'm14-command-loss40-v1': ('s01-40-command-loss', 'PROFILE M14-2-S01'),
    'm14-bend40-v1': ('s01-40-bend', 'PROFILE M14-2-S01-BEND'),
    'm14-dropout60-v1': ('flat-60-dropout', 'PROFILE M14-3-FLAT'),
    'm14-command-loss60-v1': ('flat-60-command-loss', 'PROFILE M14-3-FLAT'),
    'm14-braking60-v1': ('flat-60-braking', 'PROFILE M14-3-FLAT'),
    'm14-veto60-v1': ('flat-60-car', 'PROFILE M14-3-FLAT'),
    'm14-flat60-v1': ('flat-60', 'PROFILE M14-3-FLAT'),
    'm14-straight40-v1': ('s01-40', 'PROFILE M14-2-S01'),
    'm14-curve-v1': ('s02-curve', 'PROFILE M14-1-S02'),
    'm14-dropout20-v1': ('s01-20-dropout', 'PROFILE M14-1-S01'),
    'm14-command-loss20-v1': ('s01-20-command-loss', 'PROFILE M14-1-S01'),
    'm14-straight20-v1': ('s01-20', 'PROFILE M14-1-S01'),
    'm14-stopped-car20-v1': ('s01-20-car', 'PROFILE M14-1-S01-CAR'),
    'm14-braking20-v1': ('s01-20-braking', 'PROFILE M14-1-S01-BRAKING'),
    'm14-follow20-v1': ('s01-20-follow', 'PROFILE M14-1-S01-FOLLOW'),
    'm14-crossing20-v1': ('s01-20-crossing', 'PROFILE M14-1-S01-CROSSING'),
}


def classical_case(options):
    if not options.classical:
        return None
    profile = json.loads(options.classical.read_text())
    name = options.metric_camera[1]
    case = profile['cases'].get(name)
    if profile['id'] in M14_PROFILES:
        expected_name, _ = M14_PROFILES[profile['id']]
        expected = dict(ticks=4500, route='straight', first=0, last=720, speed_cap_mps=20/3.6,
                        corridor_half_width_m=1.45, plateau_s=[18.34, 28.34])
        if expected_name in ('flat-60', 'flat-60-dropout', 'flat-60-command-loss', 'flat-60-car', 'flat-60-braking'):
            expected.update(ticks=8000, last=2000, speed_cap_mps=60/3.6, corridor_half_width_m=1.65, plateau_s=[55, 65])
            if expected_name == 'flat-60-braking':
                expected['target'] = dict(name='lead', blueprint='vehicle.audi.a2', x_m=320, y_m=0, speed_mps=5.5,
                                          deceleration=dict(first_tick=5850, last_tick=5960, speed_mps=0))
            if expected_name == 'flat-60-car':
                expected['target'] = dict(name='stopped-car', blueprint='vehicle.audi.a2', x_m=700, y_m=0)
            if expected_name == 'flat-60-dropout':
                expected['dropout_ticks'] = [6000, 6030]
            if expected_name == 'flat-60-command-loss':
                expected['front_command_loss_ms'] = 60000
            if options.localization_gnss_hz != 20:
                raise ValueError('flat road requires 20 Hz GNSS')
        elif expected_name in ('s01-40', 's01-40-dropout', 's01-40-command-loss', 's01-40-car', 's01-40-braking', 's01-40-bend'):
            expected.update(ticks=8000, last=920, speed_cap_mps=40/3.6, corridor_half_width_m=1.65, plateau_s=[38.34, 48.34])
            if expected_name == 's01-40-bend':
                expected.update(last=910, plateau_s=[38.34, 43.34])
            if expected_name == 's01-40-dropout':
                expected['dropout_ticks'] = [4400, 4430]
            if expected_name == 's01-40-command-loss':
                expected['front_command_loss_ms'] = 44000
            if expected_name == 's01-40-braking':
                expected['target'] = dict(name='lead', blueprint='vehicle.audi.a2', x_m=148, y_m=0, speed_mps=5.5,
                                          deceleration=dict(first_tick=5350, last_tick=5460, speed_mps=0))
            if expected_name == 's01-40-car':
                expected['target'] = dict(name='stopped-car', blueprint='vehicle.audi.a2', x_m=445, y_m=0)
            if options.localization_gnss_hz != 20:
                raise ValueError('extended S01 requires 20 Hz GNSS')
        elif expected_name == 's02-curve':
            expected.update(ticks=3500, route='curve', first=160, speed_cap_mps=3., plateau_s=[12.2, 22.2])
        elif expected_name == 's01-20-dropout':
            expected['dropout_ticks'] = [2400, 2430]
        elif expected_name == 's01-20-command-loss':
            expected['front_command_loss_ms'] = 24000
        elif expected_name == 's01-20-car':
            expected['target'] = dict(name='stopped-car', blueprint='vehicle.audi.a2', x_m=145, y_m=0)
        elif expected_name in ('s01-20-follow', 's01-20-braking'):
            expected.update(ticks=6000, follow_s=[38.34, 48.34],
                            target=dict(name='lead', blueprint='vehicle.audi.a2', x_m=31.5, y_m=0, speed_mps=3.6))
            if expected_name == 's01-20-braking':
                expected['target']['deceleration'] = dict(first_tick=5080, last_tick=5440, speed_mps=0)
        elif expected_name == 's01-20-crossing':
            expected['target'] = dict(name='pedestrian', blueprint='walker.pedestrian.0001', x_m=143.5,
                                      y_m=-3.5, cross_speed_mps=1.2, start_tick=2980, stop_after_ticks=3500)
        if bridge := os.environ.get('STRATADRIVE_M12_BRIDGE'):
            if name not in ('s01-20', 's01-40', 'flat-60') or not Path(bridge).is_file():
                raise ValueError('unregistered distributed M14 fixture')
            scope = json.loads(Path(bridge).read_text())
            if (scope.get('case') != name or scope.get('planner') != 'classical' or
                    scope.get('expected_physical_intervals') != expected['ticks'] or scope.get('cruise_reference') is not False or
                    scope.get('gnss_hz') != 20 or options.localization_gnss_hz != 20):
                raise ValueError('distributed S01 scope')
        if (name != expected_name or case != expected or
                options.classical_collection or options.classical_dropout or options.learned_control or
                options.learned_shadow):
            raise ValueError('M14 requires the frozen Classical fixture')
    elif profile['id'] != 'm11-classical-v1' or name in {c for c, _ in M14_PROFILES.values()}:
        raise ValueError('classical fixture identity')
    if (profile['localization_profile'] != 'm11-localization-v1' or
            profile['metric_profile'] != 'm11-metric-world-v1' or case is None
            or options.ticks != case['ticks'] or profile['closed_fixture_near_field'] is not True):
        raise ValueError('classical fixture scope')
    if options.classical_collection and (options.classical_dropout or not 1000<=case['ticks']<=3000):
        raise ValueError('collection scope')
    return dict(case, name=name, id=profile['id'], near_field=True, near_field_basis=profile['near_field_basis'],
                dropout_ticks=[500, 530] if options.classical_dropout else
                case.get('dropout_ticks') if name in ('s01-20-dropout', 's01-40-dropout', 'flat-60-dropout') else None)


def source_ns(timestamp):
    return math.floor(timestamp*1e9+.5)


def vector(location):
    return [location.x, location.y, location.z]


def pose(transform):
    return dict(location=vector(transform.location),
                rotation=[transform.rotation.roll, transform.rotation.pitch, transform.rotation.yaw])


def save_pixels(path, raw):
    with gzip.open(path, 'xb', compresslevel=1) as archive:
        archive.write(raw)


class PairArchive:
    """Overlap a single immutable pair with inference, then drain before the next pair."""

    def __init__(self):
        from concurrent.futures import ThreadPoolExecutor
        self.workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='m14-pixels')
        self.pending = []

    def drain(self):
        for write in self.pending:
            write.result()
        self.pending.clear()

    def submit(self, files):
        self.drain()
        if len(files) != 2 or any(not isinstance(raw, bytes) for _, raw in files):
            raise ValueError('require one immutable image pair')
        for path, raw in files:
            self.pending.append(self.workers.submit(save_pixels, path, raw))

    def close(self):
        try:
            self.drain()
        finally:
            self.workers.shutdown(wait=True)


class MetricCamera:
    def __init__(self, config, output, binding_frame):
        from physical_ai.perception.async_native_2k_v1 import PinnedNativeBackend
        from physical_ai.perception.contract import sha256_file
        self.profile, self.case, model, manifest, self.classical = config
        self.remote = None
        self.shadow_camera = os.environ.get("STRATADRIVE_M12_ASYNC_CAMERA") == "1"
        self.active_camera = os.environ.get("STRATADRIVE_M12_ACTIVE_CAMERA") == "1"
        self.async_camera = self.shadow_camera or self.active_camera
        if os.environ.get("STRATADRIVE_M12_BRIDGE"):
            from camera_client import AsyncCamera, RemoteCamera

            if self.case == "plane":
                raise ValueError("distributed metric camera requires the driving fixture")
            bridge = os.environ["STRATADRIVE_M12_BRIDGE"]
            self.remote = (AsyncCamera(bridge, output, use_results=self.active_camera)
                           if self.async_camera else RemoteCamera(bridge))
        elif self.async_camera:
            raise ValueError("asynchronous camera requires the distributed runner")
        self.backend = PinnedNativeBackend(model, manifest) if self.case != 'plane' and not self.remote else None
        self.condition = Condition()
        self.output = output
        self.binding_frame = binding_frame
        self.wall_enable_ns = time.monotonic_ns()
        self.images = {'rgb': {}, 'depth': {}}
        self.sensors = {}
        self.targets = {}
        self.frames = {}
        self.first = None
        self.errors = []
        self.pairs = 0
        self.live_depth = None
        self.archive = PairArchive() if self.classical and self.classical['id'] in M14_PROFILES else None
        for kind in self.images:
            (output/kind).mkdir()
        self.log = (output/'metric-pairs.jsonl').open('x')
        self.gt = (output/'metric-gt.jsonl').open('x')
        self.gt_physics = (output/'classical-target-gt.jsonl').open('x') if self.classical else None
        self.meta = dict(profile=self.profile, case=self.case, remote_shadow=self.shadow_camera, remote_active=self.active_camera, model_sha256=sha256_file(model),
                         model_manifest_sha256=sha256_file(manifest), wall_enable_ns=self.wall_enable_ns)

    def attach(self, world, ego, spawn, carla):
        self.world = world
        self.carla = carla
        collection = world.get_blueprint_library()
        cfg = self.profile
        for kind in self.images:
            blueprint = collection.find('sensor.camera.'+kind)
            for key, value in (
                ('image_size_x', cfg['camera_width']), ('image_size_y', cfg['camera_height']),
                ('fov', cfg['camera_fov_deg']), ('sensor_tick', cfg['sensor_tick_seconds']),
                ('role_name', f"m11-{kind}"),
            ):
                blueprint.set_attribute(key, str(value))
            mount = carla.Transform(carla.Location(x=cfg['camera_actor_x_m'], z=cfg['camera_actor_z_m']),
                                    carla.Rotation(pitch=cfg['camera_pitch_deg']))
            sensor = world.spawn_actor(blueprint, mount, attach_to=ego, attachment_type=carla.AttachmentType.Rigid)
            self.sensors[kind] = sensor
            sensor.listen(lambda image, name=kind: self.receive(name, image))
        if self.classical:
            items = [self.classical['target']] if 'target' in self.classical else []
        else:
            items = cfg['targets'] if self.case != 'plane' else []
        if items:
            for item in items:
                location = spawn.transform(carla.Location(x=item['x_m'], y=item['y_m']))
                target = world.spawn_actor(collection.find(item['blueprint']),
                    carla.Transform(location, carla.Rotation(yaw=spawn.rotation.yaw)))
                self.targets[item['name']] = target
                if 'cross_speed_mps' in item:
                    direction = spawn.get_right_vector()
                    if item.get('direction') == 'oncoming':
                        forward = spawn.get_forward_vector()
                        direction = carla.Vector3D(x=-forward.x,y=-forward.y)
                    # Delayed crossing belongs to the server's physics clock after bind.
                    speed = 0. if self.case == 's01-20-crossing' else item['cross_speed_mps']
                    target.apply_control(carla.WalkerControl(direction=direction, speed=speed))
                elif self.case == 'moving' or 'speed_mps' in item:
                    target.enable_constant_velocity(carla.Vector3D(x=item.get('speed_mps', cfg['moving_speed_mps'])))
                else:
                    target.apply_control(carla.VehicleControl(hand_brake=True))
        self.meta.update(episode=world.id, ego=ego.id, classical=self.classical,
            ego_extent=vector(ego.bounding_box.extent), ego_center=vector(ego.bounding_box.location),
            sensors={kind:dict(id=sensor.id, attributes=sensor.attributes) for kind,sensor in self.sensors.items()},
            targets={name:dict(id=target.id, type_id=target.type_id, extent=vector(target.bounding_box.extent),
                         center=vector(target.bounding_box.location),
                         rotation=[target.bounding_box.rotation.roll,target.bounding_box.rotation.pitch,target.bounding_box.rotation.yaw])
                     for name,target in self.targets.items()})

    def receive(self, kind, image):
        received = time.monotonic_ns()
        if image.frame <= self.binding_frame:
            return
        with self.condition:
            channel = self.images[kind]
            if image.frame in channel or len(channel) >= 4:
                self.errors.append(dict(frame=image.frame, kind=kind, reason='duplicate-or-overflow'))
            else:
                channel[image.frame] = image, received
                if kind == 'rgb' and self.first is None:
                    self.first = image.frame
            self.condition.notify_all()

    def _eval(self, snapshot):
        targets = {}
        for name, actor in self.targets.items():
            state = snapshot.find(actor.id)
            if state is not None:
                targets[name] = dict(pose=pose(state.get_transform()), velocity_ue=vector(state.get_velocity()))
        return targets

    def _plane_hits(self, image):
        carla = self.carla
        focal = image.width / (2*math.tan(math.radians(image.fov)/2))
        transform = image.transform
        result = []
        for x in (image.width//10, image.width//2, image.width*9//10):
            for y in (image.height*2//3, image.height*3//4, image.height*4//5):
                dx, dy = (x+.5-image.width/2)/focal, (image.height/2-y-.5)/focal
                end = transform.transform(carla.Location(x=55,y=55*dx,z=55*dy))
                hits = self.world.cast_ray(transform.location, end)
                # A short vertical ray witnesses the surveyed flat lane even
                # when the long physics ray meets a non-rendered collision volume.
                origin = transform.location
                if end.z >= origin.z:
                    continue
                scale = -origin.z/(end.z-origin.z)
                ground = carla.Location(x=origin.x+scale*(end.x-origin.x),
                                        y=origin.y+scale*(end.y-origin.y),z=.25)
                vertical = self.world.cast_ray(ground, ground+carla.Location(z=-.50))
                result.append(dict(pixel=[x,y], ray_hits=[dict(hit=vector(hit.location), label=str(hit.label))
                                   for hit in hits], ground_hits=[dict(hit=vector(hit.location), label=str(hit.label))
                                   for hit in vertical]))
        return result

    def observe(self, snapshot, wall_ns):
        captured = self._observe(snapshot, wall_ns)
        if not self.active_camera:
            return captured
        reference = self.remote.take(snapshot.frame, source_ns(snapshot.timestamp.elapsed_seconds))
        return 'M12_PAIR ' + json.dumps(reference, separators=(',', ':')) + '\n' if reference else None

    def _observe(self, snapshot, wall_ns):
        frame = snapshot.frame
        targets = self._eval(snapshot)
        self.frames[frame] = (snapshot.timestamp.elapsed_seconds, targets)
        if self.gt_physics:
            self.gt_physics.write(json.dumps(dict(frame=frame,targets=targets),separators=(',', ':'))+'\n')
        self.frames.pop(frame-20, None)
        exposure = frame-self.profile['delivery_lag_frames']
        with self.condition:
            if self.first is None:
                if not self.async_camera and frame > self.binding_frame+20:
                    raise RuntimeError('initial RGB phase missing')
                return
            if exposure < self.first or (exposure-self.first)%self.profile['physics_frames_per_exposure']:
                return
            if not self.async_camera:
                self.condition.wait_for(lambda: all(exposure in q for q in self.images.values()), timeout=10)
            pair = {}
            for kind, channel in self.images.items():
                for old in [past for past in channel if past < exposure]:
                    channel.pop(old)
                    self.errors.append(dict(frame=old, kind=kind, reason='unpaired-old-exposure'))
                pair[kind] = channel.pop(exposure, None)
        timestamp, targets = self.frames[exposure]
        row = dict(frame=exposure, source_ns=source_ns(timestamp), timestamp=timestamp, barrier_frame=frame,
                   state_wall_ns=wall_ns, barrier_source_ns=source_ns(snapshot.timestamp.elapsed_seconds))
        expected_size = self.profile['camera_width'], self.profile['camera_height']
        for kind, entry in pair.items():
            if not entry or (entry[0].width,entry[0].height) != expected_size or entry[0].timestamp != timestamp:
                row['missing_or_misaligned'] = kind
        if 'missing_or_misaligned' in row:
            self.log.write(json.dumps(row)+'\n')
            return
        return self._publish(exposure, row, pair, targets)

    def _publish(self, exposure, row, pair, targets):
        from physical_ai.perception.async_native_2k_v1 import BgraPacket
        from physical_ai.perception.contract import FrameIdentity
        from m7_1p_bridge import DOMAIN
        rgb, rgb_wall = pair['rgb']
        depth, depth_wall = pair['depth']
        row['rgb_wall_ns'], row['depth_wall_ns'] = rgb_wall, depth_wall
        row['epoch'], row['source_clock'], row['wall_clock'] = 42, DOMAIN, 1
        row['rgb_sensor'], row['depth_sensor'] = self.sensors['rgb'].id, self.sensors['depth'].id
        row['revision'] = self.profile['calibration_revision']
        row['detections'] = []
        stored = not self.shadow_camera and (self.case != 'plane' or self.pairs in (19, 29, 39))
        pixels = {}
        if stored:
            files = []
            for kind, (image, _) in pair.items():
                raw = bytes(image.raw_data)
                original = self.output/kind/f'{exposure}.bgra.gz'
                if self.archive:
                    pixels[kind] = raw
                    files.append((original, raw))
                else:
                    save_pixels(original, raw)
                row[kind] = dict(path=str(original.relative_to(self.output)),
                                 sha256=hashlib.sha256(raw).hexdigest(), frame=image.frame,
                                 source_ns=source_ns(image.timestamp))
            if self.archive:
                self.archive.submit(files)
                row['inference_begin_wall_ns'] = time.monotonic_ns()
        if self.backend:
            identity = FrameIdentity(42, DOMAIN, exposure, row['source_ns'], 1, row['revision'])
            result = self.backend.infer(BgraPacket(identity, pixels.get('rgb') or bytes(rgb.raw_data), rgb_wall))
            row['detections'] = [asdict(d) for d in result.detections]
        reference = None
        if self.remote:
            row['detections'], row['distributed_camera'], reference = self.remote.infer(
                row, self.meta, pixels.get('rgb') or bytes(rgb.raw_data), pixels.get('depth') or bytes(depth.raw_data))
        row['completed_wall_ns'] = time.monotonic_ns()
        self.log.write(json.dumps(row, separators=(',', ':'))+'\n')
        self.gt.write(json.dumps(dict(frame=exposure, rgb_pose=pose(rgb.transform), depth_pose=pose(depth.transform),
            targets=targets, plane=self._plane_hits(depth) if self.case == 'plane' and stored else []),
            separators=(',', ':'))+'\n')
        self.pairs += 1
        if self.remote:
            return 'M12_PAIR ' + json.dumps(reference, separators=(',', ':')) + '\n' if reference else None
        if self.classical:
            from physical_ai.perception.depth_handoff import write_depth
            if self.live_depth is None:
                self.live_depth = (self.output/'live-depth.bgra').open('xb', buffering=0)
            write_depth(self.live_depth, pixels.get('depth') or depth.raw_data)
            return pair_fields(row,self.meta).decode()

    def close(self):
        for sensor in self.sensors.values():
            if sensor.is_alive:
                sensor.stop()
                sensor.destroy()
        for target in self.targets.values():
            if target.is_alive:
                target.destroy()
        if self.remote:
            self.remote.close()
        self.log.close()
        self.gt.close()
        if self.gt_physics:
            self.gt_physics.close()
        if self.live_depth is not None:
            self.live_depth.close()
            (self.output/'live-depth.bgra').unlink(missing_ok=True)
        if self.archive:
            self.archive.close()
            self.meta['archive'] = 'gzip-pair-drained-v1'
        (self.output/'metric-config.json').write_text(json.dumps(
            dict(self.meta, pairs=self.pairs, errors=self.errors,
                 final_inflight={kind:sorted(stream) for kind,stream in self.images.items()}), indent=2)+'\n')

def pair_fields(row, cfg, variant=None):
    owner=cfg['episode'],cfg['ego'],row['rgb_sensor'],row['depth_sensor']
    depth=row['depth']
    header=['PAIR',row['barrier_source_ns'],row['completed_wall_ns'],row['state_wall_ns']]
    rgb_stamp=[row['epoch'],row['source_clock'],row['wall_clock'],row['rgb']['frame'],
               row['rgb']['source_ns'],row['rgb_wall_ns'],row['revision']]
    depth_stamp=[row['epoch'],row['source_clock'],depth['frame']+int(variant=='misaligned'),
                 depth['source_ns'],row['depth_wall_ns'],row['revision']]
    boxes=[] if variant=='unassociated' else row['detections']
    fields=header+rgb_stamp+list(owner)+depth_stamp+list(owner)+[cfg['model_sha256'],len(boxes)]
    for box in boxes:
        fields.extend((box['class_id'],box['score'],*box['box']))
    return ' '.join(map(str,fields)).encode()+b'\n'
