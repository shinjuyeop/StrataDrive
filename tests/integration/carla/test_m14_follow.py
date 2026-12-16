"""Counterexamples for S01 following, independent of a running simulator."""
import unittest
from unittest.mock import patch

from m14_follow import (check_lead, score_window, selected_track, verify_depth_losses,
                        verify_label_changes, verify_vehicle_labels)
from m14_obstacle import verify_far_rechecks
from m8_route_contract import REAR
from replay_m14_s01 import compare, replace_observation, replay_profile


class FollowEvidence(unittest.TestCase):
    def test_braking_lead_progress_and_response_are_observed(self):
        from m14_follow import braking_response
        spec = dict(first_tick=5080, last_tick=5440, speed_mps=0)
        lead = dict(name='lead', blueprint='vehicle.audi.a2', x_m=31.5, y_m=0, speed_mps=3.6,
                    deceleration=spec)
        metadata = dict(classical=dict(name='s01-20-braking', target=lead, follow_s=[38.34, 48.34]),
                        targets=dict(lead=dict(type_id=lead['blueprint'])))
        series = [dict(frame=0, ego_gt=[REAR[0], 0., 0.])]
        truth = {0: {}}
        station = 31.5
        for i in range(1, 6001):
            speed = min(3.6, max(0., (5440-i)*.01))
            ego = min(3.6, max(0., (5550-i)*.01))
            station += .01*speed
            series.append(dict(frame=i, ns=i*10_000_000, speed=ego, gap=14., target_speed=speed,
                               pressure_pa=50000 if i >= 5180 else 0, stationary=ego == 0))
            truth[i] = dict(lead=dict(pose=dict(location=[station, 0., 0.]), velocity_ue=[speed, 0., 0.]))
        tracking = dict(motion_origin_ns=2_210_000_000, requested_stop_ns=54_500_000_000)
        decision = dict(source_ns=54_400_000_000, release_ns=54_500_000_000)
        binding = dict(frame='0', fixture_lead_actor='101')
        def evaluate():
            return braking_response(series, tracking, dict(events=dict(decision=decision)), dict(binding=binding), 101)
        self.assertGreater(check_lead(metadata, truth, series)['minimum_stopping_margin_m'], 0)
        self.assertTrue(evaluate()['passed'])
        self.assertEqual(evaluate()['first_pressure_ms'], 1000)
        for row, change in [(decision, dict(source_ns=50_700_000_000)), (binding, dict(fixture_lead_actor='102')),
                            (series[5600], dict(target_speed=.5)), (series[-1], dict(stationary=False)),
                            (series[5200], dict(speed=4.)), (tracking, dict(motion_origin_ns=3_000_000_000))]:
            with patch.dict(row, change):
                self.assertFalse(evaluate()['passed'])
        with patch.dict(truth[5310]['lead'], velocity_ue=[3.6, 0., 0.]), self.assertRaises(ValueError):
            check_lead(metadata, truth, series)

    def test_lead_motion_requires_consistent_positions_and_velocity(self):
        lead = dict(name='lead', blueprint='vehicle.audi.a2', x_m=31.5, y_m=0, speed_mps=3.6)
        metadata = dict(classical=dict(target=lead, follow_s=[38.34, 48.34]),
                        targets=dict(lead=dict(type_id=lead['blueprint'])))
        series = [dict(frame=i, speed=3.6, gap=14., target_speed=3.6) for i in range(6001)]
        series[0]['ego_gt'] = [REAR[0], 0., 0.]
        truth = {i: dict(lead=dict(pose=dict(location=[31.5+i*.036, 0., 0.]),
                                   velocity_ue=[3.6, 0., 0.])) for i in range(1, 6001)}
        truth[0] = {}
        self.assertGreater(check_lead(metadata, truth, series)['minimum_stopping_margin_m'], 0)
        t = truth[1200]['lead']
        for bad in (dict(velocity_ue=[-3.6, 0., 0.]), dict(pose=truth[1199]['lead']['pose']),
                    dict(pose=dict(location=[31.5+1200*.036, 2., 0.]))):
            with patch.dict(t, bad), self.assertRaises(ValueError):
                check_lead(metadata, truth, series)
        with patch.dict(series[1300], gap=8.):
            self.assertLess(check_lead(metadata, truth, series)['minimum_stopping_margin_m'], 0)

    def test_speed_match_is_insufficient_without_spacing_and_the_full_window(self):
        rows = [dict(ns=i*10_000_000, gap=14., target_speed=3.6, speed=3.6) for i in range(3834, 4834)]
        self.assertTrue(score_window(rows, 0)['passed'])
        for change in (dict(speed=3.3), dict(gap=17.), dict(gap=10.)):
            self.assertFalse(score_window([dict(r, **change) for r in rows], 0)['passed'])
        with patch.dict(rows[-1], gap=17.):
            self.assertFalse(score_window(rows, 0)['passed'])
        with self.assertRaises(ValueError):
            score_window(rows[1:], 0)

    def test_selected_speed_requires_measured_unexpired_same_frame_car(self):
        box = [1100, 600, 1300, 700]
        track = {'class': 2, 'status': 1, 'counts': 4, 'relative': [1], 'box': box,
                 'identity': [5, 101, 100, 300], 'geometry': [16., 0., 3.6, 0.]}
        scene = dict(stamp=[42, 7, 101, 100], times=[140, 300], corridor=[1], tracks=[track])
        plan = dict(scene=scene, reason=0, release_ns=150, candidate=dict(normal_stop=False, expiry_ns=230),
                    limits=[0]*8+[3.6, 1, 0])
        def selected(now=210):
            return selected_track(plan, now, [dict(box=box)], 0.)
        self.assertIs(selected(), track)
        self.assertIsNone(selected(230))
        for key, value in (('class', 0), ('status', 0), ('counts', 3), ('identity', [5, 91, 0, 200]),
                           ('relative', None), ('geometry', [16., 0., 2., 0.]), ('box', [20, 30, 60, 80])):
            with self.subTest(key=key), patch.dict(track, {key: value}):
                self.assertIsNone(selected())
        scene['corridor'] = [2]
        self.assertIsNone(selected())

    def test_replay_requires_matching_corridor_and_estimator(self):
        from audit_m11_classical import M14_CASES

        for name, (identity, header) in M14_CASES.items():
            kmh, flag = ((20, 'straight20') if name.startswith('s01-20') else
                         (40, 'long80') if name.startswith('s01-40') else (60, 'probe120'))
            case = dict(name=name, id=identity, speed_cap_mps=kmh/3.6)
            with self.subTest(name=name):
                if name == 's02-curve':
                    with self.assertRaises(ValueError):
                        replay_profile(dict(case, speed_cap_mps=3.), header)
                    continue
                self.assertEqual(replay_profile(case, header), {flag: True})
                for bad in [dict(speed_cap_mps=3.), dict(id='m11-classical-v1'), dict(name='unknown')]:
                    with self.assertRaises(ValueError):
                        replay_profile(case | bad, header)
                with self.assertRaises(ValueError):
                    replay_profile(case, header+'-unknown')

    def test_sensor_replay_preserves_clocks_and_requires_the_capture_pose(self):
        plan = dict(scene=dict(stamp=[42, 7, 12, 100], times=[140, 300, 1, 2], tracks=[]),
                    capture_pose=dict(state=[1., 2., 0., 3., 0.]))
        corridor = dict(status=1, blind_to_m=5., clear_to_m=20., far_limit_m=28., half_width_m=1.45,
                        ground_cells=100, total_cells=161, first_obstacle_m=20.)
        obs = dict(accepted=True, frame=12, source_ns=100, admitted_ns=140, expires_ns=300,
                   capture_state=[1., 2., 0., 3., 0.], status=0, reason=0, corridor=corridor, tracks=[])
        updated = replace_observation(plan, obs)
        self.assertEqual(updated['scene']['times'], plan['scene']['times'])
        self.assertEqual(updated['scene']['corridor'][-1], 20.)
        self.assertNotIn('corridor', plan['scene'])
        for change in (dict(accepted=False), dict(frame=13), dict(source_ns=110), dict(admitted_ns=160),
                       dict(expires_ns=301), dict(capture_state=[1., 2., 0., 4., 0.])):
            with self.assertRaises(ValueError):
                replace_observation(plan, dict(obs, **change))
        with self.assertRaises(ValueError):
            compare([plan], [], None, None, 20/3.6)

    def test_depth_loss_keeps_original_expiry_and_permits_only_deceleration(self):
        box = [1200, 660, 1360, 787]
        old = {'identity': [1, 11, 0, 200_000_000], 'reason': 0, 'status': 1, 'class': 2,
               'counts': 5, 'geometry': [15.70, 0., 3.6, 0.], 'box': box}
        lost = dict(old, reason=9, status=2, relative=None)
        before = dict(scene=dict(stamp=[42, 7, 11, 0], corridor=[1], tracks=[old]))
        now = dict(scene=dict(stamp=[42, 7, 21, 100_000_000], corridor=[2, 5, 16, 28, 1.45, 161, 161, 16],
                              tracks=[lost]), capture_pose=dict(state=[0, 0, 0]), release_ns=142_000_000,
                   pose=dict(state=[0, 0, 0, 3.6]), reason=0, candidate=dict(target_mps=3.4),
                   limits=[0]*4+[12., 11., 0., 7., 0., 1, 0])
        pairs = {11: dict(source_ns=0, detections=[dict(class_id=2, box=box)]),
                 21: dict(depth={}, detections=[])}
        image = bytearray(round(13.1*16777215/1000).to_bytes(3, 'big')+b'\xff') * (2560*1536)
        with patch('m14_follow.read_pixels', return_value=image):
            def check():
                return verify_depth_losses(None, pairs, [before, now])
            self.assertEqual(len(check()), 1)
            for obj, change in ((lost, dict(identity=[1, 11, 0, 300_000_000])),
                                (now['candidate'], dict(target_mps=3.6)), (now, dict(limits=[0]*11)),
                                (pairs[21], dict(detections=[dict(class_id=2)]))):
                with patch.dict(obj, change), self.assertRaises(ValueError):
                    check()
            image[(733*2560+1280)*4] = 0
            with self.assertRaises(ValueError):
                check()

    def test_new_id_can_only_inherit_a_matching_motion_fit(self):
        box = [1200, 660, 1320, 780]
        old = {'identity': [1, 11, 0, 200_000_000], 'reason': 0, 'status': 1, 'class': 2,
               'counts': 3, 'geometry': [18., 0., 3.6, 0.], 'box': box}
        new = dict(old, identity=[2, 21, 100_000_000, 300_000_000], counts=4, geometry=[18.36, 0., 3.6, 0.])
        new['class'] = 7
        history = [dict(scene=dict(stamp=[42, 7, 11, 0], corridor=[1], tracks=[old]), release_ns=42_000_000),
                   dict(scene=dict(stamp=[42, 7, 21, 100_000_000], corridor=[1], tracks=[new]), release_ns=142_000_000)]
        pairs = {11: dict(source_ns=0, detections=[dict(class_id=2, box=box)]),
                 21: dict(source_ns=100_000_000, detections=[dict(class_id=7, box=box)])}
        with self.assertRaises(ValueError):
            verify_far_rechecks(None, pairs, history)
        changes = verify_label_changes(history, pairs)
        self.assertEqual(changes[0]['new_id'], 2)
        self.assertEqual(verify_far_rechecks(None, pairs, history, label_changes=changes), [])
        for change in (dict(geometry=[17., 0., 0., 0.]), dict(counts=5), {'class': 0}, dict(status=0)):
            with patch.dict(new, change), self.assertRaises(ValueError):
                verify_label_changes(history, pairs)

    def test_nearly_stationary_vehicle_keeps_both_expiries_when_association_switches(self):
        box = [1230, 660, 1320, 739]
        a = {'identity': [1, 11, 0, 200_000_000], 'reason': 0, 'status': 1, 'class': 2,
             'counts': 5, 'geometry': [18., 0., .10, 0.], 'box': box}
        b = dict(a, identity=[2, 11, 0, 200_000_000], reason=1, status=0, counts=1,
                 geometry=[18., 0., 0., 0.], box=[1231, 660, 1321, 739])
        current = dict(b, identity=[2, 21, 100_000_000, 300_000_000], counts=2)
        lost = dict(a, status=2, reason=11)
        corridor = [1, 4.99, 17., 83., 1.65, 165, 702, 17.]
        history = [dict(scene=dict(status=0, stamp=[42, 7, 11, 0], corridor=corridor, tracks=[a, b])),
                   dict(scene=dict(status=0, stamp=[42, 7, 21, 100_000_000], corridor=corridor, tracks=[current, lost]))]
        pairs = {11: dict(source_ns=0, detections=[dict(class_id=2, box=t['box']) for t in (a, b)]),
                 21: dict(source_ns=100_000_000, detections=[dict(class_id=2, box=b['box'])])}
        self.assertEqual(len(verify_vehicle_labels(history, pairs, long_straight=True)), 1)
        with self.assertRaises(ValueError):
            verify_vehicle_labels(history, pairs)
        for item, change in ((lost, dict(identity=[1, 11, 0, 300_000_000])),
                             (b, dict(geometry=[18., .16, 0., 0.])), (current, dict(counts=3)),
                             (current, dict(geometry=[18.17, 0., 0., 0.])), (pairs[11], dict(detections=[]))):
            with patch.dict(item, change), self.assertRaises(ValueError):
                verify_vehicle_labels(history, pairs, long_straight=True)

    def test_lost_truck_label_requires_previous_match_and_unchanged_expiry(self):
        box = [1200, 660, 1320, 780]
        car = {'identity': [1, 11, 0, 200_000_000], 'reason': 0, 'status': 1, 'class': 2,
               'counts': 4, 'geometry': [18., 0., 3.6, 0.], 'box': box}
        truck = dict(car, identity=[2, 11, 0, 200_000_000], reason=8, status=0, counts=1)
        truck['class'] = 7
        current = dict(car, identity=[1, 21, 100_000_000, 300_000_000], geometry=[18.36, 0., 3.6, 0.])
        lost = dict(truck, status=2)
        history = [dict(scene=dict(stamp=[42, 7, 11, 0], corridor=[1], tracks=[car, truck])),
                   dict(scene=dict(stamp=[42, 7, 21, 100_000_000], corridor=[1], tracks=[current, lost]))]
        pairs = {11: dict(source_ns=0, detections=[dict(class_id=c, box=box) for c in (2, 7)]),
                 21: dict(source_ns=100_000_000, detections=[dict(class_id=2, box=box)])}
        self.assertEqual(len(verify_vehicle_labels(history, pairs)), 2)
        for count in (1, 2, 3):
            with patch.dict(truck, counts=count), patch.dict(lost, counts=count):
                if count == 3:
                    with self.assertRaises(ValueError):
                        verify_vehicle_labels(history, pairs, long_straight=True)
                else:
                    self.assertEqual(len(verify_vehicle_labels(history, pairs, long_straight=True)), 2)
        old = dict(car, identity=[1, 1, -100_000_000, 100_000_000])
        other = dict(truck, identity=[2, 1, -100_000_000, 100_000_000], counts=2)
        prior = dict(scene=dict(stamp=[42, 7, 1, -100_000_000], corridor=[1], tracks=[old, other]))
        with patch.dict(truck, counts=3, status=1), patch.dict(lost, counts=3), patch.dict(
                pairs, {1: dict(pairs[11], source_ns=-100_000_000)}):
            rows = verify_vehicle_labels([prior]+history, pairs, long_straight=True)
            self.assertEqual(rows[-1]['motion_residual_m'], 0)
            # A decelerating common surface travels at the interval mean.
            # Independent motion and the current fit still have to agree.
            with patch.dict(current, geometry=[18.20, 0., 3., 0.]):
                rows = verify_vehicle_labels([prior]+history, pairs, long_straight=True)
                self.assertAlmostEqual(rows[-1]['midpoint_error_m'], .13)
                self.assertAlmostEqual(rows[-1]['forward_error_m'], .16)
            for x in (18.17, 18.46):
                with patch.dict(current, geometry=[x, 0., 3., 0.]), self.assertRaises(ValueError):
                    verify_vehicle_labels([prior]+history, pairs, long_straight=True)
            for track, change in ((old, dict(identity=[3, 1, -100_000_000, 100_000_000])),
                                  (truck, dict(geometry=[18., 0., 2.59, 0.])),
                                  (lost, dict(geometry=[18., 0., 3.55, 0.])),
                                  (truck, dict(status=0))):
                with patch.dict(track, change), self.assertRaises(ValueError):
                    verify_vehicle_labels([prior]+history, pairs, long_straight=True)
        still = [18., 0., .05, .58]
        with patch.dict(car, geometry=still), patch.dict(current, geometry=still):
            self.assertEqual(len(verify_vehicle_labels(history, pairs, long_straight=True)), 2)
            for t, change in ((current, dict(geometry=[18., 0., .1, 1.01])),
                              (current, dict(geometry=[18., 0., -.41, 0.])),
                              (car, dict(geometry=[18., 0., 8.01, 0.])), (lost, dict(counts=2)),
                              (lost, dict(identity=[2, 11, 0, 201_000_000]))):
                with patch.dict(t, change), self.assertRaises(ValueError):
                    verify_vehicle_labels(history, pairs, long_straight=True)
        far = dict(car, identity=[3, 11, 0, 200_000_000], counts=0, status=2, reason=3)
        with patch.dict(history[0]['scene'], tracks=[car, far, truck]):
            self.assertEqual(len(verify_vehicle_labels(history, pairs)), 2)
            with patch.dict(far, counts=1, status=0, reason=1), self.assertRaises(ValueError):
                verify_vehicle_labels(history, pairs)
        for obj, change in ((current, dict(geometry=[19., 0., 3.6, 0.])), (truck, dict(reason=1)),
                            (lost, dict(identity=[2, 11, 0, 300_000_000])), (pairs[11], dict(detections=[]))):
            with patch.dict(obj, change), self.assertRaises(ValueError):
                verify_vehicle_labels(history, pairs)

    def test_only_a_measured_lead_can_explain_near_depth_in_the_padding(self):
        old = {'identity': [9, 100, 0, 200_000_000], 'counts': 0, 'reason': 3, 'class': 2,
               'box': [1336, 656, 1355, 671]}
        lead = dict(old, identity=[1, 100, 0, 200_000_000], counts=4, reason=0, status=1,
                    geometry=[24., 0., 3.6, 0.], box=[1225, 660, 1324, 750])
        current = dict(lead, identity=[1, 110, 100_000_000, 300_000_000],
                       geometry=[1.6-REAR[0]+22.5, 0., 3.6, 0., 0., 0., 0., 0., 2.7])
        history = [dict(scene=dict(stamp=[42, 7, 100, 0], tracks=[lead, old]), release_ns=42_000_000),
                   dict(scene=dict(stamp=[42, 7, 110, 100_000_000], tracks=[current]), release_ns=142_000_000,
                        capture_pose=dict(state=[0, 0, 0]))]
        pairs = {110: dict(depth={}, detections=[dict(class_id=2)])}
        image = bytearray([10, 0, 0, 255]) * (2560*1536)
        offset = (665*2560+1300)*4
        image[offset] = 6
        with patch('m14_obstacle.read_pixels', return_value=image):
            self.assertEqual(verify_far_rechecks(None, pairs, history)[0]['lead_rays'], 1)
            truck = dict(lead, identity=[3, 100, 0, 200_000_000], reason=8, **{'class': 7})
            with patch.dict(history[0]['scene'], tracks=[lead, truck, old]):
                with self.assertRaises(ValueError):
                    verify_far_rechecks(None, pairs, history)
                with patch.dict(history[1]['scene'], tracks=[current, dict(truck, status=2)]):
                    self.assertEqual(verify_far_rechecks(None, pairs, history)[0]['track_id'], 9)
                    with patch.dict(truck, reason=0), self.assertRaises(ValueError):
                        verify_far_rechecks(None, pairs, history)
            edge = dict(old, identity=[2, 100, 0, 200_000_000], box=[2414, 650, 2548, 685])
            retained = dict(edge, reason=4)
            with patch.dict(history[0]['scene'], tracks=[lead, edge, old]):
                with self.assertRaises(ValueError):
                    verify_far_rechecks(None, pairs, history)
                with patch.dict(history[1]['scene'], tracks=[current, retained]):
                    self.assertEqual(verify_far_rechecks(None, pairs, history)[0]['track_id'], 9)
                    with patch.dict(edge, box=[1130, 655, 1150, 670]), self.assertRaises(ValueError):
                        verify_far_rechecks(None, pairs, history)
            fresh = dict(old, identity=[4, 110, 100_000_000, 300_000_000], box=[1336, 655, 1340, 670], status=2)
            with patch.dict(history[1]['scene'], tracks=[current, fresh]), \
                    patch.dict(pairs[110], detections=[dict(class_id=2)]*2):
                self.assertEqual(verify_far_rechecks(None, pairs, history)[0]['track_id'], 9)
                with patch.dict(current, counts=3), self.assertRaises(ValueError):
                    verify_far_rechecks(None, pairs, history)
            with patch.dict(current, counts=3), self.assertRaises(ValueError):
                verify_far_rechecks(None, pairs, history)
            for u, blue in ((1338, 6), (1330, 6), (1301, 4), (1301, 0)):
                image[offset+(u-1300)*4] = blue
                with self.assertRaises(ValueError):
                    verify_far_rechecks(None, pairs, history)
                image[offset+(u-1300)*4] = 10

    def test_recheck_area_is_bounded_without_cropping(self):
        car = {'identity': [1, 100, 0, 200_000_000], 'counts': 5, 'reason': 0,
               'class': 2, 'status': 1, 'box': [1228., 660., 1347., 768.], 'geometry': [24., 0., 3.6, 0.]}
        old = dict(car, identity=[5, 100, 0, 200_000_000], counts=0, status=2,
                   reason=3, box=[1417., 649., 1493., 684.])
        current = dict(car, identity=[1, 110, 100_000_000, 300_000_000])
        history = [dict(scene=dict(stamp=[42, 7, 100, 0], tracks=[car, old]), release_ns=42_000_000),
                   dict(scene=dict(stamp=[42, 7, 110, 100_000_000], tracks=[current]), release_ns=142_000_000)]
        pairs = {110: dict(depth={}, detections=[dict(class_id=2)])}
        with patch('m14_obstacle.read_pixels', return_value=bytes([10, 0, 0, 255]) * (2560*1536)):
            self.assertEqual(verify_far_rechecks(None, pairs, history)[0]['rays'], 18486)
            with patch.dict(old, box=[1417., 649., 1617., 684.]), self.assertRaises(ValueError):
                verify_far_rechecks(None, pairs, history)

    def test_lone_car_rechecks_every_ray_including_the_motion_margin(self):
        old = {'identity': [12, 616, 0, 200_000_000], 'counts': 0, 'reason': 3, 'class': 2,
               'box': [1249.91, 659.02, 1298.85, 702.2]}
        history = [dict(scene=dict(stamp=[42, 7, 616, 0], tracks=[old]), release_ns=42_000_000),
                   dict(scene=dict(stamp=[42, 7, 626, 100_000_000], tracks=[]), release_ns=142_000_000)]
        pairs = {626: dict(depth={}, detections=[])}
        image = bytearray([10, 0, 0, 255]) * (2560*1536)
        with patch('m14_obstacle.read_pixels', return_value=image):
            self.assertEqual(verify_far_rechecks(None, pairs, history)[0]['rays'], 132*86)
            for blue in (0, 5):
                image[(638*2560+1208)*4] = blue
                with self.assertRaises(ValueError):
                    verify_far_rechecks(None, pairs, history)


if __name__ == '__main__':
    unittest.main()
