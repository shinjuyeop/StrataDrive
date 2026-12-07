"""Bind the M11 GNSS/IMU and original wall wheel receipts to a read-only metric barrier."""

import json
import math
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
            if len(bucket) > 512:
                del bucket[min(bucket)]
                self.overflows += 1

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
            latest = db.execute(
                "SELECT MAX(r.end) FROM receipt r,session s WHERE s.run=? AND s.session=? AND s.actor=?",
                owner,
            ).fetchone()[0]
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
