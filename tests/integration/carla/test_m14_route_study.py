"""Regression tests for offline M14 assumptions and the unchanged native gate."""
import math
import subprocess
import unittest

from m14_route_study import PROBE, budget, peak_curvature, probe, study
from m8_route_oracle import RouteOracle


class BudgetTest(unittest.TestCase):
    def test_straight_dimensions_and_reserve(self):
        b = budget(36, .4, .5, 25, delay=.3, decel=2.)
        self.assertEqual(b["inertial_min_ramp_m"], 100)
        self.assertEqual(b["plateau_start_m"], 125)
        self.assertEqual(b["plateau_end_m"], 275)
        self.assertEqual(b["stop_m"], 28)
        self.assertEqual(b["front_margin_before_uncertainty_m"], -4)
        self.assertEqual(b["route_to_front_with_reserve_m"], 304)

    def test_missing_braking_evidence_cannot_default_to_zero(self):
        for value in (0, -1, math.nan, math.inf):
            with self.subTest(value=value), self.assertRaises(ValueError):
                budget(20, .4, .5, 25, decel=value)
        with self.assertRaises(ValueError):
            budget(20, .4, .5, 25, delay=-.01)

    def test_more_delay_costs_distance_not_another_reserve(self):
        a, b = (budget(18, .4, .5, 25, delay=t) for t in (0., .2))
        self.assertAlmostEqual(a["front_margin_before_uncertainty_m"] -
                               b["front_margin_before_uncertainty_m"], 1.)

    def test_xy_curvature_across_yaw_wrap(self):
        points = [dict(x=x, y=y, yaw=0) for x, y in [(1, 0), (0, .01), (-1, 0)]]
        route = RouteOracle({"points": points})
        self.assertAlmostEqual(peak_curvature(route), 2 * math.atan(.01) / math.hypot(1, .01))


@unittest.skipUnless(PROBE.is_file(), "build the m14_route_probe target first")
class GeometryTest(unittest.TestCase):
    straight = [(float(i), 0.) for i in range(11)]

    def test_native_route_limit_and_geometry_are_independent(self):
        for speed, expected in [(2., True), (math.nextafter(2., math.inf), False)]:
            row = probe(PROBE, self.straight, speed, 0., 2., 1.)
            self.assertIs(row["route_cap_accepted"], expected)
            self.assertEqual(row["standard_supported"], 2)

    def test_do_not_clamp_stopping_point_to_route_end(self):
        row = probe(PROBE, self.straight, 2., 8., 10., 2.)
        self.assertEqual((row["sampled"], row["outside_route"]), (2, 2))
        self.assertEqual(row["wide_supported"], 0)
        self.assertIsNone(row["front_lateral_extent_m"])

    def test_empty_window_is_not_full_support(self):
        row = probe(PROBE, self.straight, 2., 11., 12., 1.)
        self.assertEqual(row["sampled"], 0)
        self.assertIsNone(row["front_lateral_extent_m"])

    def test_bad_geometry_is_not_a_candidate_cap_rejection(self):
        for data in ["2 0 1 1 2 0 0", "2 0 1 1 2 0 0 0 0", "2 0 1 1 2 0 0 1 0 extra"]:
            out = subprocess.run([PROBE], input=data, capture_output=True, text=True)
            self.assertNotEqual(out.returncode, 0)
            self.assertEqual(out.stdout, "")

    def test_fixed_routes_same_stations_different_stop_points(self):
        report = study(PROBE)
        self.assertFalse(report["driving_approval"])
        self.assertFalse(report["map_lanes_checked"])
        self.assertAlmostEqual(report["ideal_forward_range_m"], 24.12863220214844)
        self.assertEqual(report["routes"]["endurance"]["excluded"], "junctions")
        for name, count, expected in [("S01", 167, 167), ("S02", 162, 0)]:
            route = report["routes"][name]
            control = route["same_window_2mps"]
            self.assertEqual((control["sampled"], control["standard_supported"]), (count, count))
            candidate = route["candidates_kmh"]["20"]
            self.assertEqual((candidate["plateau_midpoints"], candidate["outside_route"]), (count, 0))
            self.assertEqual(candidate["standard_supported"], expected)
            self.assertEqual(candidate["wide_supported"], expected)
            self.assertFalse(candidate["route_cap_accepted"])
            self.assertGreater(candidate["route_margin_m"], 0.)
            self.assertLess(route["candidates_kmh"]["40"]["route_margin_m"], 0.)
        curve = report["routes"]["S02"]["candidates_kmh"]
        self.assertGreater(curve["20"]["front_lateral_extent_m"][0], 1.45)
        self.assertGreater(curve["60"]["approach_distance_m"], 8.)


if __name__ == "__main__":
    unittest.main()
