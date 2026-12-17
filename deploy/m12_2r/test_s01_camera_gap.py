"""Clock and provenance counterexamples for offline camera-gap analysis."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_s01_camera_gap import authority, gap_packets, receipts


class CameraGapTest(unittest.TestCase):
    def setUp(self):
        self.scene = dict(frame=7, source_ns=90, expires_ns=290)
        self.row = dict(run="a", raw_scene=[1, 2, 7, 90], scene=[1, 3, 7, 8000],
                        scene_expiry=8200, active_offered=True,
                        active_reference=[1, 8, 8040, 8050, 8130, 8055, 2, 0, 8000, 8200])

    def test_shorter_offer_and_unsubmitted_plan(self):
        held = dict(self.row, active_offered=False)
        held["active_reference"] = list(self.row["active_reference"])
        held["active_reference"][4] = 8200
        self.assertEqual(authority([self.row, held], "a", self.scene, 8000), (8200, 8130))
        with self.assertRaises(ValueError):
            authority([held], "a", self.scene, 8000)

    def test_reject_run_clock_and_expiry_substitution(self):
        for change in [dict(run="b"), dict(scene_expiry=8201), dict(raw_scene=[1, 2, 7, 91]),
                       dict(scene=[1, 3, 7, 8001])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                authority([dict(self.row, **change)], "a", self.scene, 8000)
        for index, value in [(4, 8201), (4, 8050), (8, 8001), (9, 8201)]:
            ref = list(self.row["active_reference"])
            ref[index] = value
            with self.subTest(index=index), self.assertRaises(ValueError):
                authority([dict(self.row, active_reference=ref)], "a", self.scene, 8000)

    def test_missing_and_duplicate_pose(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "pose.csv"
            for count in (0, 1, 2):
                path.write_text("event,frame,source_ns\npush,7,90\n" + "receipt,7,8000\n"*count)
                if count == 1:
                    self.assertEqual(receipts(path, [7]), {7: 8000})
                else:
                    with self.assertRaises(ValueError):
                        receipts(path, [7])

    def test_consecutive_misses_need_each_original_pair_and_both_neighbours(self):
        with TemporaryDirectory() as root:
            trial = Path(root)
            capture = trial / "loss-pairs"
            capture.mkdir()
            packets = [dict(frame=frame, detections=[1]) for frame in (7, 14, 21, 28)]
            for p in packets[1:-1]:
                p.update(detections=[], nx_metric=dict(detector_empty=True))
                for i, kind in enumerate(("rgb", "depth")):
                    raw = bytes([p["frame"] + i]) * (960 * 576 * 4)
                    (capture / f"{p['frame']}-{kind}.bgra").write_bytes(raw)
                    p[kind + "_sha256"] = hashlib.sha256(raw).hexdigest()
            metadata = trial / "shadow-transport.json"
            metadata.write_text(json.dumps(packets))
            self.assertEqual(gap_packets(trial, 14, 2), packets)
            for count in (0, 1, 3):
                with self.subTest(count=count), self.assertRaises(ValueError):
                    gap_packets(trial, 14, count)
            for change in (dict(frame=14), dict(detections=[1]), dict(nx_metric=dict(detector_empty=False)),
                           dict(rgb_sha256=packets[1]["rgb_sha256"]), dict(depth_sha256=packets[1]["depth_sha256"])):
                mutated = [*packets[:2], dict(packets[2], **change), packets[3]]
                metadata.write_text(json.dumps(mutated))
                with self.subTest(change=change), self.assertRaises(ValueError):
                    gap_packets(trial, 14, 2)
