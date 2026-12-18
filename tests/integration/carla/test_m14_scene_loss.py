"""Malformed native output must not count as a missing-scene rejection."""
import unittest

from audit_m14_scene_loss import denied


class SceneLossTest(unittest.TestCase):
    def setUp(self):
        self.entry = dict(release_ns=50, pose={"stamp": [1, 2, 3, 40]}, force=[4, 5, 6],
                          capture_pose={"stamp": [1, 2, 1, 20]}, scene=None)
        self.rejected = dict(self.entry, reason=1, candidate=None)

    def test_missing_scene_only(self):
        self.assertEqual(denied([self.entry], [self.rejected], 1), 1)
        for bad in (dict(reason=3), dict(candidate={}), dict(scene={}), dict(release_ns=51),
                    dict(pose=None), dict(force=[]), dict(capture_pose=None)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                denied([self.entry], [dict(self.rejected, **bad)], 1)

    def test_same_expired_scene_and_capture_must_return_deadline(self):
        original = dict(self.entry, scene={"stamp": [1, 2, 1, 20], "times": [25, 49]})
        row = dict(original, candidate=None, reason=3)
        self.assertEqual(denied([original], [row], 3), 1)
        for bad in (dict(scene=None), dict(scene={"stamp": [1, 2, 1, 20], "times": [25, 50]}),
                    dict(reason=1), dict(capture_pose=self.entry["pose"])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                denied([original], [dict(row, **bad)], 3)

    def test_no_credit_for_empty_or_truncated_records(self):
        for source, output in (([], []), ([self.entry], []), ([self.entry], [self.rejected] * 2)):
            with self.assertRaises(ValueError):
                denied(source, output, 1)


if __name__ == "__main__":
    unittest.main()
