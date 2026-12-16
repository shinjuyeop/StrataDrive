"""M11 localization fixture configuration and independent CARLA sensor ingress."""
import hashlib
import json
import math
import os
from pathlib import Path
from threading import Condition
import time



def profile_args(parser):
    parser.add_argument('--localization', nargs=4, metavar=('PROFILE', 'MODE', 'ROUTE', 'SEED'))
    parser.add_argument('--localization-fault', choices=('gnss', 'imu'), default=None)
    parser.add_argument('--localization-gnss-hz', type=int, choices=(10, 20), default=10)


def configure_gnss_rate(profile, hz):
    if hz not in (10, 20):
        raise ValueError('unsupported GNSS rate')
    if hz == 20:
        # The tick lies just below five physics steps in CARLA's float clock.
        profile['gnss']['sensor_tick'] = 0.049999


def configure(options, route):
    if not options.localization:
        if options.localization_fault or options.localization_gnss_hz != 10:
            raise ValueError('localization options require localization')
        return None, route
    path, mode, name, seed = options.localization
    from m11_metric_camera import M14_PROFILES, classical_case
    classical = classical_case(options)
    profile = json.loads(Path(path).read_text())
    endurance = bool(classical and classical['name'].startswith('endurance-'))
    m14 = bool(classical and classical['id'] in M14_PROFILES)
    curve = m14 and classical['name'] == 's02-curve'
    straight40 = m14 and classical['name'] in ('s01-40', 's01-40-dropout', 's01-40-command-loss', 's01-40-car', 's01-40-braking')
    bend40 = m14 and classical['name'] == 's01-40-bend'
    flat60 = m14 and classical['name'] in ('flat-60', 'flat-60-dropout', 'flat-60-command-loss', 'flat-60-car', 'flat-60-braking')
    straight20 = m14 and not flat60 and not curve and not straight40 and not bend40
    if m14 and (not route or mode != 'control' or name != classical['route'] or options.localization_fault or
                (straight20 and route.get('scenario') != 'S01')):
        raise ValueError('M14 requires its frozen route and closed-loop localization')
    if flat60 and hashlib.sha256(json.dumps(route, sort_keys=True).encode()).hexdigest() != (
            '116d4047d540665377afb75a8ecac69337de31b42401c51f4d98290a8329c9ce'):
        raise ValueError('flat road geometry')
    if bend40 and hashlib.sha256(json.dumps(route, sort_keys=True).encode()).hexdigest() != (
            'f5573781bab4a3c2fa11d11c91b76569074d14562c2dfe6a5bcc688a959d88e3'):
        raise ValueError('S01 bend geometry')
    if straight40 and hashlib.sha256(json.dumps(route, sort_keys=True).encode()).hexdigest() != (
            '3ead6968b49d0811ea3be8c37680678cd88c0100de41808b7dd9787a4b883620'):
        raise ValueError('extended S01 route identity')
    if curve and hashlib.sha256(json.dumps(route, sort_keys=True).encode()).hexdigest() != (
            '2aaf918d48e7c5f1c4e1d80e2344d8c7b55d6366a5b67079a2ff0e07ed0190f5'):
        raise ValueError('S02 route identity')
    route_schema = ('m14-flat60-v1' if flat60 else 'm14-bend40-v1' if bend40 else 'm14-straight40-v1' if straight40 else 'm8-reference-v1' if straight20 else 'm13-endurance-v1' if endurance else
                    'm11-collection-route-v1' if options.classical_collection else 'm8-curve30-v1')
    if (not route or route['schema'] != route_schema or not options.solver_work
            or not options.simulation_continuous or (options.cameras and not options.metric_camera) or options.speed_loop
            or options.supervised_speed or options.propulsion_aware
            or profile['id'] != 'm11-localization-v1'
            or options.ticks != (classical['ticks'] if classical else profile['ticks']) or profile['physics_ms'] != 10
            or mode not in ('sensors', 'shadow', 'control') or int(seed) not in profile['seeds']
            or name not in profile['routes'] or (name == 'right-check' and mode != 'sensors')
            or (options.localization_fault and mode != 'control')):
        raise ValueError('localization profile scope')
    if endurance and (mode!='control' or options.classical_collection or
                      not os.environ.get('STRATADRIVE_M12_BRIDGE')):
        raise ValueError('endurance requires the distributed functional control fixture')
    if options.localization_gnss_hz == 20 and not m14:
        if mode != 'control' or not os.environ.get('STRATADRIVE_M12_BRIDGE'):
            raise ValueError('20 Hz GNSS requires M14 or distributed functional control')
    configure_gnss_rate(profile, options.localization_gnss_hz)
    case = profile['routes'][name]
    if classical:
        case = dict(case, first=classical['first'], last=classical['last'])
    points = route['points'][case['first']:case['last']+1]
    if m14:
        case['completion_m'] = route['completion_m']
    if options.classical_collection:
        if len(points)!=len(route['points']) or int(seed)!=route['seed'] or options.ticks!=route['ticks']:
            raise ValueError('collection route/seed binding')
    yaw = math.remainder(-math.radians(points[0]['yaw']), 2*math.pi)
    return dict(profile=profile, mode=mode, route=name, seed=int(seed), case=case,
                initial_yaw_rad=yaw, fault=options.localization_fault), dict(
        route, ticks=options.ticks, points=points, completion_m=case['completion_m'])


