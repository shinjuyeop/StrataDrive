from io import StringIO
import gc
import json
import os
from pathlib import Path
import select
import socket
import sqlite3
import struct
import sys
from tempfile import TemporaryDirectory
from threading import Condition
from types import SimpleNamespace
import unittest
from unittest.mock import patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "tests/integration/carla"), *sys.path]):
    from m12_metric_capture import LiveReceipts, MetricSensors, PoseCollections, PoseReceiptReader, RECEIPT_INDEX, simulation_ns
    from m12_metric_capture import SettledPoseReader


class SettledPoseReaderTest(unittest.TestCase):
    owner = ("a" * 36, 1, 6)

    def setUp(self):
        incoming, self.writer = socket.socketpair(type=socket.SOCK_SEQPACKET)
        self.addCleanup(incoming.close)
        self.addCleanup(self.writer.close)
        self.reader = SettledPoseReader(incoming, bytearray())

    def packet(self, n, *, session=1, actor=6, speed=1.2, acquired=None):
        return struct.pack("=36sI6Q4d", b"a" * 36, 1, session, actor, n, n * 10,
                           acquired or n + 100, n + 110, 0, 1, 2, speed)

    def test_waiting_for_imu_preserves_order_and_does_not_reread_spool(self):
        for n in range(10, 28):
            self.writer.send(self.packet(n))
        self.writer.close()
        with patch.object(Path, "open", side_effect=AssertionError("read spool")):
            initial = self.reader.read(self.owner, 0)
            self.assertEqual(len(initial), 16)
            self.assertEqual(self.reader.read(self.owner, 0), initial)
            self.assertEqual(initial[0], (10, 100, struct.pack("=4d", 0, 1, 2, 1.2), 110))
            self.assertEqual([r[0] for r in self.reader.read(self.owner, 24)], [25, 26, 27])
            self.assertTrue(self.reader.eof)
            self.assertEqual(self.reader.read(self.owner, 27), [])
            self.assertEqual(len(self.reader.evidence), 18 * 128)

    def test_rejects_unbound_corrupt_and_nonconsecutive_data(self):
        self.writer.send(self.packet(10))
        self.reader.read(self.owner, 0)
        for raw in (self.packet(11, session=4), self.packet(11, actor=8), self.packet(11, speed=float("nan")),
                    self.packet(10), self.packet(12), self.packet(11, acquired=110),
                    self.packet(11, acquired=999), self.packet(11)[:-1], self.packet(11) + b"x"):
            self.writer.send(raw)
            with self.assertRaises(ValueError):
                self.reader.read(self.owner, 10)
        self.assertEqual(len(self.reader.evidence), 128)


class PoseCollectionsTest(unittest.TestCase):
    def test_restore_after_idle_or_shutdown(self):
        initial = gc.get_threshold()
        self.addCleanup(gc.set_threshold, *initial)
        policy = PoseCollections()
        for _ in range(2):
            policy.update(10, True)
            policy.update(20, True)
            policy.update(1_000_000_019, False)
            self.assertEqual(gc.get_threshold(), (*initial[:2], 1_000_000))
            policy.update(1_000_000_020, False)
            self.assertEqual(gc.get_threshold(), initial)
        policy.update(1_000_000_021, True)
        policy.restore()
        self.assertEqual(gc.get_threshold(), initial)


