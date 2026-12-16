"""Physical derivatives must not bridge gaps, phase changes or wrapped angles."""
import unittest

import numpy as np

from audit_m14_dynamics import hold_endpoint, hold_screen, rates, stats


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


    def test_steering_hold_uses_signed_arc_and_contiguous_protection(self):
        self.assertAlmostEqual(hold_endpoint(.01, 30, 0., 2.), 1.01)
        angle = np.arctan(2.860470886230469/10.)
        for sign in (-1., 1.):
            self.assertAlmostEqual(hold_endpoint(0., 0., sign*angle, 5*np.pi), sign*10.)
        rows = [dict(frame=i, ns=10*i, cross=0., heading_deg=0., progress=i, steer=.0002,
                     speed=16.5, normal=i<2, protection=i>=2) for i in range(5)]
        rows[-1]['steer'] = None
        report = hold_screen(rows, 15)
        self.assertEqual(report['terminal_cross_m']['n'], 2)
        self.assertEqual(report['beyond_30cm'], 2)
        self.assertEqual(report['measured_hold']['route_m'], 2.)
        for change in (dict(protection=False), dict(steer=-.0002)):
            with self.assertRaises(ValueError):
                hold_screen(rows[:3] + [dict(rows[3], **change)] + rows[4:], 15)
        with self.assertRaises(ValueError):
            hold_screen(rows, 25)
