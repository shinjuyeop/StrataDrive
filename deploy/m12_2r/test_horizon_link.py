from copy import deepcopy
import unittest

from audit_horizon_link import inspect


def snapshot(value):
    return dict(at_ns=value, sent=value*100, busy_us=value, retransmitted=value//3,
                window_us=0, buffer_us=0, rtt_us=45, cwnd=10, not_sent=200)


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(frame=i, rgb_bytes=70, depth_bytes=95, host_first_send_ns=i,
                          image_link=[snapshot(i+j) for j in range(3)]) for i in (0, 2)]

    def test_differences_not_cumulative_values(self):
        result = inspect(self.rows)
        self.assertEqual(result['totals']['sent'], 400)
        self.assertEqual(result['with_retransmit'], 1)
        self.assertEqual(result['totals']['retransmitted'], 1)

    def test_counter_reset_gap_and_time_inversion(self):
        for index, key, value in ((0, 'busy_us', 7), (1, 'at_ns', 5), (2, 'sent', 230)):
            rows = deepcopy(self.rows)
            rows[1]['image_link'][index][key] = value
            with self.assertRaises(ValueError):
                inspect(rows)

    def test_only_the_next_rgb_may_be_sent_before_the_prior_reply(self):
        rows = []
        for i in (0, 100):
            row = dict(host_first_send_ns=i-30 if i else 10, rgb_sent_ns=i+12, host_depth_send_ns=i+20,
                       send_to_verified_ack_ns=120 if i else 80, depth_bytes=500, rgb_bytes=200,
                       frame=i+1, image_link=[snapshot(i+j) for j in (0, 50, 100)],
                       rgb_link_at_ack=snapshot(i+95))
            rows.append(row)
        report = inspect(rows)
        self.assertEqual(report["overlap"], 1)
        self.assertEqual(report["depth_link"]["pairs"], 2)
        rows[1]["host_first_send_ns"] = 49
        with self.assertRaises(ValueError):
            inspect(rows)
        del rows[1]["rgb_link_at_ack"]
        with self.assertRaises(ValueError):
            inspect(rows)

    def test_missing_evidence(self):
        with self.assertRaises(ValueError):
            inspect([])
