"""Bind the M11 GNSS/IMU and original wall wheel receipts to a read-only metric barrier."""

import json
import math
import socket
import threading
import sqlite3
import struct
import time
from pathlib import Path

from m11_localization import LocalizationSensors

CLOCK = 0x4D31314C4F434149


class MetricSensors(LocalizationSensors):
    def __init__(self, world, ego, spawn, route, output):
        profile = json.loads(
            Path(__file__).with_name("m11-localization-v1.json").read_bytes()
        )
        self.yaw = math.remainder(-math.radians(spawn.rotation.yaw), 2 * math.pi)
        self.lever = profile["gnss"]["rear_lever_x_m"]
        self.world_id = world.id
        self.last = 0
        self.overflows = 0
        self.live_samples = None
        self.live_stop = threading.Event()
        self.live_worker = None
        settings = dict(profile=profile, seed=11, initial_yaw_rad=self.yaw)
        super().__init__(
            world, ego, settings, route["rear_axle_actor_m"], route["points"][0], output
        )

    def receive(self, kind, sample):
        source = round(sample.timestamp * 1e9)
        if kind == "imu":
            value = [sample.accelerometer.x, -sample.gyroscope.z]
        else:
            pos = self.map.geolocation_to_transform(
                self.carla.GeoLocation(
                    sample.latitude, sample.longitude, sample.altitude
                )
            )
            value = [pos.x, -pos.y]
        with self.condition:
            bucket = self.queue[kind]
            if sample.frame in bucket:
                self.error = "duplicate localization sample"
            bucket[sample.frame] = (source, value)
            if self.live_samples is not None:
                samples = self.live_samples[kind]
                samples[sample.frame] = (source, value)
                if len(samples) > 128:
                    del samples[next(iter(samples))]
            if len(bucket) > 512:
                del bucket[min(bucket)]
                self.overflows += 1

    def stream_poses(self, identity, config):
        """Send original wheel receipts and sensor samples independently of RGB inference."""
        self.live_samples = {"imu": {}, "gnss": {}}

        def send():
            db = None
            last = 0
            recent = []
            try:
                uri = (self.output / "native-ev.sqlite").resolve().as_uri() + "?mode=ro"
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.bind((config["bind"], 0))
                    sock.setblocking(False)
                    while not self.live_stop.wait(0.003):
                        if not (self.output / "native-ev.sqlite").exists():
                            continue
                        if db is None:
                            db = sqlite3.connect(uri, uri=True, timeout=0)
                        try:
                            rows = list(
                                db.execute(
                                    "SELECT frame,end,omega,acquired_end FROM receipt,session "
                                    "WHERE run=? AND session=? AND actor=? AND frame>? ORDER BY frame LIMIT 32",
                                    (
                                        identity["run"],
                                        identity["session"],
                                        identity["ego"],
                                        last,
                                    ),
                                )
                            )
                        except sqlite3.OperationalError as exc:
                            if "locked" in str(exc) or "no such table" in str(exc):
                                continue
                            raise
                        if not rows:
                            continue
                        with self.condition:
                            for number, stamp, blob, acquired in rows:
                                imu, fix = (
                                    self.live_samples[k].get(number)
                                    for k in ("imu", "gnss")
                                )
                                if (
                                    not imu
                                    and time.monotonic_ns() - acquired < 5_000_000
                                ):
                                    break
                                left, right = struct.unpack("=4d", blob)[2:]
                                values = [
                                    v[1] if v and abs(v[0] - stamp) <= 1 else None
                                    for v in (imu, fix)
                                ]
                                recent.append(
                                    [number, stamp, *values, 0.355 * (left + right) / 2]
                                )
                                last = number
                        if recent:
                            recent = recent[-16:]
                            packet = dict(
                                identity,
                                episode=self.world_id,
                                yaw=self.yaw,
                                lever=self.lever,
                                clock=CLOCK,
                                callback=rows[0][3],
                                poses=recent,
                            )
                            try:
                                sock.sendto(
                                    json.dumps(packet, allow_nan=False).encode(),
                                    (config["target"], config["port"] + 1),
                                )
                            except BlockingIOError:
                                pass
            except Exception as exc:
                self.error = f"pose stream: {exc}"
            finally:
                if db is not None:
                    db.close()

        self.live_worker = threading.Thread(target=send, name="wall-pose-shadow")
        self.live_worker.start()

    def close(self):
        self.live_stop.set()
        if self.live_worker:
            self.live_worker.join()
        super().close()

    def barrier(self, db, capture):
        frame = capture["frame"]
        owner = capture["run"], capture["session"], capture["ego"]
        try:
            rows = list(
                db.execute(
                    "SELECT r.frame,r.end,r.omega,r.acquired_end FROM receipt r,session s "
                    "WHERE s.run=? AND s.session=? AND s.actor=? AND r.frame>? AND r.frame<=? "
                    "ORDER BY r.frame LIMIT 513",
                    (*owner, self.last, frame),
                )
            )
            # WallJournal commits receipts in frame order with contiguous physics time.
            latest_row = db.execute(
                "SELECT (SELECT end FROM receipt ORDER BY frame DESC LIMIT 1) "
                "FROM session WHERE run=? AND session=? AND actor=?",
                owner,
            ).fetchone()
            latest = latest_row[0] if latest_row else None
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            rows, latest = [], None
        poses = []
        with self.condition:
            if self.error:
                raise ValueError(self.error)
            for number, source, blob, acquired_end in rows:
                if self.last and number != self.last + 1:
                    raise ValueError("missing physical localization frame")
                self.last = number
                _, _, left, right = struct.unpack("=4d", blob)
                values = []
                for kind in ("imu", "gnss"):
                    sample = self.queue[kind].pop(number, None)
                    values.append(
                        sample[1] if sample and abs(sample[0] - source) <= 1 else None
                    )
                poses.append([number, source, *values, 0.355 * (left + right) / 2])
        acquired = rows[-1][3] if rows and rows[-1][0] == frame else None
        meta = {
            k: capture[k]
            for k in (
                "run",
                "session",
                "ego",
                "rgb_sensor",
                "depth_sensor",
                "frame",
                "source_ns",
            )
        }
        meta.update(
            episode=self.world_id,
            clock=CLOCK,
            yaw=self.yaw,
            lever=self.lever,
            poses=poses,
            state_source=latest,
            acquired=acquired,
            callback=capture["first_callback_ns"],
            host_barrier=time.monotonic_ns(),
        )
        self.log.write(json.dumps(meta, allow_nan=False) + "\n")
        return meta
