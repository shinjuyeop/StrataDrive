"""Probe CARLA Low actor visibility without an ego vehicle, driving or control output."""
import argparse
from contextlib import contextmanager, ExitStack
import gzip
import hashlib
import json
import math
from pathlib import Path
import queue
import signal
import socket
import subprocess
import time

import numpy as np

from audit_m11_metric_world import WIDTH, HEIGHT, bbox_geometry, rotation
from m14_obstacle import visible_surface


def pose(t):
    r = t.rotation
    return dict(location=xyz(t.location), rotation=[r.roll, r.pitch, r.yaw])


def xyz(v):
    return [v.x, v.y, v.z]


@contextmanager
def map_asset(directory, flat):
    """Supply a new map to a dedicated server, leaving existing assets alone."""
    if not flat:
        yield 'Town06_Opt'
        return
    source = Path(__file__).resolve().with_name('scenarios')/'m14_flat_road_v1.xodr'
    if not source.is_file():
        raise FileNotFoundError(source)
    target = directory/'OpenDriveMap.xodr'
    target.symlink_to(source)
    entry = target.lstat()
    try:
        yield 'OpenDriveMap'
    finally:
        if not entry.st_ino == target.lstat().st_ino or target.readlink() != source:
            raise RuntimeError('unexpected change to map link')
        target.unlink()


def check_flat_lane(world, town, path, carla):
    """Test physical support every 5 m, including edges of procedural mesh sections."""
    original = Path(__file__).with_name('scenarios')/'m14_flat_road_v1.xodr'
    if town.to_opendrive().strip() != original.read_text().strip():
        raise ValueError('unexpected OpenDRIVE content')
    for _ in range(20):
        world.tick(20.)
    rays = []
    for x in range(25, 1026, 5):
        for dy in (-1.6, 0., 1.6):
            y = 1.8+dy
            hits = world.cast_ray(carla.Location(x, y, 1.), carla.Location(x, y, -1.))
            heights = [v.location.z for v in hits]
            rays.append(dict(x=x, y=y, z=heights))
    supported = sum(bool(r['z']) and max(map(abs, r['z'])) <= .01 for r in rays)
    result = dict(xodr_sha256=hashlib.sha256(original.read_bytes()).hexdigest(), rays=rays,
                  supported=supported, driving_test=False)
    (path/'surface.json').write_text(json.dumps(result, allow_nan=False)+'\n')
    print('road support', supported, len(rays), flush=True)


def capture(client, path, carla, map_name, stack, *, sweep=False, mirrored=False):
    """Acquire static poses or translate the two cameras past a stationary target."""
    world = client.get_world()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = .05
    settings.no_rendering_mode = False
    world.apply_settings(settings)
    town = world.get_map()
    if town.name.split('/')[-1] != map_name:
        raise ValueError(town.name)
    road, lane = 40, -7
    if map_name == 'OpenDriveMap':
        check_flat_lane(world, town, path, carla)
        road, lane = 1, -1

    def mount_at(station):
        t = town.get_waypoint_xodr(road, lane, station).transform
        t.location.z += 1.6953
        t.rotation.pitch = -5.
        return t

    origin = mount_at(80.)
    bp = world.get_blueprint_library()
    queues = {}
    sensors = []
    for name in ('rgb', 'depth'):
        blueprint = bp.find('sensor.camera.'+name)
        for key, value in [('image_size_x', WIDTH), ('image_size_y', HEIGHT), ('fov', 90)]:
            blueprint.set_attribute(key, str(value))
        sensor = world.spawn_actor(blueprint, origin)
        queues[name] = queue.Queue()
        stack.callback(sensor.destroy)
        sensor.listen(queues[name].put)
        stack.callback(sensor.stop)
        sensors.append(sensor)
    def move_sensors(desired):
        errors = client.apply_batch_sync([carla.command.ApplyTransform(s.id, desired) for s in sensors], False)
        if len(errors) != len(sensors) or any(r.has_error() for r in errors):
            raise RuntimeError('camera transform batch failed')

    def tick():
        frame = world.tick(20.)
        snap = world.get_snapshot()
        images = {k: q.get(timeout=15) for k, q in queues.items()}
        if (snap.frame != frame or any(v.frame != frame for v in images.values())
                or pose(images['rgb'].transform) != pose(images['depth'].transform)):
            raise RuntimeError(('unmatched exposure', frame, snap.frame,
                                {k: (v.frame, pose(v.transform)) for k, v in images.items()}))
        return snap, images
    for _ in range(8):
        tick()
    def sweep_frames(actor, z):
        target = mark(132., z)
        actor.set_transform(target)
        move_sensors(origin)
        for _ in range(16):
            tick()
        # Camera pose study only. The motion is imposed, not controlled by the vehicle.
        for i in range(67):
            station = 80.+i*(60/3.6)*.05
            desired = mount_at(station)
            move_sensors(desired)
            snap, images = tick()
            if images['rgb'].transform.location.distance(desired.location) > .01:
                raise ValueError('stale camera transform')
            if i % 2 == 0:
                yield i//2, 212.-station, target, snap, images

    def still_frames(actor, z):
        for distance in (82, 92, 96, 98, 99, 100, 101, 102, 103, 104, 105, 106, 108, 110, 112, 114, 116, 118, 120, 122, 124):
            desired = mark(distance, z)
            actor.set_transform(desired)
            for _ in range(3):
                snap, images = tick()
            yield distance, distance, desired, snap, images

    for name, model, height, lateral in [
            ('stopped-car', 'vehicle.audi.a2', -.007, 0.),
            ('pedestrian', 'walker.pedestrian.0001', .9515, -3.5)]:
        if mirrored:
            lateral = -lateral if lateral else .5
        def mark(distance, z):
            t = town.get_waypoint_xodr(road, lane, 80.+distance).transform
            t.location = t.location + t.get_right_vector()*lateral + carla.Location(z=z)
            return t
        actor = world.spawn_actor(bp.find(model), mark(80., height+.4))
        actor.set_simulate_physics(False)
        box = actor.bounding_box
        target = dict(type_id=model, extent=xyz(box.extent), center=xyz(box.location),
                      rotation=[box.rotation.roll, box.rotation.pitch, box.rotation.yaw])
        with (path/(name+'.jsonl')).open('x') as output:
            sequence = sweep_frames if sweep else still_frames
            for key, distance, t, snap, images in sequence(actor, height):
                actual = snap.find(actor.id).get_transform()
                if t.location.distance(actual.location) > .01:
                    raise RuntimeError((t, actual))
                state = dict(pose=pose(actual), velocity_ue=xyz(snap.find(actor.id).get_velocity()))
                mount = pose(images['rgb'].transform)
                camera = np.array(mount['location']), rotation(*mount['rotation'])
                truth = bbox_geometry(target, state, camera, require_metric_range=False)
                if truth is None:
                    raise ValueError((mount, state))
                pair = {}
                for k, image in images.items():
                    file = f'{name}-{key}-{k}.bgra.gz'
                    raw = image.raw_data
                    (path/file).write_bytes(gzip.compress(raw, 1, mtime=0))
                    pair[k] = dict(frame=snap.frame, path=file, sha256=hashlib.sha256(raw).hexdigest())
                visible = bool(visible_surface(path, pair, truth['box'], camera, state, target))
                row = dict(target=name, distance=distance, frame=snap.frame, pair=pair, camera=mount,
                           bbox=target, actor=state, truth=truth, visible=visible)
                if sweep:
                    row.update(index=key, elapsed=snap.timestamp.elapsed_seconds, lateral=lateral)
                print(json.dumps(row, allow_nan=False), file=output, flush=True)
                print(name, distance, round(truth['range_m'], 2), visible, flush=True)
        actor.destroy()
        tick()



