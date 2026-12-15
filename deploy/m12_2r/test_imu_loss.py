import unittest

from audit_imu_loss import check_drops


class ImuLossTest(unittest.TestCase):
    def setUp(self):
        self.receipts = {i: dict(simulation_end_seconds=i / 100, wall_applied_ns=100 * i)
                         for i in range(21, 25)}
        self.drops = [dict(callback=i-20, frame=i, source_ns=i * 10_000_000,
                           arrived_ns=i * 100 + 3, dropped_ns=i * 100 + 5,
                           accel_x=0.3, yaw_rate=-0.05) for i in (23, 24)]

    def test_bound_first_loss_in_original_callback_clock(self):
        self.assertEqual(check_drops(self.drops, 2, self.receipts), (23, 2303, 2305))

    def test_reject_missing_or_mismatched_interruption(self):
        for after, drops in ((0, self.drops), (1, self.drops), (2, []), (2, self.drops[:1])):
            with self.subTest(after=after, drops=drops), self.assertRaises(ValueError):
                check_drops(drops, after, self.receipts)
        for bad in (dict(callback=5), dict(frame=25), dict(arrived_ns=2299), dict(dropped_ns=2402),
                    dict(source_ns=240_000_003), dict(accel_x=float("nan")), dict(yaw_rate=float("inf"))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_drops([self.drops[0], dict(self.drops[1], **bad)], 2, self.receipts)