class PoseReceiptReaderTest(unittest.TestCase):
    owner = ("run", 1, 6)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.reader = PoseReceiptReader(self.folder)
        self.addCleanup(self.reader.close)

    def append(self, frame, **changes):
        entry = dict(run="run", session=1, actor=6, frame=frame, interval_work_valid=True,
                     work_end_ns=frame * 10, physics_acquisition_end_ns=frame + 100,
                     physics=dict(wheels=[dict(solver_omega_rad_s=i) for i in range(4)]))
        entry.update(changes)
        data = json.dumps(entry).encode()
        with (self.folder / "receipt").open("ab") as raw:
            extent = RECEIPT_INDEX.pack(raw.tell(), len(data))
            raw.write(data)
        return extent

    def test_wait_for_publication_and_retry_pending_sample(self):
        self.assertEqual(self.reader.read(self.owner, 0)[0], [])
        with (self.folder / "receipt.idx").open("wb", buffering=0) as index:
            self.assertEqual(self.reader.read(self.owner, 0)[0], [])
            extent = self.append(11)
            index.write(extent[:8])
            self.assertEqual(self.reader.read(self.owner, 0)[0], [])
            index.write(extent[8:])
            self.assertEqual(self.reader.read(("other", 1, 6), 0)[0], [])
            expected = [(11, 110, struct.pack("=4d", 0, 1, 2, 3), 111)]
            self.assertEqual(self.reader.read(self.owner, 0)[0], expected)
            with patch.object(Path, "open", side_effect=AssertionError("reopened spool")):
                self.assertEqual(self.reader.read(self.owner, 0)[0], expected)
                self.assertEqual(self.reader.read(self.owner, 11)[0], [])
            index.write(self.append(12))
            self.assertEqual(self.reader.read(self.owner, 11)[0][0][0], 12)

    def test_backlog_is_bounded_by_udp_history_and_not_skipped(self):
        (self.folder / "receipt.idx").write_bytes(b"".join(self.append(i) for i in range(11, 32)))
        first = self.reader.read(self.owner, 0)[0]
        self.assertEqual([r[0] for r in first], list(range(11, 27)))
        self.assertEqual([r[0] for r in self.reader.read(self.owner, 26)[0]], list(range(27, 32)))

    def test_cross_actor_and_wrong_sequence_fail_closed(self):
        index = self.folder / "receipt.idx"
        index.write_bytes(self.append(11))
        self.reader.read(self.owner, 0)
        for extent in (self.append(12, actor=8), self.append(13), self.append(12, interval_work_valid=False),
                       RECEIPT_INDEX.pack(0, 1048577), RECEIPT_INDEX.pack(100000, 99)):
            with index.open("r+b") as stream:
                stream.seek(RECEIPT_INDEX.size)
                stream.write(extent)
            with self.assertRaises(ValueError):
                self.reader.read(self.owner, 11)


