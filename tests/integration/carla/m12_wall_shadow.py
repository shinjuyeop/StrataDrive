"""Read-only camera consumer for the wall fixture. The native Plant owns ticks and actuation."""

import hashlib
import itertools
import json
import os
import sqlite3
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from pathlib import Path
from queue import Queue, Empty, Full
import threading
import time
from types import SimpleNamespace

import numpy as np

from m12_1b_transport import CameraScheduler, PendingCameraPair, ThreadTiming, send_pairs
from m12_metric_capture import simulation_ns
from shadow_camera_input import metric_scene_available, observe


def camera_tick_seconds(period_frames):
    # UE subtracts the overrun from the next interval and defers equality.
    # A 1 us bias advances a frame after about 10,000 exposures. At 100 ns
    # the accumulated lead stays below a 10 ms step over the 30 min run.
    return f"{period_frames * .01 - .0000001:.7f}"


def prepare_route_cameras(world, carla, route):
    """Populate the simulator's render caches before spawning the ego or binding a run."""
    if (route.get("schema") != "m13-endurance-v1" or not route["points"] or
            not world.get_settings().synchronous_mode or world.get_actors().filter("vehicle.*")):
        raise ValueError("route preparation requires an empty synchronous endurance world")

    def pose(point):
        base = carla.Transform(carla.Location(x=point["x"], y=point["y"], z=point["z"]),
                               carla.Rotation(yaw=point["yaw"], pitch=point["pitch"]))
        rear_x, rear_y, _ = route["rear_axle_actor_m"]
        position = base.transform(carla.Location(x=1.6-rear_x, y=-rear_y, z=1.7))
        return carla.Transform(position, carla.Rotation(yaw=point["yaw"], pitch=point["pitch"]-5))

    actors = {}
    seen = {"rgb": set(), "depth": set()}
    frames = []
    started = time.monotonic_ns()
    with ExitStack() as stack:
        for kind, received in seen.items():
            blueprint = world.get_blueprint_library().find("sensor.camera." + kind)
            for key, value in dict(image_size_x="960", image_size_y="576", fov="90", sensor_tick="0.0").items():
                blueprint.set_attribute(key, value)
            sensor = world.spawn_actor(blueprint, pose(route["points"][0]))
            stack.callback(sensor.destroy)
            # Separate actors and callbacks. Never enqueue pixels, run inference
            # or send any sample to the active localization or planning paths.
            sensor.listen(lambda image, received=received: received.add(image.frame))
            stack.callback(sensor.stop)
            actors[kind] = sensor
        sensors = {kind: sensor.id for kind, sensor in actors.items()}
        for point in route["points"]:
            transform = pose(point)
            for camera in actors.values():
                camera.set_transform(transform)
            frames.append(world.tick())
            # Pace passive readback only. No session, control clock or vehicle exists yet.
            time.sleep(.055 if len(frames) > 1 else .25)
        for _ in range(3):
            world.tick()
            time.sleep(.1)
    end_frame = world.tick()
    if any(actor.id in sensors.values() for actor in world.get_actors()):
        raise RuntimeError("route preparation camera still active")
    return dict(sensor_ids=sensors, points=len(frames), first=frames[0], last=frames[-1],
                cleared=end_frame, pairs=len(seen["rgb"].intersection(seen["depth"], frames)),
                elapsed_ns=time.monotonic_ns()-started)


def camera_pixels(image):
    raw = bytes(image.raw_data)
    if len(raw) != 960 * 576 * 4:
        raise ValueError("shadow camera layout")
    return raw


def camera_pair(rgb, depth, pool=None):
    """Hash the immutable RGB exposure while acquiring and hashing Depth."""
    color = camera_pixels(rgb)
    pending = pool.submit(hashlib.sha256, color) if pool else None
    distance = camera_pixels(depth)
    depth_sha = hashlib.sha256(distance).digest()
    rgb_sha = (pending.result() if pending else hashlib.sha256(color)).digest()
    return [(color, rgb_sha), (distance, depth_sha)]


class PairQueue(Queue):
    high_water = 0

    def _put(self, item):
        super()._put(item)
        if item is not None:
            self.high_water = max(self.high_water, self._qsize())


def save_pairs(folder, pairs):
    if not pairs:
        return
    folder.mkdir()
    for frame, pair in pairs:
        if len(pair) != 2:
            raise ValueError("incomplete retained camera pair")
        for kind, (raw, digest) in zip(("rgb", "depth"), pair):
            if hashlib.sha256(raw).digest() != digest:
                raise ValueError("retained camera pair changed")
            (folder / f"{frame}-{kind}.bgra").write_bytes(raw)


