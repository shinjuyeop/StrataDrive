import unittest

from audit_active_plan import ActiveContinuity, AuthorityChanges, verified_moving_timeout


class AuthorityChangesTest(unittest.TestCase):
    def setUp(self):
        self.trace = AuthorityChanges()
        self.learned = (1, 4302)
        self.fallback = (2, 0)
        self.recovered = (3, 4302)
        self.event = dict(slot=123, learned_status=4, fixed_live_decision=True, moving_timeout=True)
        self.receipt = dict(nx_apply_earliest_ns=19_000_123, nx_apply_latest_ns=20_000_123)
        self.trace.observe_slot(self.event)
        self.trace.offered = {self.learned: (0, False), self.fallback: (4, True),
                              self.recovered: (0, False)}

    def observe(self, frame, plan, speed=.25):
        self.trace.observe_frame(frame, frame * 10_000_000, speed, [plan] * 3, self.receipt)

    def test_verified_stop_after_fallback_does_not_count_as_recovery(self):
        self.observe(1, self.learned)
        self.observe(2, self.fallback)
        self.observe(3, self.fallback)
        stop = dict(frame=4, wall_applied_ns=40_000_000, nx_apply_earliest_ns=38_000_000,
                    nx_apply_latest_ns=39_000_000)
        self.trace.observe_stop(stop, 36_000_000, 3)
        entry, = self.trace.transitions
        self.assertEqual(entry["normal_stop_handover"], dict(
            frame=4, request_ns=36_000_000, previous_frame=3, interval_ns=10_000_000, classical_frames=2))
        self.assertIsNone(entry["recovered_frame"])
        self.assertEqual(self.trace.result()["moving_recoveries"], 0)
        self.assertFalse(verified_moving_timeout(dict(authority_changes=self.trace.result())))
        result = ActiveContinuity("learned").result(None, 0, self.trace)
        self.assertEqual(result["errors"], {"unrecovered_fallback": 1})

    def test_incomplete_or_nonadjacent_stop_is_not_a_handover(self):
        self.observe(1, self.learned)
        self.observe(2, self.fallback)
        stop = dict(frame=3, wall_applied_ns=30_000_000, nx_apply_earliest_ns=28_000_000,
                    nx_apply_latest_ns=29_000_000)
        for row, request, roles in ((stop, None, 3), (stop, 27_000_000, 2), (stop, 28_000_001, 3),
                                    (dict(stop, frame=4), 27_000_000, 3),
                                    (dict(stop, wall_applied_ns=45_000_001), 27_000_000, 3),
                                    (dict(stop, nx_apply_latest_ns=25_000_000), 27_000_000, 3)):
            self.trace.observe_stop(row, request, roles)
            self.assertNotIn("normal_stop_handover", self.trace.transitions[-1])
        self.observe(3, self.recovered)
        self.trace.observe_stop(dict(stop, frame=4, wall_applied_ns=40_000_000), 27_000_000, 3)
        self.assertNotIn("normal_stop_handover", self.trace.transitions[-1])

    def test_injection_requires_physical_fallback_and_recovery(self):
        self.observe(1, self.learned)
        self.assertIsNone(self.trace.result()["injection"]["fallback_frame"])
        self.observe(2, self.fallback)
        self.assertFalse(verified_moving_timeout(dict(authority_changes=self.trace.result())))
        self.observe(3, self.fallback)
        self.observe(4, self.recovered)
        report = self.trace.result()
        self.assertEqual(report["moving_fallbacks_by_first_applied_status"], {"injected_timeout": 1})
        self.assertEqual(report["moving_recoveries"], 1)
        self.assertTrue(verified_moving_timeout(dict(authority_changes=report, physical={})))
        self.assertFalse(verified_moving_timeout(dict(authority_changes=report,
                                                     physical={"protected_frames": 1})))
        self.assertEqual(report["injection"], dict(slot_ns=123, fallback_frame=2, prior_model=4302,
                                                  speed_m_s=.25, recovered_frame=4, recovered_model=4302,
                                                  classical_span_ns=20_000_000,
                                                  slot_to_apply_ns=[19_000_000, 20_000_000]))

    def test_discontinuous_or_mixed_frames_do_not_show_recovery(self):
        self.observe(1, self.learned)
        self.observe(2, self.fallback)
        self.observe(4, self.recovered)
        self.trace.observe_frame(5, 50_000_000, .25, [self.learned, self.fallback, self.learned],
                                 self.receipt)
        self.observe(6, self.fallback)
        self.observe(7, self.recovered)
        self.observe(8, self.fallback, .05)
        self.observe(9, self.recovered)
        self.assertEqual(self.trace.result()["moving_recoveries"], 0)
        self.assertIsNone(self.trace.result()["injection"]["recovered_frame"])

    def test_multiple_or_unobserved_injections_fail_audit(self):
        with self.assertRaises(ValueError):
            self.trace.observe_slot(self.event)
        with self.assertRaises(ValueError):
            AuthorityChanges().observe_slot(dict(self.event, learned_status=0))

    def test_recovery_must_use_the_original_model(self):
        other = (4, 4204)
        self.trace.offered[other] = (0, False)
        self.observe(1, self.learned)
        self.observe(2, self.fallback)
        self.observe(3, other)
        self.assertFalse(verified_moving_timeout(dict(authority_changes=self.trace.result(), physical={})))

    def test_only_the_first_applied_classical_plan_supplies_the_wait_limit(self):
        row = dict(learned_status=4, active_offered=True, slot=100_000_000, admission_ns=109_000_000,
                   pose_sources_ns=[89_000_000]*3, pose=[0, 0, 0, 89_000_000],
                   force=[0, 0, 0, 160_000_000], scene_expiry=160_000_000,
                   active_reference=[0]*6+[2, 0], prior_offer_expiry_ns=0)
        self.trace.observe_slot(row)
        self.trace.observe_slot(dict(row, active_reference=[0]*6+[4, 0], prior_offer_expiry_ns=124_000_000))
        self.trace.offered[self.fallback] = (4, False)
        self.trace.offered[(4, 0)] = (4, False)
        self.observe(10, self.learned)
        self.observe(11, self.fallback)
        self.observe(12, (4, 0))
        self.observe(13, self.recovered)
        self.assertEqual(self.trace.transitions, [dict(frame=11, prior_model=4302, sequence=2,
                         cause="timeout", wait_limit="imu", recovered_frame=13, classical_span_ns=20_000_000)])
        self.observe(14, (4, 0))
        self.observe(16, self.recovered)
        self.assertEqual(self.trace.transitions[-1]["wait_limit"], "handover")
        self.assertIsNone(self.trace.transitions[-1]["recovered_frame"])

    def test_timeout_offer_limits_are_distinct_from_physical_fallbacks(self):
        row = dict(learned_status=4, active_offered=True, slot=100_000_000, admission_ns=109_000_000,
                   pose_sources_ns=[90_000_000]*3, pose=[0, 0, 0, 90_000_000],
                   force=[0, 0, 0, 160_000_000], scene_expiry=160_000_000,
                   prior_offer_expiry_ns=124_000_000)
        self.trace.observe_slot(row)
        self.trace.observe_slot(dict(row, prior_offer_expiry_ns=0))
        self.trace.observe_slot(dict(row, admission_ns=103_999_999))
        report = self.trace.result()
        self.assertEqual(report["timeout_offers_by_wait_limit"],
                         {"handover": 1, "slot+imu": 1, "before_limit": 1})
        self.assertFalse(report["moving_fallbacks_by_first_applied_status"])
