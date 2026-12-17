import unittest

from wall_release_gaps import gaps

STEP = 10_000_000


class ReleaseGapsTest(unittest.TestCase):
    def setUp(self):
        self.before = dict(frame=7, wall_release_ns=STEP, wall_applied_ns=18_483_800,
                           physics_acquisition_end_ns=19_640_846,
                           wall_authority_expired_during_physics=False)
        self.after = dict(frame=8, wall_release_ns=3*STEP,
                          previous_receipt_encode_begin_ns=19_754_001,
                          previous_receipt_encode_end_ns=20_159_684)

    def test_crossed_in_following_receipt(self):
        gap, = gaps([self.before, self.after], STEP, 2, 1)
        self.assertEqual(gap["first_at_or_after_period"], "previous_receipt_encode_end_ns")
        self.assertFalse(gap["expired_during_physics"])

    def test_extra_precharge_time_does_not_imply_miss(self):
        self.after["wall_release_ns"] -= 1
        self.assertEqual(gaps([self.before, self.after], STEP, 2, 0), [])

    def test_missing_or_misordered_evidence(self):
        for change in (dict(frame=9), dict(previous_receipt_encode_end_ns=19_000_000),
                       dict(wall_release_ns=4*STEP)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                gaps([self.before, dict(self.after, **change)], STEP, 2, 1)
