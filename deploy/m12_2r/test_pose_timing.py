from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from audit_pose_timing import audit


class PoseTimingTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.trial = Path(tmp.name)
        db = sqlite3.connect(self.trial / "native-ev.sqlite")
        db.executescript("""
            CREATE TABLE receipt(frame INTEGER PRIMARY KEY, end, applied, acquired_end);
            INSERT INTO receipt VALUES (3633, 36442267838, 199821169580676, 199821170382258),
                                       (3634, 36452267838, 199821179580101, 199821180476897);
        """)
        db.close()
        self.csv = self.trial / "pose-timing.csv"
        self.csv.write_text("""event,frame,source_ns,begin_ns,end_ns
imu,3633,36442267838,199821170880437,199821170889127
imu,3634,36452267838,199821181075560,199821181083364
receipt,3633,36442267838,199821170382258,199821444327596
receipt,3634,36452267838,199821180476897,199821444327596
sent,3634,36452267838,199821444327596,199821444432840
""")

    def test_late_receipt_is_distinct_from_imu_and_batched_udp(self):
        report = audit(self.trial)
        self.assertEqual(report["missing_imu"], 0)
        self.assertEqual(report["frames_without_distinct_send"], 1)
        times = report["acquisition_to_event_ms"]
        self.assertLess(times["imu"]["max"], 1)
        self.assertEqual(times["receipt"]["max_frame"], 3633)
        self.assertAlmostEqual(times["receipt"]["max"], 273.945338)
        self.assertEqual(times["sent"]["max_frame"], 3634)

    def test_original_physical_time_is_required(self):
        self.csv.write_text(self.csv.read_text().replace("199821170382258", "199821170382259"))
        with self.assertRaisesRegex(ValueError, "acquisition mismatch"):
            audit(self.trial)

    def test_distinct_send_must_match_receipt(self):
        self.csv.write_text(self.csv.read_text().replace("199821444327596,199821444432840",
                                                         "199821444327595,199821444432840"))
        with self.assertRaisesRegex(ValueError, "unmatched pose send"):
            audit(self.trial)
