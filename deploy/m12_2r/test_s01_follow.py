"""Synthetic receipt tests only. Drive evidence comes from CARLA."""
import unittest

from audit_s01_follow import check_stop, motion


def series(start=5190):
    station = 0
    for tick in range(1, 6301):
        lead = max(0, 3.6-.01*max(0, tick-start))
        station += lead*.01
        yield dict(frame=100+tick, station=station, side=0, forward=lead, lateral=0, target_speed=lead,
                   speed=max(0, 3.6-.01*max(0, tick-start-50)), gap=14, normal=True,
                   torque=int(tick >= 267), protection=False, stop=False)


class FollowTest(unittest.TestCase):
    def test_timing_and_application(self):
        m = motion(list(series()), 100, wall_prep=True)
        self.assertTrue(m['follow_passed'])
        self.assertEqual(m['window']['samples'], 1000)
        report = dict(origin=100, motion=m, geometry=dict(min_clearance_m=3, request_frame=5500,
                      first_pressure_upper_ms=110,
                      brake=dict(frame=5510, decision_upper_ms=110)))
        plan = dict(frame=5480, decision_to_request_ms=10)
        control = dict(brake_response_upper_ms=100)
        check_stop(report, plan, control)
        for bad in (dict(frame=5290), dict(frame=5501), dict(decision_to_request_ms=11)):
            self.assertRaises(ValueError, check_stop, report, {**plan, **bad}, control)
        report['geometry']['brake']['decision_upper_ms'] = 120
        check_stop(report, plan, control)
        for late in (109, 231):
            report['geometry']['brake']['decision_upper_ms'] = late
            self.assertRaises(ValueError, check_stop, report, plan, control)
        report['geometry']['brake']['decision_upper_ms'] = 110
        m['min_margin_m'] = -.01
        self.assertRaises(ValueError, check_stop, report, plan, control)

    def test_overlap_fails_even_with_small_errors(self):
        m = motion(list(series(5080)), 100)
        self.assertTrue(m['window']['passed'])
        self.assertEqual(m['deceleration_overlap_ticks'], 20)
        self.assertFalse(m['follow_passed'])

    def test_protection_in_window(self):
        samples = list(series())
        samples[4512]['protection'] = True
        self.assertFalse(motion(samples, 100, wall_prep=True)['follow_passed'])

    def test_tamper(self):
        samples = list(series())
        self.assertRaises(ValueError, motion, samples, 100)
        for bad in (dict(frame=100), dict(station=0), dict(target_speed=0), dict(gap=float('nan'))):
            with self.subTest(bad=bad):
                changed = samples.copy()
                changed[404] = {**samples[404], **bad}
                self.assertRaises(ValueError, motion, changed, 100, wall_prep=True)