class ReplacementEvidence:
    """Freeze the first late Host ACK and its predecessor for offline replay."""

    def __init__(self):
        self.previous = None
        self.pairs = ()

    def observe(self, row, pair, ack):
        if self.pairs:
            return
        item = (row["frame"], pair)
        if self.previous and ack >= self.previous[0] + 200_000_000:
            # The Host ACK is only a retention trigger. NX admission and the
            # original scene lifetime must be compared on the NX clock.
            self.pairs = (self.previous[1], item)
            self.previous = None
            return
        capture = row.get("physics_acquired_end_ns")
        self.previous = (capture, item) if capture and row.get("planner_scene_available") else None

    def save(self, output):
        save_pairs(output / "replacement-pairs", self.pairs)


class SlowPairEvidence:
    """Keep only the longest capture-to-ACK intervals, including non-detections."""

    def __init__(self, limit):
        if type(limit) is not int or not 0 <= limit <= 4:
            raise ValueError("retain_slowest_pairs must be an integer in 0..4")
        self.limit = limit
        self.items = []

    def observe(self, row, pair, ack):
        capture = row.get("physics_acquired_end_ns")
        if not self.limit or not capture:
            return
        elapsed = ack - capture
        if len(self.items) == self.limit and elapsed <= self.items[-1][0]:
            return
        self.items.append((elapsed, row["frame"], pair))
        self.items.sort(key=lambda item: -item[0])
        del self.items[self.limit:]

    def save(self, output):
        save_pairs(output / "slowest-pairs", [(n, pair) for _, n, pair in self.items])


class DetectionEvidence:
    """Keep a bounded tail of matched exposures. Write only after camera transport stops."""

    def __init__(self, limit):
        if type(limit) is not int or not 0 <= limit <= 16:
            raise ValueError("retain_detection_pairs must be an integer in 0..16")
        self.pairs = deque(maxlen=limit)
        self.previous = None
        self.following = 0

    def observe(self, reply, pair):
        if not self.pairs.maxlen:
            return
        item = (reply["frame"], pair)
        if reply["detections"]:
            if self.previous and (not self.pairs or self.pairs[-1][0] != self.previous[0]):
                self.pairs.append(self.previous)
            self.following = 3
        if self.following:
            self.pairs.append(item)
            self.following -= 1
        self.previous = item

    def save(self, output):
        save_pairs(output / "detection-pairs", self.pairs)


