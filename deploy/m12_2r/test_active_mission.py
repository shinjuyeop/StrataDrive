"""Active authority must survive the whole speed-change mission."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_endurance_mission import Mission, mission_origin


class Clock:
    def __init__(self, uncertainty_ns=0):
        self.uncertainty_ns = uncertainty_ns

    def bounds(self, wall):
        return wall - self.uncertainty_ns, wall + self.uncertainty_ns


class ActiveMission(unittest.TestCase):
    def drive(self, *, mode="classical", through=45000, uncertainty=0, change=None):
        origin = 1_000_000_000
        mission = Mission(Clock(uncertainty), origin, mode)
        for ms in range(7000, through + 1, 20):
            speed = .5 if ms < 10000 or ms >= 34000 else .3 if ms < 22000 else 0.
            actual = dict(normal=True, protection=False, pressure_pa=100000 if speed == 0 else 0,
                          torque_nm=0 if speed == 0 else 2)
            receipt = dict(frame=ms // 20, wall_applied_ns=origin + ms * 1_000_000, coil_bits=3,
                           original_actual=dict(admitted_actual=actual),
                           physics=dict(body_forward_velocity_m_s=speed))
            authority = change(ms, receipt, actual) if change else mode
            if authority != "skip":
                mission.observe(receipt, authority)
        return mission

    def test_only_count_from_the_restart_and_preserve_shadow_output(self):
        mission = self.drive()
        self.assertTrue(mission.result(11000)["passed"])
        self.assertEqual(mission.result()["restart_target_band_s"], 11)
        self.assertFalse(mission.result(11001)["passed"])
        shadow = self.drive(mode=None).result()
        self.assertEqual(set(shadow), {"passed", "uninterrupted_seconds"})
        self.assertEqual(shadow["uninterrupted_seconds"], mission.result()["uninterrupted_seconds"])

    def test_wrong_authority_between_windows_breaks_even_if_phases_pass(self):
        for wrong in ("mixed", "learned", "skip"):
            with self.subTest(wrong=wrong):
                run = self.drive(change=lambda ms, *_: wrong if ms == 16000 else "classical")
                result = run.result(10000)
                self.assertGreater(min(result["uninterrupted_seconds"].values()), 2)
                self.assertGreater(result["interruptions"], 0)
                self.assertFalse(result["passed"])

    def test_hold_requires_drive_braking_and_zero_torque(self):
        lost = self.drive(change=lambda ms, *_: "mixed" if ms == 32500 else "classical")
        self.assertLess(lost.result()["uninterrupted_seconds"]["hold"], 2)
        for key, value in (("torque_nm", 1.01), ("pressure_pa", 99999), ("protection", True),
                           ("normal", False), ("coil_bits", 8), ("body_forward_velocity_m_s", -.011)):
            def change(ms, receipt, actual):
                if ms == 32500:
                    target = actual if key in actual else receipt if key == "coil_bits" else receipt["physics"]
                    target[key] = value
                return "classical"

            with self.subTest(key=key):
                self.assertFalse(self.drive(change=change).result()["passed"])

    def test_later_cruise_cannot_replace_broken_restart(self):
        def change(ms, receipt, _):
            if ms == 44000:
                receipt["physics"]["body_forward_velocity_m_s"] = .4
            return "classical"

        result = self.drive(change=change, through=60000).result(11000)
        self.assertFalse(result["passed"])
        self.assertEqual(result["restart_target_band_s"], 9.98)

    def test_local_protection_cannot_pass_after_peer_clock_ends(self):
        run = self.drive(mode=None)
        run.clock = None  # no NX exchange is available for the local tail
        run.observe(dict(frame=2251, wall_applied_ns=46_020_000_000, coil_bits=8,
                         original_actual=dict(admitted_actual=dict(normal=False, protection=True)),
                         physics=dict(body_forward_velocity_m_s=0)))
        self.assertFalse(run.result()["passed"])
        self.assertGreater(min(run.result()["uninterrupted_seconds"].values()), 2)

    def test_clock_interval_must_fit_and_wall_gaps_must_be_bounded(self):
        self.assertFalse(self.drive(uncertainty=500_000_000).result()["passed"])
        for delta, passed in ((5_000_000, True), (5_000_001, False), (-20_000_000, False)):
            def change(ms, receipt, _):
                if ms >= 12000:
                    receipt["wall_applied_ns"] += delta
                return "classical"

            with self.subTest(delta=delta):
                self.assertEqual(self.drive(change=change).result()["passed"], passed)

    def test_one_original_mission_event_required(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "nx").mkdir()
            for values in ([], [0], [1, 1], [1, 2], [1]):
                (root / "nx/central-1.events.csv").write_text(
                    "event,value\n" + "".join(f"carla-endurance-start,{v}\n" for v in values))
                if values == [1]:
                    self.assertEqual(mission_origin(root), 1)
                else:
                    with self.assertRaises(ValueError):
                        mission_origin(root)
