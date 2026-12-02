"""Owned RGB/depth acquisition and a separate evaluation-only geometry stream."""
from dataclasses import asdict
import gzip
import hashlib
import json
import math
from pathlib import Path
from threading import Condition
import time


def metric_args(parser):
    parser.add_argument('--metric-camera', nargs=4, metavar=('PROFILE', 'CASE', 'MODEL', 'MANIFEST'))


def metric_config(options):
    if not options.metric_camera:
        return None
    path, case, model, manifest = options.metric_camera
    profile = json.loads(Path(path).read_text())
    fixed = dict(id='m11-metric-world-v1', calibration_revision=1, camera_width=2560, camera_height=1536,
                 camera_fov_deg=90, camera_actor_x_m=1.6, camera_actor_z_m=1.7, camera_pitch_deg=-5,
                 sensor_tick_seconds=.099999, physics_frames_per_exposure=10, delivery_lag_frames=4,
                 scene_lifetime_ms=200)
    if (any(profile.get(key)!=value for key,value in fixed.items()) or not options.cameras or
            not options.localization or options.localization[1:3] != ['shadow', 'straight'] or
            options.m10_functional_camera or options.localization_fault or case not in ('plane', 'static', 'moving')):
        raise ValueError('metric camera fixture scope')
    return profile, case, Path(model), Path(manifest)


def source_ns(timestamp):
    return math.floor(timestamp*1e9+.5)


def vector(location):
    return [location.x, location.y, location.z]


def pose(transform):
    return dict(location=vector(transform.location),
                rotation=[transform.rotation.roll, transform.rotation.pitch, transform.rotation.yaw])


class MetricCamera:
    def __init__(self, config, output, binding_frame):
        from physical_ai.perception.async_native_2k_v1 import PinnedNativeBackend
        from physical_ai.perception.contract import sha256_file
        self.profile, self.case, model, manifest = config
        self.backend = PinnedNativeBackend(model, manifest) if self.case != 'plane' else None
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
        for kind in self.images:
            (output/kind).mkdir()
        self.log = (output/'metric-pairs.jsonl').open('x')
        self.gt = (output/'metric-gt.jsonl').open('x')
        self.meta = dict(profile=self.profile, case=self.case, model_sha256=sha256_file(model),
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
        if self.case != 'plane':
            for item in cfg['targets']:
                location = spawn.transform(carla.Location(x=item['x_m'], y=item['y_m']))
                target = world.spawn_actor(collection.find(item['blueprint']),
                    carla.Transform(location, carla.Rotation(yaw=spawn.rotation.yaw)))
                self.targets[item['name']] = target
                if self.case == 'moving':
                    target.enable_constant_velocity(carla.Vector3D(x=cfg['moving_speed_mps']))
                else:
                    target.apply_control(carla.VehicleControl(hand_brake=True))
        self.meta.update(episode=world.id, ego=ego.id,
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
        frame = snapshot.frame
        self.frames[frame] = (snapshot.timestamp.elapsed_seconds, self._eval(snapshot))
        self.frames.pop(frame-20, None)
        exposure = frame-self.profile['delivery_lag_frames']
        with self.condition:
            if self.first is None:
                if frame > self.binding_frame+20:
                    raise RuntimeError('initial RGB phase missing')
                return
            if exposure < self.first or (exposure-self.first)%self.profile['physics_frames_per_exposure']:
                return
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
        self._publish(exposure, row, pair, targets)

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
        stored = self.case != 'plane' or self.pairs in (19, 29, 39)
        if stored:
            for kind, (image, _) in pair.items():
                raw = bytes(image.raw_data)
                original = self.output/kind/f'{exposure}.bgra.gz'
                with gzip.open(original, 'xb', compresslevel=1) as archive:
                    archive.write(raw)
                row[kind] = dict(path=str(original.relative_to(self.output)),
                                 sha256=hashlib.sha256(raw).hexdigest(), frame=image.frame,
                                 source_ns=source_ns(image.timestamp))
        if self.backend:
            identity = FrameIdentity(42, DOMAIN, exposure, row['source_ns'], 1, row['revision'])
            result = self.backend.infer(BgraPacket(identity, bytes(rgb.raw_data), rgb_wall))
            row['detections'] = [asdict(d) for d in result.detections]
        row['completed_wall_ns'] = time.monotonic_ns()
        self.log.write(json.dumps(row, separators=(',', ':'))+'\n')
        self.gt.write(json.dumps(dict(frame=exposure, rgb_pose=pose(rgb.transform), depth_pose=pose(depth.transform),
            targets=targets, plane=self._plane_hits(depth) if self.case == 'plane' and stored else []),
            separators=(',', ':'))+'\n')
        self.pairs += 1

    def close(self):
        for sensor in self.sensors.values():
            if sensor.is_alive:
                sensor.stop()
                sensor.destroy()
        for target in self.targets.values():
            if target.is_alive:
                target.destroy()
        self.log.close()
        self.gt.close()
        (self.output/'metric-config.json').write_text(json.dumps(
            dict(self.meta, pairs=self.pairs, errors=self.errors,
                 final_inflight={kind:sorted(stream) for kind,stream in self.images.items()}), indent=2)+'\n')
