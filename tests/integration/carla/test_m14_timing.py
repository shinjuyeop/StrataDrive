"""Reject expired or impossible M14 control timings."""
import unittest

from audit_m14_timing import stages, summary


class TimingTest(unittest.TestCase):
    def test_requires_validity_through_end(self):
        pair = dict(source_ns=10, barrier_source_ns=50)
        self.assertEqual(stages(pair, 60, 80, 90, 100, 101)['capture_to_physics'], 80)
        for args in [(60, 80, 90, 100, 100), (49, 80, 90, 100, 101),
                     (60, 80, 90, 100, 200000011), (60, 80, 79, 100, 101)]:
            with self.assertRaises(ValueError):
                stages(pair, *args)

    def test_quantiles_use_measured_durations(self):
        result = summary([i*1000000 for i in range(20, 0, -1)])
        self.assertEqual((result['n'], result['p50'], result['p95']), (20, 10, 19))
        with self.assertRaises(ValueError):
            summary([-1, 0])


if __name__ == '__main__':
    unittest.main()
