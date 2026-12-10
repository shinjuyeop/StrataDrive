from io import StringIO
from pathlib import Path
import sqlite3
import struct
import sys
from threading import Condition
import unittest
from unittest.mock import patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "tests/integration/carla"), *sys.path]):
    from m12_metric_capture import MetricSensors


class MetricBarrierTest(unittest.TestCase):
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

    def test_session_mismatch_does_not_supply_receipts(self):
        self.capture["session"] = 2
        result = self.sensor.barrier(self.db, self.capture)
        self.assertIsNone(result["state_source"])
        self.assertIsNone(result["acquired"])
        self.assertEqual(result["poses"], [])
