"""Bind the M11 GNSS/IMU and original wall wheel receipts to a read-only metric barrier."""

import csv
import ctypes
import gc
import json
import math
import os
import select
import socket
import threading
import sqlite3
import struct
import time
from pathlib import Path

from m11_localization import LocalizationSensors, configure_gnss_rate

CLOCK = 0x4D31314C4F434149
RECEIPT_INDEX = struct.Struct("<QQ")
POSE_PACKET = struct.Struct("=36sI6Q4d")


class PoseDatagram:
    """One sender's immutable observations. Always transmit the entire window."""

    def __init__(self):
        self.encoded = {}

    def encode(self, metadata, recent):
        if "poses" in metadata or not 1 <= len(recent) <= 16:
            raise ValueError("invalid pose window")
        # The sender only appends new samples and drops the oldest references.
        # Match by object identity, never by frame number across two packets.
        encoded = {}
        for row in recent:
            old = self.encoded.get(id(row))
            encoded[id(row)] = old if old is not None and old[0] is row else (
                row, json.dumps(row, allow_nan=False).encode())
        self.encoded = encoded
        prefix = json.dumps(metadata, allow_nan=False).encode()[:-1]
        observations = b", ".join(encoded[id(row)][1] for row in recent)
        return prefix + (b", " if metadata else b"") + b'"poses": [' + observations + b"]}"


class SettledPoseReader:
    """Single-owner Plant channel. Retry a prefix until its sensor callbacks arrive."""
    def __init__(self, channel, evidence):
        self.channel = channel
        self.evidence = evidence
        self.pending = []
        self.eof = False
        self.latest = None

    def read(self, identity, after):
        self.pending = [row for row in self.pending if row[0] > after]
        while not self.eof and len(self.pending) < 16:
            try:
                raw = self.channel.recv(POSE_PACKET.size + 1, socket.MSG_DONTWAIT)
            except BlockingIOError:
                break
            at = time.monotonic_ns()
            if not raw:
                self.eof = True
                break
            if len(raw) != POSE_PACKET.size:
                raise ValueError("invalid settled pose extent")
            run, version, session, actor, frame, end, acquired, published, *wheels = POSE_PACKET.unpack(raw)
            if version != 1 or (run.decode("ascii"), session, actor) != identity:
                raise ValueError("settled pose identity mismatch")
            if not (frame and end and 0 < acquired <= published <= at and all(map(math.isfinite, wheels))):
                raise ValueError("invalid settled pose values")
            if self.latest is not None:
                last, source, wall = self.latest
                if frame != last + 1 or end <= source or acquired <= wall:
                    raise ValueError("settled pose gap or regression")
            self.latest = frame, end, acquired
            self.evidence.extend(raw)
            self.evidence.extend(struct.pack("=Q", at))
            self.pending.append((frame, end, raw[-32:], acquired))
        return self.pending


def receipt_row(receipt, identity, frame):
    if ((receipt["run"], int(receipt["session"]), int(receipt["actor"])) != identity or
            int(receipt["frame"]) != frame or not receipt["interval_work_valid"]):
        raise ValueError("live physical receipt identity")
    omega = [wheel["solver_omega_rad_s"] for wheel in receipt["physics"]["wheels"]]
    if len(omega) != 4 or not all(map(math.isfinite, omega)):
        raise ValueError("invalid live wheel speeds")
    return (frame, int(receipt["work_end_ns"]), struct.pack("=4d", *omega),
            int(receipt["physics_acquisition_end_ns"]))