def native_profile(settings):
    case = settings['case']
    return (f"m11:{settings['mode']} {case['curvature_inv_m']:.17g} "
            f"{settings['initial_yaw_rad']:.17g} {settings['profile']['gnss']['rear_lever_x_m']:.17g}")


def native_input(row, epoch, clock, *, omit=None, replay=False, both_axles=False):
    gnss = None if omit == 'gnss' else row['gnss']
    imu = None if omit == 'imu' else row['imu']
    ax, yaw_rate = (imu['acceleration_ue_mps2'][0], -imu['gyro_ue_rad_s'][2]) if imu else (0, 0)
    x, y = gnss['project_xy_m'] if gnss else (0, 0)
    message = (f"LOC {epoch} {clock} {row['frame']} {row['source_ns']} "
               f"{int(imu is not None)} {ax:.17g} {yaw_rate:.17g} {int(gnss is not None)} {x:.17g} {y:.17g}")
    if replay:
        omega = row['wheel_omega_rad_s']
        message += f" {int(omit != 'wheel')} {(omega[2]+omega[3])*.355/2:.17g}"
        if both_axles:
            message += f" {(omega[0]+omega[1])*.355/2:.17g}"
    return message


class LocalizationSensors:
    def __init__(self, world, ego, settings, rear_axle, calibration_point, output):
        import carla

        self.carla = carla
        self.queue = {'imu': {}, 'gnss': {}}
        self.condition = Condition()
        self.sensors = []
        self.error = None
        self.output = output
        self.path = output / 'localization-sensors.jsonl'
        self.profile = settings['profile']
        self.gnss_phase = None
        self.binding = None
        self.frame_wait_s = 5 if os.environ.get("STRATADRIVE_M12_BRIDGE") else .10
        self.map = world.get_map()
        self.config = {}
        gnss = self.profile['gnss']
        self.gnss_period_frames = round(gnss['sensor_tick'] * 1000 / self.profile['physics_ms'])
        imu = self.profile['imu']
        ref = carla.Location(x=calibration_point['x'], y=calibration_point['y'])
        origin = self.map.transform_to_geolocation(ref)
        east = self.map.transform_to_geolocation(ref + carla.Location(x=1))
        south = self.map.transform_to_geolocation(ref + carla.Location(y=1))
        sigma = gnss['horizontal_stddev_m']
        try:
            for kind, attributes, offset in (
                ('gnss', dict(sensor_tick=gnss['sensor_tick'], noise_seed=settings['seed'],
                              noise_lat_stddev=sigma * math.hypot(east.latitude-origin.latitude,
                                                                 south.latitude-origin.latitude),
                              noise_lon_stddev=sigma * math.hypot(east.longitude-origin.longitude,
                                                                 south.longitude-origin.longitude)),
                 carla.Location(x=rear_axle[0]+gnss['rear_lever_x_m'], y=rear_axle[1], z=rear_axle[2])),
                ('imu', dict(sensor_tick=imu['sensor_tick'], noise_seed=settings['seed'],
                             noise_accel_stddev_x=imu['accel_x_stddev_mps2'],
                             noise_gyro_stddev_z=imu['gyro_z_stddev_rad_s'],
                             noise_gyro_bias_z=imu['gyro_z_bias_rad_s']),
                 carla.Location(x=rear_axle[0], y=rear_axle[1], z=rear_axle[2])),
            ):
                bp = world.get_blueprint_library().find('sensor.other.' + kind)
                for key, value in attributes.items():
                    bp.set_attribute(key, str(value))
                sensor = world.spawn_actor(bp, carla.Transform(offset), attach_to=ego,
                                           attachment_type=carla.AttachmentType.Rigid)
                self.sensors.append(sensor)
                self.config[kind] = dict(id=sensor.id, attributes=sensor.attributes,
                                         actor_offset_m=[offset.x, offset.y, offset.z])
                sensor.listen(lambda value, name=kind: self.receive(name, value))
            self.log = self.path.open('x')
        except Exception:
            for sensor in self.sensors:
                sensor.destroy()
            raise
        (output / 'localization-config.json').write_text(json.dumps(
            dict(settings, world_id=world.id, ego_id=ego.id, sensors=self.config), indent=2)+'\n')

    def receive(self, kind, sample):
        received = time.monotonic_ns()
        if kind == 'gnss':
            payload = dict(latitude=sample.latitude, longitude=sample.longitude, altitude=sample.altitude)
        else:
            payload = dict(acceleration_ue_mps2=[sample.accelerometer.x, sample.accelerometer.y,
                                                sample.accelerometer.z],
                           gyro_ue_rad_s=[sample.gyroscope.x, sample.gyroscope.y, sample.gyroscope.z])
        with self.condition:
            bucket = self.queue[kind]
            if sample.frame in bucket or len(bucket) >= 16:
                self.error = f'{kind} duplicate or overflow: {sample.frame}'
            else:
                bucket[sample.frame] = dict(frame=sample.frame, timestamp=sample.timestamp,
                                            receipt_wall_ns=received, **payload)
            self.condition.notify_all()

    def observe(self, frame, timestamp, omega):
        if self.binding is None:
            self.binding = frame
        late = []
        with self.condition:
            wait_imu = frame > self.binding
            expect_gnss = (self.gnss_phase is not None and
                           (frame - self.gnss_phase) % self.gnss_period_frames == 0)
            self.condition.wait_for(lambda: self.error or
                ((not wait_imu or frame in self.queue['imu']) and
                 (not expect_gnss or frame in self.queue['gnss'])), timeout=self.frame_wait_s)
            if self.gnss_phase is None and wait_imu:
                self.condition.wait_for(lambda: self.error or frame in self.queue['gnss'], timeout=.05)
            if self.error:
                raise RuntimeError(self.error)
            for kind, queue in self.queue.items():
                for stamp in list(queue):
                    if stamp < frame:
                        late.append(dict(sensor=kind, **queue.pop(stamp)))
            samples = {kind: queue.pop(frame, None) for kind, queue in self.queue.items()}
        rejected = []
        for kind, sample in samples.items():
            if sample is not None and (sample['frame'] != frame or sample['timestamp'] != timestamp):
                rejected.append(dict(sensor=kind, **sample))
                samples[kind] = None
        if self.gnss_phase is None and samples['gnss']:
            self.gnss_phase = frame
        missing = [name for name, expected in (('imu', wait_imu), ('gnss', expect_gnss))
                   if expected and samples[name] is None]
        gnss = samples['gnss']
        if gnss:
            loc = self.map.geolocation_to_transform(self.carla.GeoLocation(
                gnss['latitude'], gnss['longitude'], gnss['altitude']))
            gnss['project_xy_m'] = [loc.x, -loc.y]
        row = dict(frame=frame, timestamp=timestamp, source_ns=math.floor(timestamp*1e9+.5),
                   wheel_omega_rad_s=omega, **samples)
        if missing or late or rejected:
            row['callback_events'] = dict(missing=missing, late=late, rejected=rejected)
        self.log.write(json.dumps(row, separators=(',', ':'), allow_nan=False)+'\n')
        return row

    def close(self):
        for sensor in self.sensors:
            if sensor.is_alive:
                sensor.stop()
                sensor.destroy()
        self.log.close()