class WallShadow:
    def __init__(self, output, config):
        self.output, self.config = output, config
        self.period_frames = config.get("period_frames", 10)
        active = os.environ.get("STRATADRIVE_M13_WALL_ACTIVE")
        # The six-tick trial needs overlap with the preceding camera reply.
        # Keep the same bounded queue and account for every missing pair.
        pipelined = (self.period_frames == 6 and active == "learned" and config.get("mode") == "infer"
                     and config.get("parallel_compression") is True and config.get("prepare_next_pair") is True)
        if type(self.period_frames) is not int or (self.period_frames != 10 and not (
            (pipelined or self.period_frames in (7, 8, 9)) and config.get("live_planner") and config.get("nx_metric")
            and active in ("classical", "learned")
        )):
            raise ValueError("unsupported camera acquisition period")
        budget = config["frames"]
        if (budget != "run" and (type(budget) is not int or not 1 <= budget <= 128)) or config["mode"] not in ("capture", "infer"):
            raise ValueError("invalid shadow frame budget or mode")
        self.limit = None if budget == "run" else budget
        self.retain_limit = config.get("retain_limit_pairs", self.limit) if config.get("retain_pairs") else 0
        self.detection_evidence = DetectionEvidence(config.get("retain_detection_pairs", 0))
        self.slowest = SlowPairEvidence(config.get("retain_slowest_pairs", 0))
        if type(self.retain_limit) is not int or not 0 <= self.retain_limit <= 128:
            raise ValueError("continuous raw retention requires a finite retain_limit_pairs (0..128)")
        self.sensors, self.targets, self.vertices = {}, [], {}
        self.pending, self.counts, self.errors = (
            {},
            dict(rgb=0, depth=0, paired=0, incomplete=0, queue_full=0, queue_high_water=0),
            [],
        )
        self.lock, self.queue = threading.Lock(), PairQueue(2)
        self.last_pair = None
        self.identity = None
        self.worker = None
        self.metric = None
        self.ticks = {}
        self.world = self.tick_callback = None

    def attach(self, world, ego, carla, spawn, route=None):
        self.ego = ego.id
        self.world = world
        if self.config.get("nx_metric"):
            from m12_metric_capture import MetricSensors
            if not route or self.config["mode"] != "infer":
                raise ValueError("NX metric shadow requires a registered route and inference")
            self.metric = MetricSensors(world, ego, spawn, route, self.output)

        def tick(snapshot):
            stamp = time.monotonic_ns()
            with self.lock:
                self.ticks[snapshot.frame] = (
                    simulation_ns(snapshot.timestamp.elapsed_seconds),
                    stamp,
                    snapshot,
                )
                if len(self.ticks) > 128:
                    del self.ticks[min(self.ticks)]

        self.tick_callback = world.on_tick(tick)
        bp = world.get_blueprint_library()
        if self.config.get("quality_fixture"):
            road = world.get_map()
            for name, forward, side in [("near", 16, -3.8), ("far", 29, 3.8)]:
                # Place evaluation actors on road height at their own location.
                # Spawn clear of the surface, then freeze them at the evaluated pose.
                loc = spawn.transform(carla.Location(x=forward, y=side))
                wp = road.get_waypoint(loc)
                if wp is None:
                    raise RuntimeError("no roadway for " + name)
                loc.z = wp.transform.location.z + 0.2
                pose = carla.Transform(loc, wp.transform.rotation)
                staging = carla.Transform(
                    carla.Location(x=loc.x, y=loc.y, z=loc.z + 5), pose.rotation
                )
                target = world.spawn_actor(bp.find("vehicle.audi.a2"), staging)
                self.targets.append(target)
                target.set_simulate_physics(False)
                target.set_transform(pose)
                self.vertices[name] = (
                    target.id,
                    np.array(
                        [
                            [v.x, v.y, v.z, 1]
                            for v in target.bounding_box.get_world_vertices(
                                carla.Transform()
                            )
                        ]
                    ),
                )
        mount = carla.Transform(carla.Location(x=1.6, z=1.7), carla.Rotation(pitch=-5))
        sensor_tick = camera_tick_seconds(self.period_frames)
        for kind in ("rgb", "depth"):
            camera = bp.find("sensor.camera." + kind)
            for key, value in dict(
                image_size_x="960", image_size_y="576", fov="90", sensor_tick=sensor_tick
            ).items():
                camera.set_attribute(key, value)
            sensor = world.spawn_actor(camera, mount, attach_to=ego)
            self.sensors[kind] = sensor
            sensor.listen(lambda image, kind=kind: self.receive(kind, image))

    def bind(self, session, run):
        self.identity = dict(
            session=session,
            run=run,
            ego=self.ego,
            rgb_sensor=self.sensors["rgb"].id,
            depth_sensor=self.sensors["depth"].id,
        )
        if self.config.get("live_planner"):
            self.metric.stream_poses(self.identity, self.config)
        self.worker = threading.Thread(target=self.collect, name="wall-shadow")
        self.worker.start()

    def receive(self, kind, image):
        stamp = time.monotonic_ns()
        with self.lock:
            if self.identity is None or (self.limit is not None and self.counts["paired"] >= self.limit):
                return
            self.counts[kind] += 1
            frame = image.frame
            sides = self.pending.setdefault(frame, {})
            if kind in sides:
                self.errors.append("duplicate " + kind)
                return
            sides[kind] = (image, stamp)
            if len(sides) == 2:
                del self.pending[frame]
                try:
                    self.queue.put_nowait(sides)
                    self.last_pair = frame
                    self.counts["paired"] += 1
                    self.counts["queue_high_water"] = self.queue.high_water
                except Full:
                    self.counts["queue_full"] += 1
            while len(self.pending) > 4:
                del self.pending[min(self.pending)]
                self.counts["incomplete"] += 1

    def truth(self, image, snapshot):
        # Evaluation-only parked actors. Projection uses the exposure's sensor transform.
        labels = {}
        view = np.array(image.transform.get_inverse_matrix())
        if snapshot is None:
            return None
        for name, (actor_id, local) in self.vertices.items():
            state = snapshot.find(actor_id)
            if state is None:
                return None
            vertices = local @ np.array(state.get_transform().get_matrix()).T
            optical = vertices @ view.T
            x, y, z = optical[:, :3].T
            if min(x) <= 0:
                continue
            u, v = (
                image.width / 2 * (1 + y / x),
                image.height / 2 - image.width / 2 * z / x,
            )
            if (
                min(u) < 0
                or max(u) > image.width
                or min(v) < 0
                or max(v) > image.height
            ):
                continue
            labels[name] = dict(
                box_px=[float(min(u)), float(min(v)), float(max(u)), float(max(v))],
                nearest_axial_m=float(min(x)),
                class_id=2,
            )
        return labels

    def collect(self):
        meta = {}
        timing = os.environ.get("STRATADRIVE_M13_CAMERA_TIMING") == "1"
        replacement = ReplacementEvidence() if timing else None

        ahead = threading.Event() if self.config.get("prepare_next_pair", False) else None

        def take():
            if ahead is None:
                return self.queue.get()
            while not ahead.is_set():
                try:
                    return self.queue.get(timeout=.1)
                except Empty:
                    continue
            return None

        def pairs():
            previous = -1
            sent = 0
            for sides in iter(take, None):
                if timing:
                    preparation = ThreadTiming(host_scheduler)
                rgb, rwall = sides["rgb"]
                depth, dwall = sides["depth"]

                def identity(image):
                    return (
                        image.frame,
                        image.timestamp,
                        image.width,
                        image.height,
                        image.fov,
                        str(image.transform),
                    )

                if identity(rgb) != identity(depth) or rgb.frame <= previous:
                    raise ValueError("unmatched or reordered shadow exposure")
                previous = rgb.frame
                source = simulation_ns(rgb.timestamp)
                if overlap:
                    pixels = (camera_pixels(rgb), camera_pixels(depth))
                else:
                    data = camera_pair(rgb, depth, hash_pool)
                with self.lock:
                    tick = self.ticks.get(rgb.frame)
                meta.clear()
                meta.update(
                    self.identity,
                    frame=rgb.frame,
                    source_ns=source,
                    width=rgb.width,
                    height=rgb.height,
                    fov_deg=rgb.fov,
                    tick_observed_ns=tick[1] if tick and tick[0] == source else None,
                    first_callback_ns=min(rwall, dwall),
                    pair_callback_ns=max(rwall, dwall),
                )
                if timing:
                    meta["host_preparation"] = preparation.finish()

                def record(pair):
                    row = dict(**meta, rgb_sha256=pair[0][1].hex(), depth_sha256=pair[1][1].hex(),
                               gt=self.truth(rgb, tick[2] if tick and tick[0] == source else None))
                    evidence.write(json.dumps(row) + "\n")

                if overlap:
                    data = PendingCameraPair(pixels, hash_pool, record, timing=timing, scheduler=host_scheduler)
                else:
                    record(data)
                yield "native-live", rgb.frame, source, data, None
                if sent < self.retain_limit:
                    originals = pixels if overlap else (data[0][0], data[1][0])
                    for kind, raw in zip(("rgb", "depth"), originals):
                        (self.output / f"{rgb.frame}-{kind}.bgra").write_bytes(raw)
                sent += 1
                if self.limit is not None and sent >= self.limit:
                    return

        try:
            with (
                ExitStack() as stack,
                (self.output / "shadow-pairs.jsonl").open("x") as evidence,
                (self.output / "shadow-observations.jsonl").open("x") as sink,
            ):
                host_scheduler = None
                if os.environ.get("STRATADRIVE_M13_HOST_CAMERA_SCHEDSTAT") == "1":
                    if not timing:
                        raise ValueError("Host camera scheduler probe requires camera timing")
                    host_scheduler = CameraScheduler(stack)
                hash_pool = None
                overlap = os.environ.get("STRATADRIVE_M13_OVERLAP_CAMERA_HASH") == "1"
                if overlap and not (ahead and self.config["mode"] == "infer" and
                                    self.config.get("parallel_hash") and self.config.get("parallel_compression")):
                    raise ValueError("camera hash overlap requires parallel compression and hash read-ahead")
                if self.config.get("parallel_hash", False):
                    hash_pool = stack.enter_context(ThreadPoolExecutor(max_workers=2 if overlap else 1))
                pair_iter = pairs()
                first = next(pair_iter, None)
                if first is None:
                    raise ValueError("no matched RGB/depth frames")
                stream = itertools.chain((first,), pair_iter)
                if self.config["mode"] == "infer":
                    cfg = self.config
                    args = SimpleNamespace(
                        width=960,
                        height=576,
                        mode=2,
                        live_planner=cfg.get("live_planner", False),
                        active_metric=os.environ.get("STRATADRIVE_M13_WALL_ACTIVE", "") in ("classical", "learned"),
                        parallel_compression=cfg.get("parallel_compression", False),
                        camera_timing=timing,
                        host_scheduler=host_scheduler,
                        bind=cfg["bind"],
                        target=cfg["target"],
                        port=cfg["port"],
                        library=Path(cfg["library"]),
                        output=self.output / "shadow-transport.json",
                    )
                    db = stack.enter_context(
                        closing(
                            sqlite3.connect(
                                (self.output / "native-ev.sqlite").resolve().as_uri()
                                + "?mode=ro",
                                uri=True,
                                timeout=0,
                            )
                        )
                    )

                    # The next exposure may be prepared during this ACK. Its
                    # metadata must never be paired with this frame's pixels.
                    submitted = {}

                    def consume(reply, pair, ack):
                        current = submitted if ahead is not None else meta
                        if (current["frame"], current["source_ns"]) != (reply["frame"], reply["source_ns"]):
                            raise ValueError("camera reply metadata mismatch")
                        if (reply.get("rgb_sha256"), reply.get("depth_sha256")) != (
                            pair[0][1].hex(),
                            pair[1][1].hex(),
                        ):
                            raise ValueError(
                                "inference ACK does not identify the submitted images"
                            )

                        if not (self.metric and self.metric.live_receipts):
                            try:
                                receipt = db.execute(
                                    "SELECT r.acquired_end FROM receipt r, session s "
                                    "WHERE r.frame=? AND abs(r.end-?)<=1 AND s.run=? AND s.session=? AND s.actor=?",
                                    (current["frame"], current["source_ns"], current["run"], current["session"], current["ego"]),
                                ).fetchone()
                            except sqlite3.OperationalError as error:
                                if "locked" not in str(error):
                                    raise
                                receipt = None
                            current["physics_acquired_end_ns"] = receipt[0] if receipt else None
                        row = observe(
                            reply, pair[1][0], current, 100_000_000, cfg["model_sha256"]
                        )
                        if "nx_metric" in reply:
                            scene = reply["nx_metric"]
                            row["planner_scene_available"] = metric_scene_available(row, scene)
                            row["nx_metric_admitted"] = row["fresh"] and row["planner_scene_available"]
                            row["nx_metric_reason"] = scene.get("reason", scene.get("unavailable"))
                        sink.write(
                            json.dumps(dict(**row, ack_ns=ack), allow_nan=False) + "\n"
                        )

                        self.detection_evidence.observe(reply, pair)
                        self.slowest.observe(row, pair, ack)
                        if replacement:
                            replacement.observe(row, pair, ack)
                        return bool(row.get("planner_scene_available"))

                    def barrier():
                        physical = self.metric.barrier(db, meta)
                        if self.metric.live_receipts:
                            meta["physics_acquired_end_ns"] = physical["acquired"]
                        if ahead is not None:
                            submitted.clear()
                            submitted.update(meta)
                        return physical

                    try:
                        send_pairs(args, stream, consume, metric_barrier=barrier if self.metric else None,
                                   prefetch_stop=ahead)
                    finally:
                        self.detection_evidence.save(self.output)
                        self.slowest.save(self.output)
                        if replacement:
                            replacement.save(self.output)
                else:
                    for _ in stream:
                        pass
        except Exception as error:
            self.errors.append(str(error))

    def finish(self, final_frame):
        deadline = time.monotonic() + .2
        while self.limit is None and time.monotonic() < deadline:
            with self.lock:
                if self.last_pair is not None and 0 <= final_frame-self.last_pair < self.period_frames:
                    break
            time.sleep(.002)
        self.stop()

    def stop(self):
        if self.tick_callback is not None:
            try:
                self.world.remove_on_tick(self.tick_callback)
            except RuntimeError as error:
                self.errors.append(f"tick detach: {error}")
        for sensor in self.sensors.values():
            try:
                if sensor.is_alive:
                    sensor.stop()
            except RuntimeError as error:
                self.errors.append(f"sensor stop: {error}")
        if self.worker:
            while self.worker.is_alive():
                try:
                    self.queue.put(None, timeout=0.1)
                    break
                except Full:
                    continue
            self.worker.join()

    def destroy(self):
        if self.metric:
            self.metric.close()
        for actor in [*self.sensors.values(), *self.targets]:
            try:
                if actor.is_alive and not actor.destroy():
                    self.errors.append(f"could not destroy actor {actor.id}")
            except RuntimeError as error:
                self.errors.append(f"actor cleanup: {error}")

    def snapshot(self):
        return dict(
            identity=self.identity,
            config=self.config,
            counts=self.counts,
            unmatched=len(self.pending),
            errors=self.errors,
            authority="shadow",
            gt_control_use=False,
            localization_buffer_evictions=self.metric.overflows if self.metric else None,
        )
