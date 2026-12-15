"""Separate continuous physical control from a single planner's uninterrupted time."""
import unittest

from audit_active_plan import ActiveContinuity, AuthorityChanges
from audit_endurance_mission import Mission


class ActiveControlTest(unittest.TestCase):
    def setUp(self):
        self.control = ActiveContinuity("learned")
        self.changes = AuthorityChanges()

    def drive(self, n, model=4302, *, speed=.5, wall=None, plans=None, parents=None, phases=None):
        wall = n * 10_000_000 if wall is None else wall
        plans = plans or [(n, model)] * 3
        receipt = dict(frame=n, wall_applied_ns=wall, coil_bits=3,
                       original_actual=dict(admitted_actual=dict(normal=True, protection=False)),
                       physics=dict(body_forward_velocity_m_s=speed))
        if phases:
            phases.observe(receipt, "learned" if model else "classical")
        for plan in plans:
            self.changes.offered[plan] = (10 if plan[1] else 4, False)
        self.changes.observe_frame(n, wall, abs(speed), plans, receipt)
        self.control.observe(receipt, plans, parents or [(n, wall)] * 3, phases)

    def result(self, ms=20, protected=0):
        return self.control.result(ms, protected, self.changes)

    def test_valid_fallback_does_not_reset_the_band(self):
        self.drive(1)
        self.drive(2, 0)
        self.drive(3)
        self.assertTrue(self.result()["passed"])
        self.assertEqual(self.result()["band"], dict(first_frame=1, last_frame=3,
                         learned_frames=2, classical_frames=1, elapsed_ns=20_000_000))
        self.assertFalse(self.result(21)["passed"])
        self.assertFalse(self.result(protected=1)["passed"])

    def test_recovery_requires_real_same_model_moving_frames(self):
        for option in ("no_return", "wrong_model", "stopped", "skipped"):
            with self.subTest(option=option):
                self.setUp()
                for i in range(1, 4):
                    self.drive(i)
                self.drive(4, 0)
                if option != "no_return":
                    self.drive(6 if option == "skipped" else 5, 4204 if option == "wrong_model" else 4302,
                               speed=0 if option == "stopped" else .5)
                self.assertFalse(self.result()["passed"])

    def test_cannot_claim_a_classical_cruise_as_learned(self):
        for profile in ("learned", "classical"):
            self.control = ActiveContinuity(profile)
            for i in range(1, 4):
                self.drive(i, 0)
            self.drive(4, 0, speed=.4)
            self.assertEqual(self.result()["passed"], profile == "classical")

    def test_a_later_plateau_does_not_hide_physical_discontinuity(self):
        for bad in (dict(plans=[(1, 4302), (2, 4302), (2, 4302)]),
                    dict(plans=[(2, 0), (2, 4302), (2, 4302)]),
                    dict(parents=[(1, 10), (1, 10), (2, 10)]),
                    dict(parents=[(1, 10), (1, 11), (1, 11)]),
                    dict(wall=10_000_000), dict(wall=35_000_001)):
            with self.subTest(bad=bad):
                self.setUp()
                self.drive(1)
                self.drive(2, **bad)
                for i in range(3, 7):
                    self.drive(i)
                self.assertFalse(self.result()["passed"])

    def test_short_speed_segments_are_never_summed(self):
        for i in range(1, 6):
            self.drive(i, speed=.449 if i == 3 else .55)
        self.assertFalse(self.result()["passed"])
        self.assertEqual(self.result()["target_band_s"], .01)

    def test_restart_does_not_credit_initial_cruise_or_an_unrelated_late_band(self):
        class Clock:
            def bounds(self, wall):
                return wall, wall

        phases = Mission(Clock(), 0, "learned", allow_fallback=True)
        for n in range(1, 5700):
            self.drive(n, 0 if 4200 <= n < 4210 else 4302,
                       speed=.4 if n == 4400 else .5, phases=phases)
        result = self.result(9990)
        self.assertTrue(result["passed"])
        self.assertEqual(result["band"]["first_frame"], 3400)
        self.assertEqual(result["band"]["last_frame"], 4399)
        self.assertEqual(result["band"]["classical_frames"], 10)
        self.assertEqual(phases.interruptions, 0)
        self.assertFalse(self.result(10000)["passed"])
