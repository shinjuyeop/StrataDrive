"""Route screening and offline exposure replay, independent of a running simulator."""
import math
from types import SimpleNamespace
import unittest

import numpy as np

from m14_ground_replay import CAMERA_HEIGHT, PITCH, clear_distance, samples
from m14_range_replay import summarize, surface
from m14_route_candidates import extend, screen


class RouteTest(unittest.TestCase):
    @staticmethod
    def point(x, *successors, **changes):
        t = SimpleNamespace(location=SimpleNamespace(x=x, y=0, z=0),
                            rotation=SimpleNamespace(yaw=0, pitch=0))
        data = dict(transform=t, road_id=40, lane_id=-7, lane_type='Driving',
                    is_junction=False, lane_width=3.5, next=lambda step: successors)
        return SimpleNamespace(**dict(data, **changes))

    def test_continuation_must_be_unique_straight_and_drivable(self):
        end = self.point(.5)
        self.assertEqual(len(extend(self.point(0, end), 2, 'Driving')), 2)
        for other in [(), (end, end), (self.point(.5, is_junction=True),),
                      (self.point(.5, lane_id=-6),), (self.point(.5, lane_width=3.4),),
                      (self.point(1),), (self.point(math.nan),)]:
            with self.subTest(other=other), self.assertRaises(ValueError):
                extend(self.point(0, *other), 2, 'Driving')

    def test_camera_range_is_independent_of_route_length(self):
        def run(length, horizon):
            return screen(36, length, 4., 3., .4, .5, horizon=horizon)
        a, b = run(300, 25), run(410, 25)
        self.assertLess(a['route_margin_m'], 0)
        self.assertGreater(b['route_margin_m'], 0)
        self.assertEqual(a['range_margin_m'], b['range_margin_m'])
        self.assertAlmostEqual(b['minimum_camera_range_m'], 56.5)
        self.assertAlmostEqual(run(410, 56.5)['range_margin_m'], 0)
        self.assertIsNone(run(410, 6.)['minimum_deceleration_at_current_range_mps2'])
        for horizon in (0, -1, math.inf, math.nan):
            with self.assertRaises(ValueError):
                run(410, horizon)


class ReplayTest(unittest.TestCase):
    def test_empty_returns_and_a_single_missing_edge_end_support(self):
        image = np.zeros((1536, 2560, 4), dtype=np.uint8)
        grid = samples(25)
        x, rows, cols = grid
        self.assertEqual(clear_distance(image, grid), 2)
        axial = math.cos(PITCH)*x - math.sin(PITCH)*CAMERA_HEIGHT
        code = np.rint(axial/1000*16777215).astype(int)
        image[rows, cols, 0] = code >> 16
        image[rows, cols, 1] = (code >> 8) & 255
        image[rows, cols, 2] = code & 255
        self.assertEqual(clear_distance(image, grid), 25)
        image[rows[6, 0], cols[6, -1]] = 0
        self.assertEqual(clear_distance(image, grid), 8)

    def test_valid_cluster_and_limit(self):
        image = np.zeros((1536, 2560, 4), dtype=np.uint8)
        box = [1240, 728, 1320, 808]
        code = round(50/1000*16777215)
        image[728:808, 1240:1320, :3] = (code >> 16, (code >> 8) & 255, code & 255)
        self.assertAlmostEqual(surface(image, box, 0.), 50., places=3)
        self.assertIsNone(surface(image, box, 0., 25))
        self.assertIsNone(surface(image, [1279, 767, 1281, 769], 0.))
        with self.assertRaises(ValueError):
            surface(image, [-1, 0, 5, 5], 0.)

    def test_false_or_missing_measurements_interrupt_confirmation(self):
        series = [dict(error_m=e, range_m=80-i, rgb=e is not None)
                  for i, e in enumerate([.1, .1, .1, None, .51, .5, .1, .1, .1])]
        self.assertIsNone(summarize(series[:-1])['first_four_at_m'])
        result = summarize(series)
        self.assertEqual(result['first_four_at_m'], 72)
        self.assertEqual(result['max_consecutive_misses_or_over_half_m'], 2)
        self.assertEqual(result['within_half_m'], 7)
        self.assertEqual(result['measured'], 8)
        self.assertIsNone(summarize([])['p95_abs_error_m'])


if __name__ == '__main__':
    unittest.main()
