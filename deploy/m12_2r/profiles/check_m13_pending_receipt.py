"""Check that a queued tap can supply only a later release of the same scene."""
import unittest

import check_m13_ordered_tap
from audit_pose_pipeline import prior_receipt_pair
from live_planning import PendingReceipt, late_successor, ordered_grid_pose, project_live_pose


class PendingTap(unittest.TestCase):
    def setUp(self):
        case = check_m13_ordered_tap.OrderedTap()
        case.setUp()
        self.current, self.frames, self.options = case.current, case.frames, case.args
        t = self.slot = case.slot - 10_000_000
        self.frames[10] = (t - 11_000_000, "run", 1, 1, 92, t - 10_000_000)
        self.frames[11] = (*self.frames[11][:-1], t + 500_000)
        pose = [1, 95, 10, self.frames[10][0]]
        self.before = dict(pose=pose, latest=11, frames={10: self.frames[10]}, slot=t,
                           publication=(10, t - 9_900_000), received=t + 600_000)
        self.options.update(previous=(1, t, 10, 5, late_successor(**self.before)), reference=None, request=None)

    def test_late_tap_orders_the_next_release_only(self):
        self.assertEqual(self.options["previous"][-1], PendingReceipt(11, self.before["received"]))
        chosen = ordered_grid_pose(**self.options)
        self.assertEqual(chosen[0]["pose"]["stamp"][2], 11)
        self.assertIs(chosen[0]["scene"], self.current[0]["scene"])
        self.assertIsNone(project_live_pose(chosen, self.frames, 1, self.slot))
        self.assertEqual(project_live_pose(chosen, self.frames, 1, self.slot + 10_000_000)["stamp"][3],
                         self.frames[11][0])

    def test_two_receipts_can_arrive_after_the_prior_lookup(self):
        t = self.slot
        marker = late_successor(**dict(self.before, latest=10))
        self.assertEqual(marker, PendingReceipt(11, self.before["received"]))
        self.frames[11] = (*self.frames[11][:-1], t+2_000_000)
        args = dict(self.options, previous=(1, t, 10, 5, marker))
        self.assertEqual(ordered_grid_pose(**args)[0]["pose"]["stamp"][2], 11)
        self.frames[12] = (t, *self.frames[12][1:])
        self.assertIs(ordered_grid_pose(**args), self.current)

    def test_no_marker_for_other_pose_or_known_receipt(self):
        for update in (dict(latest=12), dict(publication=None), dict(frames=self.frames),
                       dict(publication=(9, self.slot)), dict(received=self.slot-1)):
            self.assertIsNone(late_successor(**dict(self.before, **update)))

    def test_no_credit_for_missing_or_reordered_inputs(self):
        t = self.slot
        for update in (dict(ack=None), dict(ack=[5, 100, True, t+1]), dict(now=t+18_000_000),
                       dict(previous=(1, t, 10, 5, PendingReceipt(10, t+1))),
                       dict(previous=(1, t, 10, 5, PendingReceipt(11, t+7_000_000))),
                       dict(previous=(1, t, 10, 5, None))):
            with self.subTest(update=update):
                self.assertIs(ordered_grid_pose(**dict(self.options, **update)), self.current)
        for at in (t, t+7_000_001, t+11_000_000):
            frames = self.frames.copy()
            frames[11] = (*frames[11][:-1], at)
            self.assertIs(ordered_grid_pose(**dict(self.options, frames=frames)), self.current)

    def test_independent_audit_binds_lookup_receipts_ack_and_dequeue(self):
        t = self.slot
        ack = self.options["ack"]
        prior = dict(slot=t, pose=self.before["pose"], received=self.before["received"],
                     latest_loc_frame=11, native_metric_ack=ack, scene=[1, 2, 5, 100])
        row = dict(pose=[1, 95, 11, self.frames[11][0]], native_metric_ack=ack, scene=prior["scene"],
                   raw_scene=[1, 95, 5, 100])
        first = dict(receipt=dict(end_ns=t+500_000, source_ns=self.frames[11][0]),
                     sent=dict(end_ns=t+7_000_000), tap_dequeue=dict(end_ns=t+700_000))
        later = dict(receipt=dict(end_ns=t+9_000_000, source_ns=t+8_000_000))
        self.assertTrue(prior_receipt_pair(prior, row, first, later))
        self.assertTrue(prior_receipt_pair(dict(prior, latest_loc_frame=10), row, first, later))
        self.assertFalse(prior_receipt_pair(dict(prior, latest_loc_frame=9), row, first, later))
        stale = dict(receipt=dict(end_ns=t+9_000_000, source_ns=t))
        self.assertFalse(prior_receipt_pair(prior, row, first, stale))
        for update in (dict(tap_dequeue=None), dict(tap_dequeue=dict(end_ns=t+8_000_000)),
                       dict(tap_dequeue=dict(end_ns=t+550_000)), dict(sent=dict(end_ns=t+9_000_000))):
            self.assertFalse(prior_receipt_pair(prior, row, dict(first, **update), later))
        for update in (dict(scene=None), dict(native_metric_ack=None)):
            self.assertFalse(prior_receipt_pair(prior, dict(row, **update), first, later))


if __name__ == "__main__":
    unittest.main()
