"""Independent negative checks for complete functional loss records."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import unittest

from m11_metric_camera import classical_case
from m14_loss import loss_metrics


class LossEvidence(unittest.TestCase):
    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_injection_is_part_of_the_frozen_profile(self):
        for name, profile, key, change in [('s01-20-dropout', 'm14-dropout20-v1', 'dropout_ticks', [500,530]),
                                          ('s01-20-command-loss', 'm14-command-loss20-v1', 'front_command_loss_ms', 300),
                                          ('s01-40-command-loss', 'm14-command-loss40-v1', 'front_command_loss_ms', 24000),
                                          ('flat-60-command-loss', 'm14-command-loss60-v1', 'front_command_loss_ms', 44000)]:
            config = Path(__file__).resolve().parents[3]/'profiles'/(profile+'.json')
            options = SimpleNamespace(classical=config, metric_camera=['', name, '', ''], ticks=4500 if name.startswith('s01-20') else 8000,
                                      localization_gnss_hz=20,
                                      classical_collection=False, classical_dropout=False, learned_control=None,
                                      learned_shadow=None)
            raw = json.loads(config.read_text())
            self.assertEqual(classical_case(options)[key], raw['cases'][name][key])
            raw['cases'][name][key] = change
            with patch.object(Path, 'read_text', return_value=json.dumps(raw)), self.assertRaises(ValueError):
                classical_case(options)

    def setUp(self):
        self.pairs = {i: dict(barrier_frame=i+4) for i in range(0, 4500, 10)}
        self.history = [dict(reason=0, scene=dict(times=[23_940_000_000, 24_100_000_000]))]
        self.rows = [dict(ns=i*10_000_000, frame=i, pressure_pa=1e6 if i >= 2420 else 0, progress=i/20,
                          drive_torque_nm=0, speed=20/3.6 if i < 2650 else 0, stationary=i >= 2650,
                          stop_trigger_ns=0, protection_detection_ns=24_100_000_000 if i >= 2410 else 0,
                          normal=i < 2410, normal_stop=False, protection=i>=2410, rejection=3)
                     for i in range(4501)]

    def evaluate(self, omitted=(2404,2414,2424)):
        case = 's01-20-dropout' if omitted else 's01-20-command-loss'
        return loss_metrics(case, self.rows, [dict(origin_ns=0)], self.pairs, self.history, list(omitted))

    def test_dropout_requires_resumption_latching_and_physical_stop(self):
        self.assertTrue(self.evaluate()['passed'])
        with self.assertRaises(ValueError):
            self.evaluate((2404,2424,2434))
        for index, change in [(2300, dict(speed=4)), (2850, dict(normal=True)),
                              (2780, dict(protection=False)), (2410, dict(rejection=0)),
                              (4499, dict(stationary=False)), (3421, dict(stop_trigger_ns=5))]:
            with patch.dict(self.rows[index], change):
                self.assertFalse(self.evaluate()['passed'])
        for r in self.rows[2420:2434]:
            r['drive_torque_nm'] = 5
        self.assertFalse(self.evaluate()['passed'])

    def test_high_speed_fault_requires_its_own_window(self):
        for case, begin, limit in [('s01-40-dropout', 4400, 40), ('flat-60-dropout', 6000, 60)]:
            series = []
            detected = (begin+10)*10_000_000
            for i in range(8001):
                point = self.rows[min(4500, max(0, i-begin+2400))]
                series.append(dict(point, ns=i*10_000_000, frame=i,
                                   speed=0 if point['stationary'] else (limit-.36)/3.6,
                                   protection_detection_ns=detected if i >= begin+10 else 0))
            pairs = {i: dict(barrier_frame=i+4) for i in range(0, 8000, 10)}
            history = [dict(reason=0, scene=dict(times=[detected-160_000_000, detected]))]
            def measure(omitted):
                return loss_metrics(case, series, [dict(origin_ns=0)], pairs, history, omitted)
            missed = [begin+offset for offset in (4, 14, 24)]
            self.assertTrue(measure(missed)['passed'])
            with self.assertRaises(ValueError):
                measure([2404, 2414, 2424])
            with patch.dict(series[begin-100], speed=20/3.6):
                self.assertFalse(measure(missed)['passed'])
            with patch.dict(series[begin-106], speed=(limit+.01)/3.6):
                self.assertFalse(measure(missed)['passed'])

    def test_a_brief_zero_crossing_is_not_confirmed_standstill(self):
        for r in self.rows[2653:2679]:
            r.update(stationary=False, speed=-.0015)
        result = self.evaluate()
        self.assertTrue(result['passed'])
        self.assertAlmostEqual(result['first_stationary_sample_s'], 2.40)
        self.assertAlmostEqual(result['standstill_s'], 2.69)
        with patch.dict(self.rows[2654], speed=.06):
            self.assertFalse(self.evaluate()['passed'])
        with patch.dict(self.rows[2686], stationary=False, speed=.0011):
            self.assertFalse(self.evaluate()['passed'])

    def test_command_loss_keeps_control_origin_separate_from_camera_clock(self):
        pairs = {i: dict(barrier_frame=i+4) for i in range(0, 8000, 10)}
        for road, at, target in [('s01-40', 4400, 40), ('flat-60', 6000, 60)]:
            start = at+140
            rows = []
            for i in range(8001):
                point = self.rows[min(4500, max(0, i-start+2400))]
                rows.append(dict(point, ns=i*10_000_000, frame=i,
                                 speed=0 if point['stationary'] else (target-.2)/3.6,
                                 protection_detection_ns=(start+10)*10_000_000 if i>=start+10 else 0,
                                 front_loss_ns=start*10_000_000 if i>=start else 0,
                                 rejection=0, omissions=int(i>=start)))
            def evaluate(origin):
                return loss_metrics(road+'-command-loss', rows, [dict(origin_ns=origin)],
                                    pairs, self.history, [])['passed']
            self.assertTrue(evaluate(1_400_000_000))
            self.assertFalse(evaluate(0))
            with patch.dict(rows[start+10], omissions=0):
                self.assertFalse(evaluate(1_400_000_000))

    def test_short_final_hold_or_late_resumption_is_not_a_stop(self):
        for r in self.rows[2650:4401]:
            r.update(stationary=False, speed=.002)
        self.assertFalse(self.evaluate()['passed'])

    def test_command_loss_requires_omissions_on_the_declared_link(self):
        for row in self.rows:
            row.update(rejection=0, front_loss_ns=24_000_000_000 if row['frame'] >= 2400 else 0,
                       omissions=int(row['frame'] >= 2400))
        self.assertTrue(self.evaluate(())['passed'])
        for index, change in [(2300, dict(omissions=1)), (2410, dict(omissions=0)),
                              (2410, dict(rejection=3)), (2400, dict(front_loss_ns=0))]:
            with patch.dict(self.rows[index], change):
                self.assertFalse(self.evaluate(())['passed'])


if __name__ == '__main__':
    unittest.main()
