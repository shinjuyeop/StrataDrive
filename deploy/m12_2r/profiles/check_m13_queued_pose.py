"""Checks for the optional queue in a prepared M13 ordered-tap tree."""

import unittest

import check_m13_ordered_tap
from audit_pose_pipeline import fixed_slot_receipts
from live_planning import ordered_grid_pose, project_live_pose


class QueuedPose(unittest.TestCase):
    def setUp(self):
        fixture = check_m13_ordered_tap.OrderedTap()
        fixture.setUp()
        self.frames = fixture.frames
        self.current = fixture.current
        self.args = fixture.args
        self.pending = fixture.pending
        self.t = t = fixture.slot
        self.args.update(previous=(1, t - 10_000_000, 10, 5, 11),
                         arrival=(12, t - 600_000, (11, t - 10_010_000)),
                         reference=None, request=None)

    def test_retain_explicit_queue_including_prior_cutoff(self):
        for offset in (11_000_000, 10_010_000, 10_000_000):
            with self.subTest(offset=offset):
                arrival = (12, self.t - 600_000, (11, self.t - offset))
                result = ordered_grid_pose(**dict(self.args, arrival=arrival))
                self.assertIs(result[0]["pose"], self.pending.items[11][0]["pose"])
                self.assertIs(result[0]["scene"], self.current[0]["scene"])
                self.assertEqual(project_live_pose(result, self.frames, 1, self.t)["stamp"][3],
                                 self.frames[11][0])
                self.assertEqual(self.current[0]["pose"]["stamp"][2], 12)

    def test_reject_missing_or_wrong_queue(self):
        for marker in (None, 10, 12):
            with self.subTest(marker=marker):
                before = (1, self.t - 10_000_000, 10, 5, marker)
                self.assertIs(ordered_grid_pose(**dict(self.args, previous=before)), self.current)

    def test_reject_receipt_after_publication_or_both_in_prior_slot(self):
        for frame, when in ((11, self.t - 10_009_999), (12, self.t - 10_000_000)):
            with self.subTest(frame=frame):
                frames = self.frames.copy()
                frames[frame] = (*frames[frame][:-1], when)
                self.assertIs(ordered_grid_pose(**dict(self.args, frames=frames)), self.current)

    def test_reject_stale_changed_or_out_of_order(self):
        t = self.t
        for change in (dict(now=t + 8_000_000), dict(previous=(2, t - 10_000_000, 10, 5, 11)),
                       dict(previous=(1, t - 20_000_000, 10, 5, 11)), dict(pair_frame=11),
                       dict(arrival=(12, t - 11_000_000, (11, t - 10_010_000)))):
            with self.subTest(change=change):
                self.assertIs(ordered_grid_pose(**dict(self.args, **change)), self.current)
        self.current[1][11] = (self.current[1][11][0], (1., 2.))
        self.assertIs(ordered_grid_pose(**self.args), self.current)


class QueuedReceipts(unittest.TestCase):
    def setUp(self):
        self.frames = {}
        self.plans = []
        for n, source, sent in ((19, 8, 9), (20, 18, 19), (21, 19, 21), (22, 28, 29), (23, 38, 39)):
            stamp, end = source * 1_000_000, sent * 1_000_000
            self.frames[n] = dict(receipt=dict(source_ns=stamp, end_ns=stamp+100),
                                  tap_dequeue=dict(end_ns=stamp+200), udp=dict(begin_ns=stamp+300),
                                  sent=dict(begin_ns=end-10, end_ns=end, source_ns=stamp,
                                            imu_ns=stamp, gnss_ns=stamp, wheel_ns=stamp))
            if n < 23:
                slot = (n-18)*10_000_000
                row = dict(slot=slot, received=slot+2_000_000, pose=[1, 2, n, stamp],
                           pose_sources_ns=[stamp]*3, scene=[1, 2, 10, 12])
                if n > 19:
                    row.update(grid_successor=n+1, latest_loc_frame=n+1)
                self.plans.append(row)

    def test_audit_requires_the_actual_queue_chain(self):
        self.assertEqual(fixed_slot_receipts(self.plans, self.frames)["ordered_poses"], 3)
        del self.plans[-2]["grid_successor"]
        with self.assertRaises(ValueError):
            fixed_slot_receipts(self.plans, self.frames)

    def test_audit_rejects_impossible_receipt_timing(self):
        for n, when in ((22, 29_000_001), (23, 30_000_000)):
            with self.subTest(frame=n):
                frames = self.frames.copy()
                frames[n] = dict(frames[n], receipt=dict(frames[n]["receipt"], end_ns=when))
                with self.assertRaises(ValueError):
                    fixed_slot_receipts(self.plans, frames)


if __name__ == "__main__":
    unittest.main()
