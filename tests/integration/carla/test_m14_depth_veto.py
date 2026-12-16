"""Attribution requires the original raised surface and latched protection."""
from copy import deepcopy
import unittest

from m14_depth_veto import CAMERA_X, verify_veto


class VetoEvidence(unittest.TestCase):
    def setUp(self):
        self.pair = dict(frame=100, barrier_frame=104, source_ns=10_000_000, barrier_source_ns=50_000_000)
        event = dict(frame=100, source_ns=10_000_000, admitted_ns=50_000_000, first_obstacle_m=CAMERA_X+118)
        self.rows = [dict(ns=n*10_000_000, protection=n >= 6, protection_detection_ns=52_000_000 if n >= 6 else 0,
                          depth_veto=event if n >= 6 else None, rejection=0, normal_stop=False, stop_trigger_ns=0)
                     for n in range(1, 10)]

    def test_matches_original_capture(self):
        self.assertIs(verify_veto(self.rows, self.pair, 116), self.rows[5])

    def test_rejects_missing_early_late_or_unrelated_response(self):
        for index, change in [(4, dict(depth_veto=self.rows[5]['depth_veto'])), (6, dict(depth_veto=None)),
                              (5, dict(protection_detection_ns=49_000_000)), (5, dict(rejection=6)),
                              (3, dict(normal_stop=True)), (5, dict(protection=False)),
                              (6, dict(depth_veto=dict(self.rows[6]['depth_veto'], frame=101)))]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                series = deepcopy(self.rows)
                series[index].update(change)
                verify_veto(series, self.pair, 116)

    def test_wrong_cell_or_barrier(self):
        for cell in [None, 115, 118]:
            with self.assertRaises(ValueError):
                verify_veto(self.rows, self.pair, cell)
        with self.assertRaises(ValueError):
            verify_veto(self.rows, dict(self.pair, barrier_frame=105), 116)
