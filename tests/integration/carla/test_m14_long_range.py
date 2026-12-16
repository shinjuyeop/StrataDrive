"""Independent long-range safety checks. These synthetic rows do not count as driving."""
import unittest
from unittest.mock import patch

import numpy as np

from m14_follow import check_lead, rapid_response
from m14_long_range import first_raised_cell, verify_side
from m8_route_contract import REAR


class ExtendedCorridor(unittest.TestCase):
    def setUp(self):
        self.image = np.zeros((1536, 2560, 4), dtype=np.uint8)

    def paint(self, rows, cols, depth):
        x = round(depth*16777215/1000)
        self.image[rows, cols, :3] = [x >> 16, (x >> 8) & 255, x & 255]

    def test_transverse_ridge_is_bounded_and_bracketed_in_the_current_image(self):
        from m14_long_range import CAMERA_HEIGHT, C, S, FOCAL, HEIGHT, projection, samples

        def plane(row, height=0., end=None):
            slope = S+C*(HEIGHT/2-row-.5)/FOCAL
            self.paint(row, slice(None, end), (height-CAMERA_HEIGHT)/slope)

        for row in range(HEIGHT//2, HEIGHT):
            plane(row)
        v = samples(12)[1][-1, 0]
        near = int(HEIGHT/2+FOCAL*(S*11.2+C*CAMERA_HEIGHT)/(C*11.2-S*CAMERA_HEIGHT))
        self.assertIsNotNone(projection(self.image))
        plane(v, .022, 1280)
        self.assertIsNone(projection(self.image))
        plane(v, .022)
        self.assertIsNotNone(projection(self.image))
        plane(near, .022)
        self.assertIsNone(projection(self.image))
        plane(near)
        for height in (.032, -.022):
            plane(v, height)
            self.assertIsNone(projection(self.image))

    def test_three_raised_rays_are_enough_to_limit_ground(self):
        plane = dict(offset_m=0, slope=0)
        self.paint(660, slice(1280, 1284), 60)
        self.assertIsNone(first_raised_cell(self.image, plane))
        self.paint(660, 1284, 60)
        self.assertEqual(first_raised_cell(self.image, plane), 58)
        self.paint(660, slice(1276, 1285), 30)
        self.assertEqual(first_raised_cell(self.image, plane), 28)

    def test_each_pixel_and_original_expiry_are_required(self):
        self.paint(slice(590, 735), slice(1310, 1500), 90)
        track = dict(status=2, reason=10, identity=[12, 30, 100_000_000, 300_000_000], counts=0,
                     box=[1370., 655., 1410., 670.], relative=None, geometry=[0]*8+[2.7, 1.2, 8],
                     **{'class': 2})
        prior = dict(stamp=[42, 1, 30, 100_000_000], tracks=[dict(track, reason=3)])
        scene = dict(stamp=[42, 1, 40, 200_000_000], corridor=[0])
        def verify():
            return verify_side(self.image, scene, track, prior)
        self.assertGreater(verify(), 0)
        for update in [dict(identity=[12, 30, 100_000_000, 400_000_000]), dict(status=1),
                       dict(relative=[40]), {'class': 0}, dict(box=[1100., 655., 1410., 670.])]:
            with patch.dict(track, update), self.assertRaises(ValueError):
                verify()
        for depth in [0, 1000, 30]:
            self.paint(650, 1352, depth)
            with self.assertRaises(ValueError):
                verify()


    def test_measured_side_exit_checks_the_inward_pad_and_both_edges(self):
        for left in (True, False):
            box = [0, 650, 260, 690] if left else [2300, 650, 2560, 690]
            track = dict(status=2, reason=10, identity=[12, 30, 100_000_000, 300_000_000], counts=1,
                         box=box, relative=None, geometry=[0]*8+[6.5, 1.4, 8], **{'class': 7})
            prior = dict(stamp=[42, 1, 30, 100_000_000], tracks=[dict(track, reason=1)])
            scene = dict(stamp=[42, 1, 40, 200_000_000], corridor=[0])
            def verify():
                return verify_side(self.image, scene, track, prior)
            self.paint(slice(550, 790), slice(None), 10)
            self.assertGreater(verify(), 32768)
            for column, depth in [(2140, 0), (2140, 3), (2301, 6.4), (2559, 1000)]:
                col = 2559-column if left else column
                self.paint(675, col, depth)
                with self.assertRaises(ValueError):
                    verify()
                self.paint(675, col, 10)
            track['counts'] = prior['tracks'][0]['counts'] = 0
            with self.assertRaises(ValueError):
                verify()


class RapidStop(unittest.TestCase):
    def test_distance_cannot_hide_motion_before_first_post_trigger_sample(self):
        from m14_long_range import braking_budget
        series = [dict(ns=i*10_000_000, speed=9 if i < 300 else 0, stationary=i >= 300,
                       progress=.09*min(i, 300)) for i in range(310)]
        accepted = braking_budget(series, 5_000_000)
        self.assertTrue(accepted['passed'])
        self.assertEqual(accepted['start_ns'], 0)
        self.assertAlmostEqual(accepted['speed_integral_m'], 27)
        with patch.dict(series[300], progress=29.26):
            self.assertFalse(braking_budget(series, 5_000_000)['passed'])
        self.assertFalse(braking_budget(series[:305], 5_000_000)['passed'])

    def test_script_and_response_require_a_real_cruise_and_a_later_observation(self):
        lead = dict(name='lead', blueprint='vehicle.audi.a2', x_m=148, y_m=0, speed_mps=5.5,
                    deceleration=dict(first_tick=5350, last_tick=5460, speed_mps=0))
        meta = dict(classical=dict(name='s01-40-braking', target=lead),
                    targets=dict(lead=dict(type_id=lead['blueprint'])))
        series = [dict(frame=0, ego_gt=[REAR[0], 0., 0.])]
        truth = {0: {}}
        station = 148.
        for i in range(1, 8001):
            speed = min(5.5, max(0., (5460-i)*.05))
            ego = min(11., max(0., (6100-i)*.02))
            station += .01*speed
            series.append(dict(frame=i, ns=i*10_000_000, speed=ego, gap=55., target_speed=speed,
                               pressure_pa=50000 if i >= 5520 else 0, stationary=ego == 0))
            truth[i] = dict(lead=dict(pose=dict(location=[station, 0., 0.]), velocity_ue=[speed, 0., 0.]))
        result = check_lead(meta, truth, series)
        self.assertGreater(result['minimum_stopping_margin_m'], 0)
        tracking = dict(motion_origin_ns=2_210_000_000, requested_stop_ns=55_200_000_000)
        decision = dict(source_ns=55_100_000_000, release_ns=55_200_000_000)
        result['events'] = dict(decision=decision)
        binding = dict(frame='0', fixture_lead_actor='101')
        def evaluate():
            return rapid_response(series, tracking, result, dict(binding=binding), 101)
        self.assertTrue(evaluate()['passed'])
        self.assertEqual(evaluate()['first_pressure_ms'], 1700)
        self.assertEqual(evaluate()['stop_request_ms'], 1700)
        # The 10 ms CARLA step is stored in binary32. Both timestamps
        # are individually rounded to ns after accumulating the step.
        ramp = series[5350:5461]
        for i, row in enumerate(ramp):
            row['ns'] = round((i+5350)*float(np.float32(.01))*1e9)
        self.assertTrue(evaluate()['passed'])
        for index, increment in [(1, 3), (60, 10_000_000), (110, 5)]:
            row = ramp[index]
            with patch.dict(row, ns=row['ns']+increment):
                self.assertFalse(evaluate()['passed'])
        with patch.dict(ramp[53], frame=ramp[52]['frame']):
            self.assertFalse(evaluate()['passed'])
        for i, row in enumerate(ramp):
            row['ns'] = (i+5350)*10_000_000
        with patch.dict(result, events={}), patch.dict(tracking, requested_stop_ns=51_200_000_000):
            self.assertFalse(evaluate()['passed'])
            self.assertIsNone(evaluate()['stop_request_ms'])
        for row, change in [(decision, dict(source_ns=53_500_000_000)), (binding, dict(fixture_lead_actor='102')),
                            (series[5350], dict(speed=7)), (series[5460], dict(target_speed=.5)),
                            (result, dict(minimum_stopping_margin_m=-.01)), (series[-1], dict(stationary=False))]:
            with patch.dict(row, change):
                self.assertFalse(evaluate()['passed'])
        with patch.dict(truth[5420]['lead'], velocity_ue=[5.5, 0., 0.]), self.assertRaises(ValueError):
            check_lead(meta, truth, series)
