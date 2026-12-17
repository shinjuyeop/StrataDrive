"""Clock and provenance counterexamples for offline camera-gap analysis."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_s01_camera_gap import authority, receipts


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
