from pathlib import Path
import sqlite3
import struct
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

    def test_collection_only_counts_overlap_with_slowest_actual_send(self):
        trace = self.trial / "pose-gc.csv"
        trace.write_text("""phase,generation,wall_ns,collected
start,2,199821179476897,0
stop,2,199821182476897,8
start,0,199821444432840,0
stop,0,199821444442840,0
""")
        gc = audit(self.trial)["gc"]
        self.assertEqual(gc["slowest_send_overlap_ms"], 2.)
        self.assertNotIn("0", gc["during_acquisition_ms"])
        self.assertEqual(gc["during_acquisition_ms"]["2"]["max"], 3.)
        trace.write_text(trace.read_text().replace("stop,2", "stop,0"))
        with self.assertRaisesRegex(ValueError, "unmatched GC"):
            audit(self.trial)

    def test_original_physical_time_is_required(self):
        self.csv.write_text(self.csv.read_text().replace("199821170382258", "199821170382259"))
        with self.assertRaisesRegex(ValueError, "acquisition mismatch"):
            audit(self.trial)

    def test_distinct_send_must_match_receipt(self):
        self.csv.write_text(self.csv.read_text().replace("199821444327596,199821444432840",
                                                         "199821444327595,199821444432840"))
        with self.assertRaisesRegex(ValueError, "unmatched pose send"):
            audit(self.trial)

    def test_standalone_audit_rejects_missing_or_unmarked_channel(self):
        report = self.trial / "result.json"
        report.write_text('{"pose_source":"settled-plant-v1"}')
        with self.assertRaisesRegex(ValueError, "source and evidence"):
            audit(self.trial)
        report.write_text('{}')
        (self.trial / "pose-settled.bin").touch()
        with self.assertRaisesRegex(ValueError, "source and evidence"):
            audit(self.trial)

    def test_direct_receipts_require_every_original_wheel_and_timestamp(self):
        db = sqlite3.connect(self.trial / "native-ev.sqlite")
        self.addCleanup(db.close)
        db.executescript("CREATE TABLE session(run,session,actor); ALTER TABLE receipt ADD COLUMN omega BLOB;")
        db.execute("INSERT INTO session VALUES(?,1,6)", ("a" * 36,))
        db.execute("UPDATE receipt SET omega=?", (struct.pack("=4d", 1, 2, 3, 4),))
        db.commit()
        records = [struct.pack("=36sI6Q4dQ", b"a" * 36, 1, 1, 6, n, end, acquired, acquired + 100,
                               1, 2, 3, 4, acquired + 300)
                   for n, end, acquired in db.execute("SELECT frame,end,acquired_end FROM receipt ORDER BY frame")]
        evidence = self.trial / "pose-settled.bin"
        evidence.write_bytes(b"".join(records))
        result = audit(self.trial)["settled"]
        self.assertEqual(result["matched"], 2)
        self.assertAlmostEqual(result["publish_to_read_ms"]["max"], .0002)
        a, b = records
        for invalid in (a, a + b + b"x", a + a, b + a, a[:88] + bytes(32) + a[120:] + b,
                        a[:120] + bytes(8) + b, a + b[:-2]):
            evidence.write_bytes(invalid)
            with self.assertRaisesRegex(ValueError, "settled pose"):
                audit(self.trial)

    def test_reader_retries_a_pending_frame_and_consumes_a_batch(self):
        reader = self.trial / "pose-reader.csv"
        reader.write_text("""after,rows,wait_ns,begin_ns,index_ns,end_ns,cpu_ns
0,0,199821170000000,199821170200000,199821170210000,199821170220000,11000
0,1,199821170230000,199821170500000,199821170510000,199821170550000,35000
0,2,199821170590000,199821444100000,199821444110000,199821444210000,80000
3634,0,199821444500000,199821444600000,199821444620000,199821444630000,14000
""")
        result = audit(self.trial)["reader"]
        self.assertEqual((result["empty_reads"], result["nonempty_reads"], result["partial_reads"]), (2, 2, 1))
        self.assertAlmostEqual(result["empty_index_ms"]["max"], .02)
        self.assertEqual(result["slowest_empty"]["after"], 3634)
        self.assertEqual(result["slowest_empty"]["read_cpu_ns"], 14000)
        self.assertAlmostEqual(result["latency_ms"]["read_decode"]["max"], .1)
        valid = reader.read_text()
        for old, new in [("3634,0,", "3633,0,"), ("0,2,", "0,17,"),
                         ("199821444210000", "199821444410000"), ("0,1,", "0,2,")]:
            reader.write_text(valid.replace(old, new))
            with self.assertRaises(ValueError):
                audit(self.trial)
