"""Negative cases for physical Active authority and normal-stop transitions."""
import unittest
from types import SimpleNamespace

from audit_active_plan import RestartBand, classical_input_window, stop_parent
from audit_route import active_sources


class ActiveEvidence(unittest.TestCase):
    def test_restart_distance_matches_credited_frames_and_earliest_role_expiry(self):
        band = RestartBand()
        phases = SimpleNamespace(band_since=100, restart_confirmed=False, restart_band=0)

        def step(number, x, y, margin):
            receipt = dict(frame=number, wall_applied_ns=number * 10, nx_apply_latest_ns=99,
                           physics=dict(body_world_position_m=[x, y, number], body_forward_velocity_m_s=.5))
            roles = [((7, 0), 12, 14, 11_000_000), ((7, 0), 12, 14, 10_000_099 + margin),
                     ((8 if number == 11 else 7, 0), 13 if number >= 11 else 12, 17, 12_000_000)]
            band.observe(phases, receipt, roles)

        step(10, 0, 0, 10)
        self.assertIsNone(band.best)
        phases.restart_confirmed, phases.restart_band = True, 10
        step(11, 3, 4, 2)
        phases.restart_band = 20
        step(12, 6, 8, 9)
        phases.band_since, phases.restart_confirmed = None, False
        step(13, 15, 15, 1)
        phases.band_since = 140
        step(14, 50, 90, 1)
        self.assertEqual((band.best["first_frame"], band.best["last_frame"], band.best["frames"]), (10, 12, 3))
        self.assertEqual(band.best["distance_m"], 10)
        self.assertEqual(band.best["minimum_p05_interval_margin_ns"], 2)
        self.assertEqual(band.best["minimum_margin_frame"], 11)
        self.assertEqual(band.best["different_plan_frames"], 1)
        self.assertEqual(band.best["different_request_frames"], 2)
        self.assertEqual(band.best["different_command_frames"], 3)
        self.assertEqual(band.best["longest_different_plan_streak"], 1)
        self.assertEqual(band.best["max_command_source_skew_ns"], 3)
        with self.assertRaisesRegex(ValueError, "expired restart"):
            step(15, 50, 91, 0)
        with self.assertRaisesRegex(ValueError, "missing restart"):
            step(16, 50, 92, 1)

    def test_original_classical_window_before_native_release(self):
        release = 818155631527373
        deadline = release + 10_000_000
        def valid(imu, gnss, wheel, scene=deadline + 10_000_000, force=deadline + 1):
            return classical_input_window(release, release, [imu, gnss, wheel], scene, force)

        self.assertTrue(valid(deadline - 20_000_000, deadline - 149_999_999, deadline - 30_000_000))
        self.assertFalse(valid(818155617699706, release, release))
        self.assertFalse(valid(release, deadline - 150_000_000, release))
        self.assertFalse(valid(release, release, deadline - 30_000_001))
        self.assertFalse(valid(release, release, release + 1))
        self.assertFalse(valid(release, release, release, force=deadline))
        self.assertFalse(valid(release, release, release, scene=deadline + 9_999_999))

    @staticmethod
    def request(frame, stamp, plan, source, handoff=False):
        def row(kind, value, deadline):
            return dict(event="carla-ai-" + kind, value=value, deadline=deadline)
        return ([row("handoff", plan, source + 50)] if handoff else []) + [
            row("pose", frame, stamp), row("plan", plan, 0), row("request", source, source + 50)
        ]

    def test_repeated_pose_must_belong_to_a_witnessed_handoff(self):
        first = self.request(7, 20, 3, 30)
        handoff = self.request(7, 20, 4, 40, True)
        self.assertEqual(active_sources(first + handoff), [(7, 20), (7, 20)])
        self.assertFalse(active_sources(first + handoff[1:]))
        self.assertFalse(active_sources(first + handoff[:-1]))
        self.assertFalse(active_sources(handoff))
        self.assertFalse(active_sources(first + self.request(7, 20, 3, 40, True)))
        self.assertFalse(active_sources(first + self.request(7, 20, 4, 30, True)))
        handoff[0]["deadline"] -= 1
        self.assertFalse(active_sources(first + handoff))

    def test_missing_and_future_controller_inputs_rejected(self):
        first = self.request(7, 20, 3, 30)
        self.assertFalse(active_sources(first[1:]))
        self.assertFalse(active_sources(self.request(7, 31, 3, 30)))
        self.assertFalse(active_sources(first + self.request(8, 20, 4, 40)))
        self.assertFalse(active_sources(first + self.request(6, 19, 4, 40, True)))

    def test_normal_stop_requires_prior_root_and_nonpropulsive_drive_command(self):
        roots = {50_000_101: 100, 50_000_201: 200}
        self.assertTrue(stop_parent(roots, 120, 50_000_101, -1, 1, 2, 0))
        self.assertTrue(stop_parent(roots, 200, 50_000_201, 0, 1, 1, 1))
        for args in [(99, 50_000_101, -1, 1, 2, 0), (200, 501, -1, 1, 2, 0),
                     (120, 50_000_102, -1, 1, 2, 0), (210, 50_000_201, 0, 1, 2, .01),
                     (210, 50_000_201, 1, 1, 2, 0), (210, 50_000_201, -1, 0, 2, 0),
                     (210, 50_000_201, float("nan"), 1, 2, 0)]:
            with self.subTest(args=args):
                self.assertFalse(stop_parent(roots, *args))
