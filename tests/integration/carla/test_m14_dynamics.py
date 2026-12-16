"""Physical derivatives must not bridge gaps, phase changes or wrapped angles."""
import unittest

import numpy as np

from audit_m14_dynamics import rates, stats


class ResponseTest(unittest.TestCase):
    def setUp(self):
        self.ns = np.arange(15)*10_000_000
        self.speed = 10 - np.arange(15)*.02
        self.heading = (359.5 + np.arange(15)*.1) % 360
        self.mask = np.ones(15, dtype=bool)

    def test_elapsed_time_and_angle_wrap(self):
        result = rates(self.ns, self.speed, self.heading, self.mask)
        self.assertEqual(result['acceleration_mps2']['n'], 5)
        self.assertAlmostEqual(result['acceleration_mps2']['min'], -2.)
        self.assertAlmostEqual(result['yaw_rate_rad_s']['max'], np.radians(10))

    def test_gap_or_short_phase_does_not_create_a_window(self):
        self.ns[5] += 3
        with self.assertRaises(ValueError):
            rates(self.ns, self.speed, self.heading, self.mask)
        self.ns[5] -= 3
        self.mask[6] = False
        with self.assertRaises(ValueError):
            rates(self.ns, self.speed, self.heading, self.mask)
        with self.assertRaises(ValueError):
            stats(np.array([1., np.nan]))
