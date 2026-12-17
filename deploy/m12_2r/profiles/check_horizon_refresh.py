"""Run with the generated --refresh profile first on PYTHONPATH."""
import unittest

from live_planning import covers_classical_slot, explicitly_unavailable, improves_expiry


class ClassicalRefresh(unittest.TestCase):
    def test_same_capture_can_cover_a_different_interval_boundary(self):
        # An earlier 80 ms plan left 4.2 ms of scene life unused.
        self.assertTrue(improves_expiry(130_000_000, 184_200_000, 180_000_000))
        self.assertFalse(improves_expiry(160_000_000, 184_200_000, 184_200_000))

    def test_both_caps_remain_exclusive(self):
        for end in (152_000_000, 180_000_000, 220_000_000):
            expiry = min(end, 180_000_000)
            for delta in (-1, 0, 1):
                self.assertEqual(improves_expiry(100_000_000, end, expiry + delta), delta < 0)

    def test_explicit_invalidation_still_goes_to_supervisor(self):
        data = dict(pose=None, scene=dict(status=2), force=None, capture_pose=None)
        self.assertTrue(explicitly_unavailable(data))
        self.assertTrue(covers_classical_slot(data))
        data["scene"] = None
        self.assertFalse(covers_classical_slot(data))


if __name__ == "__main__":
    unittest.main()
