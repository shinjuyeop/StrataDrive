"""Run with the prepared --ordered-tap tree first on PYTHONPATH."""

import threading
import unittest
from types import SimpleNamespace

from audit_pose_pipeline import prior_receipt_pair
from live_planning import PendingPoses, ordered_grid_pose, project_live_pose
from m12_metric_capture import MetricSensors


class OrderedTap(unittest.TestCase):
    def setUp(self):
        t = self.slot = 1_000_000_000
        owner = ("run", 1, 8, 92, 11, 12, 95, 0., .4)
        self.frames = {11: (t - 12_000_000, "run", 1, 1, 92, t - 11_000_000),
                       12: (t - 2_000_000, "run", 1, 1, 92, t - 1_000_000)}
        self.scene = dict(stamp=[1, 95, 5, 100], status=1)
        self.pending = PendingPoses()
        samples = {}
        for n in (11, 12):
            stamp = 100 + (n - 5) * 10_000_000
            samples[n] = (stamp, (0.1, 0.2))
            pose = dict(stamp=[1, 95, n, stamp], status=1, sources=[stamp] * 3)
            self.current = (dict(pose=pose, scene=self.scene, capture_pose=None), samples.copy(), owner)
            self.pending.remember(self.current)
        self.args = dict(current=self.current, pending=self.pending, frames=self.frames, epoch=1, slot=t,
                         previous=(1, t - 10_000_000, 10, 5, None), arrival=(12, t - 600_000, (11, t - 3_000_000)),
                         publication=(12, t - 50_000), now=t + 1_000_000, ack=[5, 100, True, t - 20_000_000],
                         reference=[1, 10, 0, t - 10_000_000, t + 50_000_000, t - 8_000_000, 123, 4302],
                         request=[123, 4302, t + 40_000_000])

    def test_keeps_original_scene_localization_and_physical_timestamp(self):
        chosen = ordered_grid_pose(**self.args)
        self.assertIs(chosen[0]["scene"], self.scene)
        self.assertIs(chosen[0]["pose"], self.pending.items[11][0]["pose"])
        self.assertIs(chosen[1], self.current[1])
        self.assertEqual(project_live_pose(chosen, self.frames, 1, self.slot)["stamp"][3], self.frames[11][0])
        self.assertEqual(self.current[0]["pose"]["stamp"][2], 12)

    def test_requires_fresh_matching_request_and_consecutive_publications(self):
        t = self.slot
        for change in (dict(reference=None), dict(request=None), dict(request=[122, 4302, t + 40_000_000]),
                       dict(request=[123, 4301, t + 40_000_000]), dict(request=[123, 4302, t + 30_000_000]),
                       dict(now=t + 8_000_000), dict(ack=None), dict(ack=[5, 100, False, t - 20_000_000]),
                       dict(ack=[5, 100, True, t - 9_000_000]), dict(previous=(1, t - 10_000_000, 10, 4, None)),
                       dict(previous=(1, t - 10_000_000, 9, 5, None)), dict(pair_frame=11),
                       dict(arrival=(12, t - 600_000, (11, t - 10_000_000)))):
            with self.subTest(change=change):
                self.assertIs(ordered_grid_pose(**dict(self.args, **change)), self.current)
        self.frames[11] = (*self.frames[11][:-1], t - 9_999_999)
        self.assertIs(ordered_grid_pose(**self.args), self.current)

    def test_audit_binds_offer_ack_and_both_original_receipts(self):
        ref, ack = self.args["reference"], self.args["ack"]
        prior = dict(active_reference=ref, slot=ref[3], pose=[1, 95, 10], scene=5,
                     native_metric_ack=ack, active_offered=True)
        plan = dict(epoch=1, slot=self.slot, scene=5, raw_scene=self.scene["stamp"], native_metric_ack=ack,
                    prior_offer_expiry_ns=ref[4], controller_request=self.args["request"])
        first, second = (dict(receipt=dict(end_ns=self.frames[n][5])) for n in (11, 12))
        self.assertTrue(prior_receipt_pair(prior, plan, first, second))
        for change in (dict(controller_request=None), dict(native_metric_ack=None), dict(scene=6),
                       dict(prior_offer_expiry_ns=ref[4] + 1), dict(controller_request=[123, 4302, self.slot + 30_000_000])):
            self.assertFalse(prior_receipt_pair(prior, dict(plan, **change), first, second))
        self.assertFalse(prior_receipt_pair(prior, plan, second, first))
        self.assertFalse(prior_receipt_pair(dict(prior, active_offered=False), plan, first, second))


class GnssPhase(unittest.TestCase):
    def test_only_newer_observations_move_the_bounded_wait(self):
        sensors = SimpleNamespace(carla=SimpleNamespace(GeoLocation=lambda *p: p),
                                  map=SimpleNamespace(geolocation_to_transform=lambda p: SimpleNamespace(x=1, y=2)),
                                  condition=threading.Condition(), queue={"gnss": {}}, live_samples=None,
                                  gnss_phase=None, gnss_hz=20, gnss_period_frames=5)

        def receive(frame):
            MetricSensors.receive(sensors, "gnss", SimpleNamespace(frame=frame, timestamp=frame / 100,
                                                                 latitude=0., longitude=0., altitude=0.))

        receive(10)
        receive(14)
        receive(13)
        self.assertEqual(sensors.gnss_phase, 14)
        self.assertFalse(MetricSensors.awaiting_pose_sample(sensors, 15, True, False, 0, 1))
        self.assertTrue(MetricSensors.awaiting_pose_sample(sensors, 19, True, False, 0, 4_999_999))
        self.assertFalse(MetricSensors.awaiting_pose_sample(sensors, 19, True, False, 0, 5_000_000))
        self.assertFalse(MetricSensors.awaiting_pose_sample(sensors, 19, True, True, 0, 1))
        receive(14)
        self.assertEqual(sensors.error, "duplicate localization sample")


if __name__ == "__main__":
    unittest.main()