class MetricBarrierTest(unittest.TestCase):
    def test_half_nanosecond_matches_native_physical_timestamp(self):
        # s131f frame 1217 landed exactly halfway between ns 830 and 831.
        self.assertEqual(simulation_ns(12.2658848305), 12_265_884_831)
        self.assertEqual(simulation_ns(12.26588483049), 12_265_884_830)
        self.assertEqual(simulation_ns(12.2658848315), 12_265_884_832)
        with self.assertRaises(ValueError):
            simulation_ns(-.1)

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE session(run TEXT PRIMARY KEY, session INTEGER, actor INTEGER);"
            "CREATE TABLE receipt(frame INTEGER PRIMARY KEY, end INTEGER, omega BLOB, acquired_end INTEGER);"
            "INSERT INTO session VALUES('run', 1, 6);"
        )
        self.db.executemany("INSERT INTO receipt VALUES(?, ?, ?, ?)",
                            ((frame, frame * 10, struct.pack("=4d", 0, 0, 1, 1), 100 + frame)
                             for frame in range(11, 15)))
        self.sensor = MetricSensors.__new__(MetricSensors)
        self.sensor.live_receipts = None
        self.sensor.last = 10
        self.sensor.queue = {"imu": {}, "gnss": {}}
        self.sensor.condition = Condition()
        self.sensor.world_id, self.sensor.yaw, self.sensor.lever = 1, 0, 0
        self.sensor.error, self.sensor.log = None, StringIO()
        self.capture = dict(run="run", session=1, ego=6, rgb_sensor=7, depth_sensor=8,
                            frame=12, source_ns=120, first_callback_ns=200)

    def test_latest_committed_state_preserves_capture_frame(self):
        result = self.sensor.barrier(self.db, self.capture)
        self.assertEqual(result["state_source"], 140)
        self.assertEqual(result["acquired"], 112)
        self.assertEqual([pose[:2] for pose in result["poses"]], [[11, 110], [12, 120]])

    def test_imu_injection_withholds_the_same_source_from_both_paths(self):
        s = self.sensor
        s.imu_loss_after, s.imu_received, s.imu_drops = 1, 0, []
        s.live_samples = None
        s.receive("imu", SimpleNamespace(frame=9, timestamp=9e-8,
                  accelerometer=SimpleNamespace(x=.1), gyroscope=SimpleNamespace(z=.2)))
        self.assertEqual(s.imu_received, 0)
        s.pose_timing, s.live_samples = [], {"imu": {}, "gnss": {}}
        for n in (11, 12, 13):
            s.receive("imu", SimpleNamespace(frame=n, timestamp=n*1e-8,
                      accelerometer=SimpleNamespace(x=.1), gyroscope=SimpleNamespace(z=.2)))
        self.assertEqual(list(s.live_samples["imu"]), [11])
        self.assertEqual([v[1] for v in s.pose_timing], [11])
        self.assertEqual([d[:3] for d in s.imu_drops], [(2, 12, 120), (3, 13, 130)])
        self.assertEqual([v[2] for v in s.barrier(self.db, self.capture)["poses"]], [[.1, -.2], None])

    def test_session_mismatch_does_not_supply_receipts(self):
        self.capture["session"] = 2
        result = self.sensor.barrier(self.db, self.capture)
        self.assertIsNone(result["state_source"])
        self.assertIsNone(result["acquired"])
        self.assertEqual(result["poses"], [])

    def test_live_pose_feed_waits_for_expected_twenty_hz_fix_within_bound(self):
        self.sensor.gnss_hz, self.sensor.gnss_period_frames, self.sensor.gnss_phase = 20, 5, 11
        imu = (160, [0., 0.])
        fix = (160, [1., 2.])
        wait = self.sensor.awaiting_pose_sample
        self.assertTrue(wait(16, imu, None, 100, 5_000_099))
        self.assertFalse(wait(16, imu, None, 100, 5_000_100))
        self.assertFalse(wait(16, imu, fix, 100, 5_000_099))
        self.assertFalse(wait(17, imu, None, 100, 5_000_099))
        self.sensor.gnss_hz = 10
        self.assertFalse(wait(16, imu, None, 100, 5_000_099))

    def test_indexed_receipt_is_available_before_db_commit(self):
        self.db.execute("DELETE FROM receipt WHERE frame = 12")
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.sensor.live_receipts = LiveReceipts(folder)
            with (folder / "receipt.idx").open("wb") as index, (folder / "receipt").open("wb") as raw:
                for frame in range(11, 15):
                    data = json.dumps(dict(run="run", session="1", actor="6", frame=str(frame),
                                           interval_work_valid=True, work_end_ns=str(frame * 10),
                                           physics_acquisition_end_ns=str(frame + 100),
                                           physics=dict(wheels=[dict(solver_omega_rad_s=1)] * 4))).encode()
                    index.write(RECEIPT_INDEX.pack(raw.tell(), len(data)))
                    raw.write(data)
                index.write(b"partial")
            result = self.sensor.barrier(self.db, self.capture)
            self.assertEqual(result["acquired"], 112)
            self.assertEqual(result["state_source"], 140)
            self.assertEqual([pose[:2] for pose in result["poses"]], [[11, 110], [12, 120]])
            self.capture["session"] = 2
            self.assertIsNone(self.sensor.barrier(self.db, self.capture)["acquired"])

    def test_unpublished_index_has_no_watch(self):
        with TemporaryDirectory() as tmp:
            self.assertIsNone(LiveReceipts(Path(tmp)).watch_index())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux index notification")
    def test_notification_never_admits_a_partial_index_record(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            live = LiveReceipts(folder)
            data = json.dumps(dict(run="run", session="1", actor="6", frame="11",
                                   interval_work_valid=True, work_end_ns="110",
                                   physics_acquisition_end_ns="111",
                                   physics=dict(wheels=[dict(solver_omega_rad_s=1)] * 4))).encode()
            (folder / "receipt").write_bytes(data)
            with (folder / "receipt.idx").open("wb", buffering=0) as index:
                watch = live.watch_index()
                self.assertIsNotNone(watch)
                self.addCleanup(os.close, watch)
                entry = RECEIPT_INDEX.pack(0, len(data))
                for part, expected in ((entry[:8], []), (entry[8:], [11])):
                    index.write(part)
                    self.assertEqual(select.select([watch], [], [], 1)[0], [watch])
                    os.read(watch, 4096)
                    rows, _ = live.window(("run", 1, 6), 10, None, 32)
                    self.assertEqual([r[0] for r in rows], expected)
