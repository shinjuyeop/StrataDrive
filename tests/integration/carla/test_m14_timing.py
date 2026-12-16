"""Reject expired or impossible M14 control timings."""
import unittest

from audit_m14_timing import distributed_stages, stages, summary


class TimingTest(unittest.TestCase):
    def test_requires_validity_through_end(self):
        pair = dict(source_ns=10, barrier_source_ns=50)
        self.assertEqual(stages(pair, 60, 80, 90, 100, 101)['capture_to_physics'], 80)
        for args in [(60, 80, 90, 100, 100), (49, 80, 90, 100, 101),
                     (60, 80, 90, 100, 200000011), (60, 80, 79, 100, 101)]:
            with self.assertRaises(ValueError):
                stages(pair, *args)

    def test_camera_uses_matching_pixels_and_clock_local_durations(self):
        nx = dict(receive_ns=9010, verified_ns=9020, result_ns=9040, infer_stages_ns=[2, 10, 1, 14])
        stamp = dict(frame=10, source_ns=1, barrier_frame=14, barrier_ns=2, authority='sensor-only',
                     rgb_sensor=3, depth_sensor=4)
        remote = dict(frame=10, source_ns=1, capture=stamp, nx=nx, host_compress_ns=[4, 6],
                      host_request_ack_ns=40, host_total_ns=50, rgb_sha256='rgb', depth_sha256='depth')
        row = dict(frame=10, source_ns=1, barrier_frame=14, barrier_source_ns=2, rgb_sensor=3, depth_sensor=4,
                   rgb=dict(sha256='rgb'), depth=dict(sha256='depth'), distributed_camera=remote,
                   inference_begin_wall_ns=100, completed_wall_ns=151)
        stages = distributed_stages(row)
        self.assertEqual(stages['nx_processing_remainder'], 6)
        self.assertEqual(stages['nx_receive_to_result'], 30)
        for obj, key, value in ((nx, 'verified_ns', 9009), (nx, 'result_ns', 9033),
                                (remote, 'host_total_ns', 51), (remote, 'rgb_sha256', 'different'),
                                (stamp, 'frame', 9), (stamp, 'authority', 'control')):
            original = obj[key]
            obj[key] = value
            with self.assertRaises(ValueError):
                distributed_stages(row)
            obj[key] = original

    def test_quantiles_use_measured_durations(self):
        result = summary([i*1000000 for i in range(20, 0, -1)])
        self.assertEqual((result['n'], result['p50'], result['p95']), (20, 10, 19))
        with self.assertRaises(ValueError):
            summary([-1, 0])


if __name__ == '__main__':
    unittest.main()
