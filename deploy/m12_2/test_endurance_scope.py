"""The registered distributed endurance request must keep its approved scope."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from control import native_args
from physical_ai.perception.async_native_2k_v1 import MODEL_SHA256


class EnduranceScopeTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.route = root / "route.txt"
        self.depth = root / "depth.bgra"
        self.args = SimpleNamespace(native=root / "native", learned=root / "model")
        self.config = dict(case="endurance-5", actor=1, ticks=30000, planner="learned", speed_cap_mps=.5,
                           fault="none", route="PROFILE M11-3\n0 0\n1 0\n", model_sha256=MODEL_SHA256,
                           loc_profile="m11:control 0 0 1.388", wider=False)

    def test_registered_durations_at_low_speed(self):
        for minutes in (1, 5, 15, 30):
            with self.subTest(minutes=minutes):
                config = self.config | dict(case=f"endurance-{minutes}", ticks=minutes * 6000,
                                            cruise_reference=minutes == 1)
                command = native_args(self.args, config, self.route, self.depth)
                self.assertEqual(command[command.index("--sim-horizon-ms") + 1], str(minutes * 60000))
                self.assertEqual(self.route.read_text(), config["route"])

    def test_requires_exact_case_horizon_cap_and_planner(self):
        for change in (dict(case=None), dict(ticks=30001), dict(speed_cap_mps=2),
                       dict(case="endurance-15"), dict(planner="classical"), dict(fault="timeout")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                native_args(self.args, self.config | change, self.route, self.depth)

    def test_keeps_legacy_thirty_second_default(self):
        old = self.config | dict(case=None, ticks=3000)
        del old["speed_cap_mps"], old["planner"]
        command = native_args(self.args, old, self.route, self.depth)
        self.assertEqual(command[command.index("--sim-horizon-ms") + 1], "30000")
        self.assertIn("--learned-control", command)

    def test_classical_cruise_candidate_uses_the_same_bound(self):
        config = self.config | dict(planner="classical", cruise_reference=True)
        command = native_args(self.args, config, self.route, self.depth)
        self.assertEqual(command[command.index("--sim-horizon-ms") + 1], "300000")
        self.assertNotIn("--learned-control", command)
        with self.assertRaises(ValueError):
            native_args(self.args, config | dict(case=None, ticks=3000), self.route, self.depth)
