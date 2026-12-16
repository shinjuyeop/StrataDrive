"""M14-1 host fixture and independent score regression tests."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from m11_localization import configure
from m11_metric_camera import classical_case
from m14_straight20 import gnss_evidence, ground_support, normal_stop, tracking
from m8_route_contract import load_route


HERE = Path(__file__).resolve().parent
PROFILES = HERE.parents[2] / 'profiles'


class S01Profile(unittest.TestCase):
    def setUp(self):
        self.options = SimpleNamespace(
            classical=PROFILES/'m14-straight20-v1.json', metric_camera=['', 's01-20', '', ''],
            localization=[PROFILES/'m11-localization-v1.json', 'control', 'straight', '11'],
            ticks=4500, solver_work=True, cameras=True, simulation_continuous=True, localization_gnss_hz=10,
            classical_collection=False, classical_dropout=False, learned_control=None, learned_shadow=None,
            speed_loop=False, supervised_speed=False, propulsion_aware=False, localization_fault=None)
        self.route = load_route(HERE/'scenarios/m8_straight30_v1.json')

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_only_s01_can_select_the_high_speed_profile(self):
        config, route = configure(self.options, self.route)
        self.assertEqual((config['mode'], route['ticks'], len(route['points'])), ('control', 4500, 721))
        self.assertEqual(self.route['ticks'], 6000)
        self.assertEqual(config['profile']['gnss']['sensor_tick'], .099999)
        self.options.localization_gnss_hz = 20
        faster, _ = configure(self.options, self.route)
        self.assertEqual(faster['profile']['gnss']['sensor_tick'], .049999)
        with self.assertRaises(ValueError):
            configure(self.options, load_route(HERE/'scenarios/m8_curve30_v1.json'))
        for key, value in (('ticks', 6000), ('classical_collection', True), ('classical_dropout', True),
                           ('learned_shadow', 'manifest'), ('learned_control', 'manifest'),
                           ('classical', PROFILES/'m11-classical-v1.json')):
            with self.subTest(key=key), self.assertRaises(ValueError):
                classical_case(SimpleNamespace(**{**vars(self.options), key: value}))

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='remote')
    def test_distributed_requires_separate_qualification(self):
        with self.assertRaises(ValueError):
            classical_case(self.options)


class S01Sensors(unittest.TestCase):
    def test_sensor_period_is_verified_from_acquisition(self):
        settings = dict(seed=11, mode='control', route='straight',
                        sensors={'gnss': {'attributes': {'sensor_tick': '0.049999'}}},
                        profile={'gnss': {'sensor_tick': .049999}})
        rows = {i: dict(frame=i, timestamp=i/100, gnss=dict(frame=i, timestamp=i/100))
                for i in range(1, 4501, 5)}
        summary = gnss_evidence(settings, rows, [99_999_999], 1)
        self.assertEqual((summary['gnss_hz'], summary['fixes']), (20, 900))
        with self.assertRaises(ValueError):
            gnss_evidence(settings, rows, [150_000_000], 0)
        rows[21]['gnss']['frame'] = 16
        with self.assertRaises(ValueError):
            gnss_evidence(settings, rows, [0], 0)

    def test_declared_width_cannot_replace_observed_edges(self):
        corridor = [0, 4.9886322021484375, 5.9886322021484375, 27.988632202148438, 1.45, 161, 161]
        history = [dict(scene=dict(stamp=[42, 7, 16], corridor=corridor))]
        with patch('audit_m11_metric_world.read_pixels', return_value=bytes(2560*1536*4)):
            with self.assertRaisesRegex(ValueError, 'unsupported S01 edge'):
                ground_support(None, {16: {'depth': {}}}, history)


class S01Score(unittest.TestCase):
    def setUp(self):
        origin = 802_000_000
        self.trigger = origin + 29_740_000_000
        self.controls = []
        for i in range(1487):
            t = origin + i * 20_000_000
            self.controls.append(dict(sequence=i, release_ns=t, origin_ns=origin, expiry_ns=t+30_000_001,
                                      target_mps=min(20, max(0, (i-70)*.03))/3.6))
        self.rows = []
        for i in range(4501):
            now = i * 10_000_000
            j = (now-origin) // 20_000_000
            target = self.controls[j]['target_mps'] if 0 <= j < len(self.controls) else None
            stopped = now >= self.trigger + 6_000_000_000
            speed = target or (20/3.6 if now >= self.trigger and not stopped else 0)
            self.rows.append(dict(ns=now, frame=i, speed=speed, cross=0, heading_deg=0, selected_speed=target,
                                  normal=not stopped, normal_stop=stopped, rejection=0, stationary=stopped,
                                  stop_trigger_ns=self.trigger if now >= self.trigger else 0,
                                  confirmation_ns=self.trigger+6_060_000_000, handoff_ns=self.trigger+6_070_000_000,
                                  stop_state=5 if stopped else 1, stop_ack=stopped, progress=0))

    def test_full_window_and_transient(self):
        m = tracking(self.rows, self.controls)
        self.assertTrue(m['passed'])
        self.assertEqual(m['plateau_samples'], 200)
        self.rows[2060]['speed'] = 18.9/3.6  # First scored sample, no shifting after a late arrival.
        self.assertFalse(tracking(self.rows, self.controls)['passed'])
        self.rows[2060]['speed'] = 20/3.6
        self.rows[240]['speed'] = .5/3.6  # Launch spike, before settling.
        self.assertFalse(tracking(self.rows, self.controls)['passed'])

    def test_early_stop_and_expired_authority(self):
        self.controls[80]['expiry_ns'] -= 10_000_000
        self.assertFalse(tracking(self.rows, self.controls)['passed'])
        self.controls[80]['expiry_ns'] += 10_000_000
        self.rows[3000]['stop_trigger_ns'] = self.rows[3000]['ns']
        self.assertFalse(tracking(self.rows, self.controls)['passed'])

    def test_missing_state_or_shifted_release_is_rejected(self):
        with self.assertRaises(ValueError):
            tracking(self.rows[:2060] + self.rows[2061:], self.controls)
        self.controls[0]['release_ns'] += 1
        with self.assertRaises(ValueError):
            tracking(self.rows, self.controls)

    def test_standstill_alone_is_insufficient(self):
        evidence = dict(roots={0: dict(sequence=0, request_ns=self.trigger)},
                        brake=dict(applied_ns=self.trigger+25_000_000), span=60_000_000,
                        complete=self.trigger+6_100_000_000, power_off=True, fault=0)
        self.assertTrue(normal_stop(self.rows, self.trigger, **evidence)['passed'])
        for key, value in (('brake', None), ('power_off', False), ('fault', 1), ('span', 59_999_999),
                           ('complete', self.trigger+9_000_000_000)):
            with self.subTest(key=key):
                self.assertFalse(normal_stop(self.rows, self.trigger, **{**evidence, key: value})['passed'])


if __name__ == '__main__':
    unittest.main()
