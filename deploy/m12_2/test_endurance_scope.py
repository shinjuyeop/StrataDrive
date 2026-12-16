"""The registered distributed endurance request must keep its approved scope."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from control import native_args
from physical_ai.perception.async_native_2k_v1 import MODEL_SHA256


class EnduranceScopeTest(unittest.TestCase):
    def test_s01_requires_frozen_route_and_classical_scope(self):
        import json
        root = Path(__file__).resolve().parents[2]
        route = root/'tests/integration/carla/scenarios/m8_straight30_v1.json'
        points = json.loads(route.read_text())['points']
        body = 'PROFILE M14-1-S01\n' + ''.join(f"{p['x']:.17g} {-p['y']:.17g}\n" for p in points)
        fixture = self.config | dict(case='s01-20', route=body, ticks=4500, planner='classical',
                                     speed_cap_mps=20/3.6, wider=True, cruise_reference=False, gnss_hz=20,
                                     loc_profile='m11:control 0 -0.00034114037011968905 0.40000000000000002')
        cmd = native_args(self.args, fixture, self.route, self.depth)
        self.assertEqual(cmd[cmd.index('--sim-horizon-ms')+1], '45000')
        self.assertNotIn('--learned-control', cmd)
        for change in [dict(planner='learned'), dict(gnss_hz=10), dict(loc_profile=self.config['loc_profile']),
                       dict(speed_cap_mps=2.), dict(wider=False), dict(ticks=3000), dict(route=body[:-8]),
                       dict(cruise_reference=True), dict(case='f01'), dict(fault='timeout')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                native_args(self.args, fixture | change, self.route, self.depth)

    def test_extended_straight_cannot_inherit_short_route_or_camera_count(self):
        import json
        from wire import S01, straight_scope
        root = Path(__file__).resolve().parents[2]
        route = root/'tests/integration/carla/scenarios/m14_straight40_v1.json'
        points = json.loads(route.read_text())['points']
        body = 'PROFILE M14-2-S01\n' + ''.join(f"{p['x']:.17g} {-p['y']:.17g}\n" for p in points)
        fixture = self.config | dict(case='s01-40', route=body, ticks=8000, planner='classical',
                                     speed_cap_mps=40/3.6, wider=True, cruise_reference=False, gnss_hz=20,
                                     loc_profile='m11:control 0 -0.00034114037011968905 0.40000000000000002')
        cmd = native_args(self.args, fixture, self.route, self.depth)
        self.assertEqual(cmd[cmd.index('--sim-horizon-ms')+1], '80000')
        self.assertEqual(S01[straight_scope('s01-40')].ticks, 8000)
        self.assertEqual(straight_scope('1'), 's01-20')
        self.assertIsNone(straight_scope('0'))
        with self.assertRaises(ValueError):
            straight_scope('s01-40-car')
        for change in [dict(case='s01-20'), dict(case='s01-40-car'), dict(gnss_hz=10),
                       dict(speed_cap_mps=20/3.6), dict(ticks=4500), dict(route=body[:-8]),
                       dict(wider=False), dict(planner='learned')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                native_args(self.args, fixture | change, self.route, self.depth)

    def test_flat_road_has_a_separate_signed_heading_and_full_route(self):
        body = 'PROFILE M14-3-FLAT\n' + ''.join(f"{25+.5*n:.17g} -1.8\n" for n in range(2001))
        fixture = self.config | dict(case='flat-60', route=body, ticks=8000, planner='classical',
                                     speed_cap_mps=60/3.6, wider=True, cruise_reference=False, gnss_hz=20,
                                     loc_profile='m11:control 0 -0 0.40000000000000002')
        cmd = native_args(self.args, fixture, self.route, self.depth)
        self.assertEqual(cmd[cmd.index('--sim-horizon-ms')+1], '80000')
        self.assertEqual(self.route.read_text(), body)
        for change in [dict(case='s01-40'), dict(case='flat-60-car'), dict(gnss_hz=10), dict(fault='timeout'),
                       dict(speed_cap_mps=40/3.6), dict(ticks=4500), dict(route=body.replace('500 -1.8', '500 -1.7')),
                       dict(wider=False), dict(planner='learned'), dict(cruise_reference=True),
                       dict(loc_profile='m11:control 0 -0.00034114037011968905 0.40000000000000002')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                native_args(self.args, fixture | change, self.route, self.depth)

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