def run(a):
    import carla
    if subprocess.run(['pgrep', '-x', 'UE4Editor']).returncode != 1:
        raise RuntimeError('editor in use')
    for port in range(a.port, a.port+3):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', port))
    path = a.output.resolve()
    path.mkdir(exist_ok=False)
    settings = path/'CarlaSettings.ini'
    settings.write_text('[CARLA/Server]\nDisableRendering=True\n')
    with map_asset(a.source.resolve()/'Unreal/CarlaUE4/Content/Carla/Maps/OpenDrive', a.flat) as name:
        probe(a, path, settings, name, carla)


def probe(a, path, settings, name, carla):
    cmd = [str(a.engine.resolve()/'Engine/Binaries/Linux/UE4Editor'),
           str(a.source.resolve()/'Unreal/CarlaUE4/CarlaUE4.uproject'), '/Game/Carla/Maps/'+name,
           '-game', '-FixedSeed', '-RenderOffScreen', '-nosound', '-unattended', '-nosplash', '-carla-server',
           '-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False',
           '-ini:Engine:[CrashReportClient]:bAgreeToCrashUpload=False,[CrashReportClient]:bImplicitSend=False',
           '-quality-level=Low', f'-carla-rpc-port={a.port}', '-carla-settings='+str(settings),
           '-abslog='+str(path/'unreal.log')]
    if a.road_depth:
        cmd.append('-StrataM14RoadDepth')
    if a.extended:
        cmd.append('-ini:Game:[/Script/Carla.CarlaSettings]:LowStaticMeshMaxDrawDistance=18000.0')
    (path/'command.json').write_text(json.dumps(cmd))
    with (path/'server.log').open('x') as log:
        process = subprocess.Popen(cmd, start_new_session=True, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic()+180
            while process.poll() is None and time.monotonic() < deadline:
                time.sleep(1.)
                with socket.socket() as sock:
                    if sock.connect_ex(('127.0.0.1', a.port)) == 0:
                        break
            else:
                raise RuntimeError('UE4 startup')
            client = carla.Client('127.0.0.1', a.port)
            client.set_timeout(40.)
            with ExitStack() as stack:
                capture(client, path, carla, name, stack, sweep=a.sweep, mirrored=a.mirrored)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(60)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(30)
            (path/'exit.txt').write_text(str(process.returncode)+'\n')
    if process.returncode != 130:
        raise RuntimeError(process.returncode)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'source', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--port', type=int, default=2270)
    parser.add_argument('--road-depth', action='store_true', help='use the separately built procedural depth pass')
    parser.add_argument('--flat', action='store_true', help='test a separate OpenDriveMap asset on the isolated editor')
    parser.add_argument('--extended', action='store_true')
    parser.add_argument('--sweep', action='store_true', help='move cameras 16.67 m/s, sample every 100 ms')
    parser.add_argument('--mirrored', action='store_true', help='offset the car and put the pedestrian on the other side')
    args = parser.parse_args()
    if args.road_depth and not args.flat:
        parser.error('--road-depth needs --flat')
    if args.mirrored and not args.sweep:
        parser.error('--mirrored needs --sweep')
    run(args)
