"""Capture native CARLA camera pairs and compare metric geometry across resolutions."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import math
from pathlib import Path
from queue import Empty, Queue
import time
from types import SimpleNamespace

import numpy as np


def metric(raw, width, height):
    bgra = np.frombuffer(raw, np.uint8).reshape(height, width, 4).astype(np.uint32)
    return (bgra[..., 2] + 256 * bgra[..., 1] + 65536 * bgra[..., 0]) * (1000.0 / 16777215)


def geometry(depth, world, carla, targets):
    w, h = depth.width, depth.height
    f = w / (2 * math.tan(math.radians(depth.fov) / 2))
    position = depth.transform.location
    meters = metric(depth.raw_data, w, h)
    hits = []
    for v in (0.64, 0.72, 0.79, 0.86):
        for u in (0.35, 0.45, 0.55, 0.65):
            x, y = int(w * u), int(h * v)
            ray_y, ray_z = (x + 0.5 - w / 2) / f, (h / 2 - y - 0.5) / f
            end = depth.transform.transform(carla.Location(x=50, y=50 * ray_y, z=50 * ray_z))
            roads = [hit.location for hit in world.cast_ray(position, end)
                     if str(hit.label).split('.')[-1] in ('Roads', 'RoadLines')]
            if not roads:
                continue
            road = roads[0]
            actual = depth.transform.transform(carla.Location(
                x=meters[y, x], y=meters[y, x] * ray_y, z=meters[y, x] * ray_z))
            hits.append(dict(pixel=[x, y], depth_m=meters[y, x],
                             ray_distance_m=position.distance(road),
                             xyz_error_m=actual.distance(road)))
    objects = []
    for actor in targets:
        inverse = np.asarray(depth.transform.get_inverse_matrix())
        center = actor.get_transform().transform(actor.bounding_box.location)
        forward, lateral, up, _ = inverse @ np.array([center.x, center.y, center.z, 1])
        if forward <= 0:
            raise ValueError('fixture behind camera')
        x, y = int(w / 2 + f * lateral / forward), int(h / 2 - f * up / forward)
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError('fixture outside camera')
        ray_y, ray_z = (x + .5 - w / 2) / f, (h / 2 - y - .5) / f
        endpoint = depth.transform.transform(carla.Location(x=50, y=50 * ray_y, z=50 * ray_z))
        actual = depth.transform.transform(carla.Location(
            x=meters[y, x], y=meters[y, x] * ray_y, z=meters[y, x] * ray_z))
        labels = {'vehicle': 'Vehicles', 'walker': 'Pedestrians'}
        label = labels[actor.type_id.split('.')[0]]
        hit = next((hit for hit in world.cast_ray(position, endpoint)
                    if str(hit.label).split('.')[-1] == label), None)
        objects.append(dict(blueprint=actor.type_id, pixel=[x, y], depth_m=meters[y, x],
                            xyz_error_m=actual.distance(hit.location) if hit is not None else None))
    return dict(fov=depth.fov, K=[[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]],
                roads=hits, objects=objects, transform=str(depth.transform)), meters


def depth_edge_witness(native, reference):
    h, w = native.shape
    rh, rw = reference.shape
    x = np.minimum(((np.arange(w) + .5) * rw / w).astype(int), rw - 2)
    y = np.minimum(((np.arange(h) + .5) * rh / h).astype(int), rh - 2)
    local = np.stack([reference[np.ix_(y + dy, x + dx)] for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
    minimum, maximum = local.min(axis=0), local.max(axis=0)
    finite = (native < 999) & (minimum > .1) & (maximum < 999)
    stable = finite & (maximum - minimum <= 0.25)
    edges = finite & (maximum - minimum > 2)
    agreement = np.min(abs(local - native), axis=0)
    return dict(stable_pixels=int(stable.sum()), stable_p95_m=float(np.percentile(agreement[stable], 95)),
                edge_pixels=int(edges.sum()), edge_p95_neighbor_error_m=(
                    float(np.percentile(agreement[edges], 95)) if edges.any() else None),
                edge_within_0_25m=int((edges & (agreement <= .25)).sum()))


def write_pair(root, names, images, capture_wall_ns):
    source = round(images['rgb'].timestamp * 1e9)
    row = dict(host_callback_wall_ns=capture_wall_ns)
    for kind in names:
        image = images[kind]
        raw = image.raw_data
        name = f'{image.frame}-{kind}.bgra.gz'
        with gzip.open(root / name, 'xb', compresslevel=1) as stream:
            stream.write(raw)
        row[kind] = dict(path=name, frame=image.frame, source_ns=source,
                         width=image.width, height=image.height, sha256=hashlib.sha256(raw).hexdigest())
    with (root / 'metric-pairs.jsonl').open('a') as stream:
        stream.write(json.dumps(row) + '\n')


def capture(args, carla):
    client = carla.Client('127.0.0.1', args.port)
    client.set_timeout(10)
    deadline = time.monotonic() + args.wait
    while True:
        try:
            world = client.get_world()
            break
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)
    blueprint = world.get_blueprint_library()
    initial = world.get_settings()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = 0.05
    settings.no_rendering_mode = False
    points = world.get_map().get_spawn_points()
    spawn = points[args.spawn]
    names = ('rgb', 'depth')
    args.output.mkdir()
    if args.transport and len(args.resolutions) != 1:
        raise ValueError('live transport requires a single camera pair')
    outbound = Queue()
    def pairs():
        while (row := outbound.get()) is not None:
            yield row

    actors, targets = [], []
    rows = defaultdict(dict)
    captured = defaultdict(list)
    warmup = defaultdict(int)
    witnesses = {}
    first_depth = {}
    queue = Queue(maxsize=128)
    ticks = {}
    transport_pool = ThreadPoolExecutor(max_workers=1)
    future = None
    if args.transport:
        from m12_1b_transport import send_pairs

        library, bind, target, port, mode = args.transport
        w, h = args.resolutions[0]
        settings_for_send = SimpleNamespace(library=Path(library), width=w, height=h, bind=bind,
                                           target=target, port=int(port), mode=int(mode),
                                           output=args.output / 'live-transport.json')
        future = transport_pool.submit(send_pairs, settings_for_send, pairs())
    next_tick = time.monotonic()
    try:
        world.apply_settings(settings)
        mount = carla.Transform(carla.Location(x=spawn.location.x, y=spawn.location.y,
                                                z=spawn.location.z + 1.45),
                                carla.Rotation(yaw=spawn.rotation.yaw))
        if args.reference_mount:
            reference = json.loads(args.reference_mount.read_text())
            loc = spawn.transform(carla.Location(x=reference['camera_actor_x_m'],
                                                 z=reference['camera_actor_z_m']))
            mount = carla.Transform(loc, carla.Rotation(yaw=spawn.rotation.yaw,
                                                       pitch=reference['camera_pitch_deg']))
        if args.fixtures:
            for model, distance, offset in (('vehicle.audi.a2', 18, 0.3),
                                            ('walker.pedestrian.0001', 11, -2.0)):
                loc = spawn.transform(carla.Location(x=distance, y=offset, z=.25))
                target = world.spawn_actor(blueprint.find(model), carla.Transform(loc, spawn.rotation))
                targets.append(target)
                target.set_simulate_physics(False)
        for w, h in args.resolutions:
            root = args.output / str(w)
            root.mkdir()
            for kind in names:
                template = blueprint.find('sensor.camera.' + kind)
                for key, value in dict(image_size_x=w, image_size_y=h, fov=90, sensor_tick=0.1).items():
                    template.set_attribute(key, str(value))
                actor = world.spawn_actor(template, mount)
                actors.append(actor)
                actor.listen(lambda image, width=w, label=kind: queue.put_nowait(
                    (width, label, image, time.monotonic_ns())))
        for _ in range((args.frames + args.warmup) * 4 + 30):
            if future:
                time.sleep(max(0, next_tick - time.monotonic()))
                next_tick += settings.fixed_delta_seconds
            issued = time.monotonic_ns()
            ticks[world.tick(10)] = issued
            while True:
                try:
                    remaining = max(0.0, next_tick - time.monotonic()) if future else .05
                    w, kind, image, wall = queue.get(timeout=remaining)
                except Empty:
                    break
                if len(captured[w]) == args.frames:
                    continue
                key = w, image.frame
                rows[key][kind] = (image, wall)
                if set(rows[key]) == set(names):
                    pair = rows.pop(key)
                    images = {name: item[0] for name, item in pair.items()}
                    if warmup[w] < args.warmup:
                        warmup[w] += 1
                        continue
                    rgb, depth = images['rgb'], images['depth']
                    if (rgb.frame, rgb.timestamp, rgb.width, rgb.height, rgb.fov, str(rgb.transform)) != (
                            depth.frame, depth.timestamp, depth.width, depth.height, depth.fov, str(depth.transform)):
                        raise ValueError('RGB/Depth geometry or source mismatch')
                    callback_ns = max(item[1] for item in pair.values())
                    if future:
                        if future.done():
                            future.result()
                        pixels = [bytes(image.raw_data) for image in (rgb, depth)]
                        payload = [(raw, hashlib.sha256(raw).digest()) for raw in pixels]
                        outbound.put(('native-live', rgb.frame, round(rgb.timestamp * 1e9),
                                      payload, (ticks[rgb.frame], callback_ns)))
                    else:
                        write_pair(args.output / str(w), names, images, callback_ns)
                    if w not in witnesses:
                        witnesses[w], first_depth[w] = geometry(depth, world, carla, targets)
                    captured[w].append(round(image.timestamp * 1e9))
            if all(len(captured[w]) == args.frames for w, _ in args.resolutions):
                break
    finally:
        for actor in reversed(actors):
            actor.stop()
            actor.destroy()
        for target in reversed(targets):
            target.destroy()
        world.apply_settings(initial)
        if future:
            outbound.put(None)
        transport_pool.shutdown(wait=True)
    if future:
        future.result()
    for w, _ in args.resolutions:
        if len(captured[w]) != args.frames or any(abs(b - a - 100_000_000) > 100
                                                 for a, b in zip(captured[w], captured[w][1:])):
            raise ValueError(f'native pair count or cadence mismatch at {w}: {captured[w]}')
        witnesses[w]['timestamps_ns'] = captured[w]
        if w != 2560 and 2560 in first_depth:
            witnesses[w]['edges'] = depth_edge_witness(first_depth[w], first_depth[2560])
        print(w, len(captured[w]), witnesses[w]['K'], flush=True)
    (args.output / 'geometry.json').write_text(json.dumps(witnesses, indent=2) + '\n')


def main():
    import carla

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--frames', type=int, default=12)
    parser.add_argument('--warmup', type=int, default=4)
    parser.add_argument('--spawn', type=int, default=0)
    parser.add_argument('--fixtures', action='store_true')
    parser.add_argument('--reference-mount', type=Path)
    parser.add_argument('--wait', type=int, default=300)
    parser.add_argument('--transport', nargs=5, metavar=('LIBRARY', 'BIND', 'TARGET', 'PORT', 'MODE'))
    parser.add_argument('--resolutions', nargs='+', default=['2560x1536', '1600x960', '1280x768', '960x576'])
    args = parser.parse_args()
    args.resolutions = [tuple(map(int, pair.split('x'))) for pair in args.resolutions]
    capture(args, carla)


if __name__ == '__main__':
    main()
