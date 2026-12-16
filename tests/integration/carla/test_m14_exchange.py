"""A duration from another barrier must never be used for the residual."""
import unittest

from audit_m14_exchange import DOMAIN, joined, with_waits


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

    def test_stream_waits_match_host_revisions_and_fit_the_consuming_frame(self):
        plant = [dict(frame="11", revisions="1")]
        record = dict(frame="11", revisions="1", batch_ns="2", revise_ns="1", seal_ns="3")

        def measured(waits, host=plant):
            return list(with_waits(joined(self.rows, self.controls, 1), waits, host))

        frames = measured([record])
        self.assertNotIn("plant_wait", frames[0][1])
        self.assertEqual(frames[1][1]["plant_wait"], 6)
        self.assertEqual(frames[1][1]["other_orin"], 1)
        for change in [dict(frame="10"), dict(revisions="0"), dict(revise_ns="0"),
                       dict(batch_ns="-1"), dict(seal_ns="5"), dict(extra="1")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                measured([record | change])
        for waits, host in [([], plant), ([record], []), ([record]*2, plant), ([record], plant*2)]:
            with self.assertRaises(ValueError):
                measured(waits, host)
