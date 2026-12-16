"""A duration from another barrier must never be used for the residual."""
import unittest

from audit_m14_exchange import DOMAIN, joined


class ExchangeTest(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(index=i, frame=10+i, wall_native_begin_ns=0, wall_control_begin_ns=1,
                          wall_control_end_ns=11, wall_native_end_ns=20,
                          native=dict(now_ns=i+50, next_frame=11+i)) for i in range(2)]
        self.controls = [dict(frame=i+10, source_ns=i+50, clock=DOMAIN, application=42,
                              authority='native-proof-only', target_native_ns=7) for i in range(2)]
        self.controls.append(dict(native_exit=0))

    def test_control_duration_is_paired_before_percentiles(self):
        data = list(joined(self.rows, self.controls, 1))
        self.assertEqual(data[1][1], dict(exchange=10, orin=7, outside=3))

    def test_rejects_wrong_source_or_impossible_duration(self):
        for change in [dict(source_ns=50), dict(frame=10), dict(clock=1), dict(application=41),
                       dict(authority='none'), dict(target_native_ns=11), dict(target_native_ns=0)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                list(joined(self.rows, [self.controls[0], dict(self.controls[1], **change), self.controls[2]], 1))

    def test_rejects_incomplete_and_extra_controls(self):
        for values in [self.controls[:1], self.controls[:2], self.controls+[{}],
                       self.controls[:2]+[dict(native_exit=1)]]:
            with self.assertRaises(ValueError):
                list(joined(self.rows, values, 1))