class PoseReceiptReader:
    """Single pose sender, one append-only spool. Advance only past consumed frames."""

    def __init__(self, folder):
        self.folder = folder
        self.index = self.raw = self.base = None

    def close(self):
        for stream in (self.index, self.raw):
            if stream is not None:
                stream.close()

    def read(self, identity, after):
        if self.index is None:
            try:
                self.index = (self.folder / "receipt.idx").open("rb", buffering=0)
                self.raw = (self.folder / "receipt").open("rb", buffering=0)
            except FileNotFoundError:
                self.close()
                self.index = None
                return [], None

        # The first read establishes the base. A delayed sender can recover up
        # to one UDP history at a time without seeking past an unsent frame.
        pos = 0 if self.base is None else max(0, after + 1 - self.base)
        stride = RECEIPT_INDEX.size
        entries = os.pread(self.index.fileno(), 16 * stride, pos * stride)
        indexed = time.monotonic_ns()
        rows = []
        for i in range(len(entries) // stride):
            offset, size = RECEIPT_INDEX.unpack_from(entries, i * stride)
            if not 0 < size <= 1048576:
                raise ValueError("invalid live physical receipt extent")
            data = os.pread(self.raw.fileno(), size, offset)
            if len(data) != size:
                raise ValueError("incomplete indexed live physical receipt")
            receipt = json.loads(data)
            if self.base is None:
                if (receipt["run"], int(receipt["session"]), int(receipt["actor"])) != identity:
                    return [], indexed
                self.base = int(receipt["frame"])
            row = receipt_row(receipt, identity, self.base + pos + i)
            if row[0] > after:
                rows.append(row)
        return rows, indexed


def simulation_ns(seconds):
    """Match M7NoDrivePort's llround for CARLA's nonnegative simulation time."""
    if seconds < 0:
        raise ValueError("negative simulation timestamp")
    fraction, whole = math.modf(seconds * 1e9)
    return int(whole) + (fraction >= .5)


class LiveReceipts:
    """Read completed original physical records while the matching EV WAL commits."""

    def __init__(self, folder):
        self.folder = folder
        self.first = None
        self.latest = None

    def watch_index(self):
        """Watch an existing spool. The index remains the only publication proof."""
        libc = ctypes.CDLL(None)
        if not hasattr(libc, "inotify_init1"):
            return None
        fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            return None
        # IN_MODIFY. Failure leaves the original sensor wake and polling path.
        if libc.inotify_add_watch(fd, os.fsencode(self.folder / "receipt.idx"), 0x2) < 0:
            os.close(fd)
            return None
        return fd

    def window(self, identity, after, through, limit):
        try:
            with (self.folder / "receipt.idx").open("rb") as index, (self.folder / "receipt").open("rb") as raw:
                count = os.fstat(index.fileno()).st_size // RECEIPT_INDEX.size
                if not count:
                    return [], None

                def read(position):
                    index.seek(position * RECEIPT_INDEX.size)
                    offset, size = RECEIPT_INDEX.unpack(index.read(RECEIPT_INDEX.size))
                    if not 0 < size <= 1048576:
                        raise ValueError("invalid live physical receipt extent")
                    raw.seek(offset)
                    data = raw.read(size)
                    if len(data) != size:
                        raise ValueError("incomplete indexed live physical receipt")
                    return json.loads(data)

                first = self.first or read(0)
                self.first = first
                if (first["run"], int(first["session"]), int(first["actor"])) != identity:
                    return [], None
                base = int(first["frame"])
                cached = self.latest
                last = cached[1] if cached and cached[0] == count else read(count - 1)
                self.latest = (count, last)
                rows = []
                begin = max(after + 1 - base, 0)
                end = min(count if through is None else through + 1 - base, count, begin + limit)
                for position in range(begin, end):
                    receipt = first if position == 0 else last if position == count - 1 else read(position)
                    rows.append(receipt_row(receipt, identity, base + position))
                if ((last["run"], int(last["session"]), int(last["actor"])) != identity or
                        int(last["frame"]) != base + count - 1 or not last["interval_work_valid"]):
                    raise ValueError("latest live physical receipt identity")
                return rows, int(last["work_end_ns"])
        except FileNotFoundError:
            return [], None


class PoseCollections:
    """Scope automatic full-heap scans to idle time in the isolated wall probe."""

    def __init__(self):
        self.original = None
        self.last = 0

    def update(self, now, active):
        if active:
            self.last = now
            if self.original is None:
                self.original = gc.get_threshold()
                # Keep short-lived cycles collectible. The generation-2 scan
                # otherwise grows with the entire retained diagnostic history.
                gc.set_threshold(*self.original[:2], 1_000_000)
        elif self.original is not None and now - self.last >= 1_000_000_000:
            self.restore()

    def restore(self):
        if self.original is not None:
            gc.set_threshold(*self.original)
            self.original = None


class MetricSensors(LocalizationSensors):
    def __init__(self, world, ego, spawn, route, output):
        profile = json.loads(
            Path(__file__).with_name("m11-localization-v1.json").read_bytes()
        )
        self.gnss_hz = int(os.environ.get("STRATADRIVE_M13_WALL_GNSS_HZ", "10"))
        configure_gnss_rate(profile, self.gnss_hz)
        self.yaw = math.remainder(-math.radians(spawn.rotation.yaw), 2 * math.pi)
        self.lever = profile["gnss"]["rear_lever_x_m"]
        self.world_id = world.id
        self.last = 0
        self.overflows = 0
        self.live_samples = None
        self.live_stop = threading.Event()
        self.live_worker = None
        self.pose_socket = None
        self.settled = bytearray()
        # Keep diagnostic writes off both the callback and the UDP sender.
        self.pose_timing = [] if os.environ.get("STRATADRIVE_M13_POSE_TIMING") == "1" else None
        self.imu_loss_after = int(os.environ.get("STRATADRIVE_M13_IMU_LOSS_AFTER", "0"))
        if self.imu_loss_after and (self.imu_loss_after < 1 or self.pose_timing is None or
                                    os.environ.get("STRATADRIVE_M13_WALL_ACTIVE") not in ("learned", "classical")):
            raise ValueError("IMU loss injection requires a positive callback count and timed Active SIL")
        self.imu_received = 0
        self.imu_drops = []
        self.reader_timing = []
        self.gc_timing = []
        spool = output.parent / "engine-spool"
        self.live_receipts = LiveReceipts(spool) if (
            os.environ.get("STRATADRIVE_M13_LIVE_VISION_RECEIPTS") == "1" and spool.is_dir()
        ) else None
        settings = dict(profile=profile, seed=11, initial_yaw_rad=self.yaw)
        super().__init__(
            world, ego, settings, route["rear_axle_actor_m"], route["points"][0], output
        )

    def receive(self, kind, sample):
        arrived = time.monotonic_ns()
        source = simulation_ns(sample.timestamp)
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
            # Test-only loss at the common input, before either the direct
            # pose feed or the camera barrier can consume this measurement.
            # The sensor also runs during setup, before the live Plant.
            if kind == "imu" and self.imu_loss_after and self.live_samples is not None:
                self.imu_received += 1
                if self.imu_received > self.imu_loss_after:
                    self.imu_drops.append((self.imu_received, sample.frame, source, arrived, time.monotonic_ns(), *value))
                    return
            bucket = self.queue[kind]
            if sample.frame in bucket:
                self.error = "duplicate localization sample"
                return
            if kind == "gnss" and self.gnss_phase is None:
                self.gnss_phase = sample.frame
            bucket[sample.frame] = (source, value)
            if self.live_samples is not None:
                if self.pose_timing is not None:
                    self.pose_timing.append((kind, sample.frame, source, arrived, time.monotonic_ns()))
                samples = self.live_samples[kind]
                samples[sample.frame] = (source, value)
                if len(samples) > 128:
                    del samples[next(iter(samples))]
                self.condition.notify_all()
            if len(bucket) > 512:
                del bucket[min(bucket)]
                self.overflows += 1

    def awaiting_pose_sample(self, frame, imu, fix, acquired, now):
        expect_gnss = (self.gnss_hz == 20 and self.gnss_phase is not None
                       and (frame - self.gnss_phase) % self.gnss_period_frames == 0)
        return now - acquired < 5_000_000 and (not imu or (expect_gnss and not fix))

    def stream_poses(self, identity, config):
        """Send original wheel receipts and sensor samples independently of RGB inference."""
        self.live_samples = {"imu": {}, "gnss": {}}

        def send():
            db = None
            last = 0
            recent = []
            encoder = PoseDatagram() if os.environ.get("STRATADRIVE_M13_ENCODE_ONCE") == "1" else None
            watch = pending = None
            direct = SettledPoseReader(self.pose_socket, self.settled) if self.pose_socket else None
            reader = PoseReceiptReader(self.live_receipts.folder) if (
                not direct and self.live_receipts and
                os.environ.get("STRATADRIVE_M13_WALL_ACTIVE") in ("classical", "learned")
            ) else None
            collections = PoseCollections() if (
                (reader or direct) and os.environ.get("STRATADRIVE_M13_DEFER_GC2") == "1"
            ) else None

            def record_gc(phase, info):
                self.gc_timing.append((phase, info["generation"], time.monotonic_ns(), info["collected"]))

            if self.pose_timing is not None:
                gc.callbacks.append(record_gc)
            try:
                owner = identity["run"], int(identity["session"]), int(identity["ego"])
                uri = (self.output / "native-ev.sqlite").resolve().as_uri() + "?mode=ro"
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.bind((config["bind"], 0))
                    sock.setblocking(False)
                    while not self.live_stop.is_set():
                        wait_at = time.monotonic_ns()
                        if direct and pending is None:
                            if direct.eof:
                                break
                            if not select.select([self.pose_socket], [], [], .003)[0]:
                                continue
                        elif watch is not None and pending is None:
                            # If IMU arrived first, wake as soon as the index advances.
                            # A timeout or coalesced event still reads the entire new prefix.
                            if select.select([watch], [], [], .003)[0]:
                                os.read(watch, 4096)
                        else:
                            with self.condition:
                                # Recheck under the callback lock to avoid a lost notification.
                                if pending is None or self.awaiting_pose_sample(
                                    pending[0], self.live_samples["imu"].get(pending[0]),
                                    self.live_samples["gnss"].get(pending[0]), pending[1], time.monotonic_ns()
                                ):
                                    self.condition.wait(timeout=.003)
                        pending = None
                        if self.live_stop.is_set():
                            break
                        if direct:
                            rows = direct.read(owner, last)
                        elif reader is not None:
                            begin = time.monotonic_ns()
                            cpu = time.thread_time_ns()
                            rows, indexed = reader.read(owner, last)
                            if self.pose_timing is not None and indexed is not None:
                                self.reader_timing.append((last, len(rows), wait_at, begin, indexed,
                                                           time.monotonic_ns(), time.thread_time_ns() - cpu))
                        elif self.live_receipts:
                            rows, _ = self.live_receipts.window(owner, last, None, 32)
                        else:
                            if not (self.output / "native-ev.sqlite").exists():
                                continue
                            if db is None:
                                db = sqlite3.connect(uri, uri=True, timeout=0)
                            try:
                                rows = list(db.execute(
                                    "SELECT frame,end,omega,acquired_end FROM receipt,session "
                                    "WHERE run=? AND session=? AND actor=? AND frame>? ORDER BY frame LIMIT 32",
                                    (*owner, last),
                                ))
                            except sqlite3.OperationalError as exc:
                                if "locked" in str(exc) or "no such table" in str(exc):
                                    continue
                                raise
                        if collections is not None:
                            collections.update(wait_at, bool(rows))
                        if not rows:
                            continue
                        if not last and watch is None and reader is not None:
                            watch = self.live_receipts.watch_index()
                        read_at = time.monotonic_ns()
                        before = last
                        with self.condition:
                            for number, stamp, blob, acquired in rows:
                                imu, fix = (
                                    self.live_samples[k].get(number)
                                    for k in ("imu", "gnss")
                                )
                                if self.awaiting_pose_sample(number, imu, fix, acquired, time.monotonic_ns()):
                                    if direct or watch is not None:
                                        pending = number, acquired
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
                                if self.pose_timing is not None:
                                    self.pose_timing.append(("receipt", number, stamp, acquired, read_at))
                        if recent and ((not direct and watch is None) or last > before):
                            recent = recent[-16:]
                            packet = dict(
                                identity,
                                episode=self.world_id,
                                yaw=self.yaw,
                                lever=self.lever,
                                clock=CLOCK,
                                callback=rows[0][3],
                            )
                            payload = (encoder.encode(packet, recent) if encoder else
                                       json.dumps(dict(packet, poses=recent), allow_nan=False).encode())
                            try:
                                sock.sendto(
                                    payload,
                                    (config["target"], config["port"] + 1),
                                )
                            except BlockingIOError:
                                if self.pose_timing is not None:
                                    self.pose_timing.append(("blocked", last, recent[-1][1], read_at, time.monotonic_ns()))
                            else:
                                if self.pose_timing is not None and last > before:
                                    self.pose_timing.append(("sent", last, recent[-1][1], read_at, time.monotonic_ns()))
            except Exception as exc:
                self.error = f"pose stream: {exc}"
            finally:
                if collections is not None:
                    collections.restore()
                if self.pose_timing is not None:
                    gc.callbacks.remove(record_gc)
                if reader is not None:
                    reader.close()
                if watch is not None:
                    os.close(watch)
                if db is not None:
                    db.close()

        self.live_worker = threading.Thread(target=send, name="wall-pose-shadow")
        self.live_worker.start()

    def close(self):
        self.live_stop.set()
        with self.condition:
            self.condition.notify_all()
        if self.live_worker:
            self.live_worker.join()
        if self.pose_socket is not None:
            self.pose_socket.close()
            with (self.output / "pose-settled.bin").open("xb") as stream:
                stream.write(self.settled)
        super().close()
        if self.imu_loss_after:
            with (self.output / "imu-loss.csv").open("x", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("callback", "frame", "source_ns", "arrived_ns", "dropped_ns", "accel_x", "yaw_rate"))
                writer.writerows(self.imu_drops)
        if self.pose_timing is not None:
            with (self.output / "pose-timing.csv").open("x", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("event", "frame", "source_ns", "begin_ns", "end_ns"))
                writer.writerows(self.pose_timing)
            with (self.output / "pose-gc.csv").open("x", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("phase", "generation", "wall_ns", "collected"))
                writer.writerows(self.gc_timing)
            if self.reader_timing:
                with (self.output / "pose-reader.csv").open("x", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(("after", "rows", "wait_ns", "begin_ns", "index_ns", "end_ns", "cpu_ns"))
                    writer.writerows(self.reader_timing)

    def receipt_window(self, db, owner, frame):
        if self.live_receipts:
            return self.live_receipts.window(owner, self.last, frame, 513)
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
        return rows, latest

    def barrier(self, db, capture):
        frame = capture["frame"]
        owner = capture["run"], int(capture["session"]), int(capture["ego"])
        rows, latest = self.receipt_window(db, owner, frame)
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
        acquired = rows[-1][3] if (rows and rows[-1][0] == frame and
                                   abs(rows[-1][1] - capture["source_ns"]) <= 1) else None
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
