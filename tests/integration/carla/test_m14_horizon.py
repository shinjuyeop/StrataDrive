import unittest
from deploy.m12_2r.measure_horizon import join


class HorizonEvidence(unittest.TestCase):
    def setUp(self):
        common = dict(session=1, run="test", ego=1, rgb_sensor=2, depth_sensor=3,
                      frame=14, source_ns=7, pair_callback_ns=10_000_000)
        hashes = dict(rgb_sha256="01"*32, depth_sha256="02"*32)
        self.pair = dict(common, **hashes, width=2560, height=1536, detector_shape=[960, 576],
                         sampling="horizon-half-v1", original_color_sha256="03"*32)
        self.obs = dict(common, model_sha256="04"*32, physics_acquired_end_ns=1_000_000,
                        ack_ns=102_000_000, fresh=False, planner_scene_available=True)
        self.packet = dict(hashes, model_sha256="04"*32, seq=1, frame=14, source_ns=7,
                           host_send_start_ns=11_000_000, compress_ns=[2_000_000, 4_000_000],
                           host_ready_wait_ns=1_000_000, rx_to_pair_ns=41_000_000,
                           inference_stages_ns=[1, 2, 3, 6], nx_metric_ns=1_000_000)

    def measure(self):
        return join([self.pair], [self.obs], [self.packet])

    def test_send_clocks_and_freshness_are_independent(self):
        joined = self.measure()
        self.assertEqual((joined["fresh"], joined["available"]), (0, 1))
        self.assertEqual(joined["ms"]["verified_ack"]["p95"], 101)
        self.assertEqual(joined["ms"]["first_send"]["p95"], 17)
        self.packet["host_first_send_ns"] = 14_000_000
        self.assertEqual(self.measure()["ms"]["first_send"]["p95"], 13)

    def test_mismatched_evidence(self):
        for change in (dict(frame=15), dict(depth_sha256="01"*32), dict(seq=2),
                       dict(model_sha256="00"*32), dict(host_first_send_ns=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                join([self.pair], [self.obs], [dict(self.packet, **change)])
        with self.assertRaises(ValueError):
            join([self.pair], [], [self.packet])
        with self.assertRaises(ValueError):
            join([self.pair]*2, [self.obs]*2, [self.packet, dict(self.packet, seq=2)])


if __name__ == "__main__":
    unittest.main()
