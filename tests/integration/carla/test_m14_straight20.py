"""M14 host fixture and independent score regression tests."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from m11_localization import configure
from m11_metric_camera import classical_case
from m14_straight20 import gnss_evidence, ground_support, normal_stop, tracking
from m14_crossing import check_crossing
from m14_obstacle import check_target, confirmed_plan, verify_far_rechecks
from m8_route_contract import REAR, load_route


HERE = Path(__file__).resolve().parent
PROFILES = HERE.parents[2] / 'profiles'


class M14Profile(unittest.TestCase):
    def test_runner_and_independent_auditor_agree_on_m14_profiles(self):
        from audit_m11_classical import M14_CASES
        from m11_metric_camera import M14_PROFILES

        self.assertEqual(len(M14_CASES), len(M14_PROFILES))
        for name, (profile, header) in M14_CASES.items():
            with self.subTest(case=name):
                self.assertEqual(M14_PROFILES[profile], (name, header))
                source = json.loads((PROFILES/(profile+'.json')).read_text())
                self.assertEqual(source['id'], profile)
                self.assertEqual(set(source['cases']), {name})

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_bend_reuses_the_checked_straight_and_binds_both_roads(self):
        self.options.metric_camera[1] = 's01-40-bend'
        self.options.classical = PROFILES/'m14-bend40-v1.json'
        self.options.ticks = 8000
        self.options.localization_gnss_hz = 20
        route = load_route(HERE/'scenarios/m14_bend40_v1.json')
        self.assertEqual(route['points'][:721], self.route['points'])
        self.assertEqual(len(route['points']), 911)
        self.assertEqual(route['points'][-1]['road'], 71)
        self.assertEqual(configure(self.options, route)[1]['points'], route['points'])
        with self.assertRaises(ValueError):
            configure(self.options, self.route)
        route['points'][-1]['y'] += .01
        with self.assertRaises(ValueError):
            configure(self.options, route)

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_extended_straight_requires_its_original_460m_route(self):
        self.options.metric_camera[1] = 's01-40'
        self.options.classical = PROFILES/'m14-straight40-v1.json'
        self.options.ticks = 8000
        route = load_route(HERE/'scenarios/m14_straight40_v1.json')
        self.assertEqual(route['points'][90:811], self.route['points'])
        with self.assertRaises(ValueError):
            configure(self.options, route)
        self.options.localization_gnss_hz = 20
        with self.assertRaises(ValueError):
            configure(self.options, self.route)
        config, selected = configure(self.options, route)
        self.assertEqual(config['route'], 'straight')
        self.assertEqual(len(selected['points']), 921)
        self.assertEqual(selected['ticks'], 8000)
        route['points'][920]['x'] -= .01
        with self.assertRaises(ValueError):
            configure(self.options, route)
        with patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='remote'), self.assertRaises(ValueError):
            classical_case(self.options)

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_s02_binds_full_route_before_selecting_the_curve(self):
        self.options.metric_camera[1] = 's02-curve'
        self.options.classical = PROFILES/'m14-curve-v1.json'
        self.options.localization[2] = 'curve'
        self.options.ticks = 3500
        self.options.localization_gnss_hz = 20
        route = load_route(HERE/'scenarios/m8_curve30_v1.json')
        config, selected = configure(self.options, route)
        self.assertEqual(config['route'], 'curve')
        self.assertEqual(selected['points'], route['points'][160:721])
        self.assertEqual(selected['ticks'], 3500)
        with self.assertRaises(ValueError):
            configure(self.options, self.route)
        route['points'][310]['x'] += .01
        with self.assertRaises(ValueError):
            configure(self.options, route)
        self.options.localization[2] = 'straight'
        with self.assertRaises(ValueError):
            configure(self.options, load_route(HERE/"scenarios/m8_curve30_v1.json"))

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_lead_braking_requires_an_exact_bounded_script(self):
        self.options.metric_camera[1] = 's01-20-braking'
        self.options.classical = PROFILES/'m14-braking20-v1.json'
        self.options.ticks = 6000
        self.options.localization_gnss_hz = 20
        self.assertEqual(configure(self.options, self.route)[1]['ticks'], 6000)
        raw = json.loads(self.options.classical.read_text())
        script = raw['cases']['s01-20-braking']['target']['deceleration']
        for change in (dict(first_tick=4900), dict(last_tick=5500), dict(speed_mps=.1)):
            with patch.dict(script, change), patch.object(Path, 'read_text', return_value=json.dumps(raw)), \
                    self.assertRaises(ValueError):
                classical_case(self.options)

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_extended_native_command_opts_into_the_wider_depth_scan(self):
        import sys
        from unittest.mock import MagicMock
        with patch.dict(sys.modules, carla=MagicMock()):
            from m7_1q_probe import native_command
        self.options.ticks = 8000
        self.options.localization_gnss_hz = 20
        self.options.native = self.options.output = HERE
        self.options.scenario = self.options.diagnostic_fault = None
        self.options.sampled_actual = self.options.terminal_response = False
        self.options.fault = 'none'
        for suffix, case in [('straight', 's01-40'), ('dropout', 's01-40-dropout'),
                             ('stopped-car', 's01-40-car')]:
            self.options.metric_camera[1] = case
            self.options.classical = PROFILES/f'm14-{suffix}40-v1.json'
            loc, route = configure(self.options, load_route(HERE/'scenarios/m14_straight40_v1.json'))
            cmd = native_command(self.options, 1, route, 'route.txt', loc, classical_case(self.options), None, [])
            self.assertTrue(cmd[cmd.index('--classical')+1].endswith(' 1'))
            self.assertEqual(cmd[cmd.index('--sim-horizon-ms')+1], '80000')

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_flat_obstacle_reuses_the_unchanged_lane_and_controller(self):
        self.options.metric_camera[1] = 'flat-60-car'
        self.options.classical = PROFILES/'m14-veto60-v1.json'
        self.options.ticks = 8000
        self.options.localization_gnss_hz = 20
        road = load_route(HERE/'scenarios/m14_flat60_v1.json')
        _, route = configure(self.options, road)
        self.assertEqual(len(route['points']), 2001)
        self.assertEqual(classical_case(self.options)['target']['name'], 'stopped-car')
        self.options.metric_camera[1] = 'flat-60-braking'
        with self.assertRaises(ValueError):
            classical_case(self.options)
        self.options.classical = PROFILES/'m14-braking60-v1.json'
        _, moving_route = configure(self.options, road)
        self.assertEqual(route['points'], moving_route['points'])
        lead = classical_case(self.options)['target']
        self.assertEqual(lead['name'], 'lead')
        self.assertEqual(lead['deceleration'], dict(first_tick=5850, last_tick=5960, speed_mps=0))
        self.options.metric_camera[1] = 'flat-60'
        with self.assertRaises(ValueError):
            classical_case(self.options)

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_flat_road_requires_dedicated_geometry_and_classical_scope(self):
        from m14_straight20 import mission_kmh
        self.options.metric_camera[1] = 'flat-60'
        self.options.classical = PROFILES/'m14-flat60-v1.json'
        self.options.ticks = 8000
        road = load_route(HERE/'scenarios/m14_flat60_v1.json')
        with self.assertRaises(ValueError):
            configure(self.options, road)
        self.options.localization_gnss_hz = 20
        _, route = configure(self.options, road)
        self.assertEqual(len(route['points']), 2001)
        self.assertEqual(route['points'][-1]['x'], 1025)
        self.assertEqual(mission_kmh(25_000_000_000, 60), 30)
        self.assertEqual(mission_kmh(55_000_000_000, 60), 60)
        with self.assertRaises(ValueError):
            configure(self.options, load_route(HERE/'scenarios/m14_straight40_v1.json'))
        road['points'][999]['x'] += .001
        with self.assertRaises(ValueError):
            configure(self.options, road)
        with patch.dict(self.options.__dict__, learned_control=True), self.assertRaises(ValueError):
            classical_case(self.options)
        with patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='remote'), self.assertRaises(ValueError):
            classical_case(self.options)

    def test_distributed_long_straight_requires_matching_body_and_camera_sessions(self):
        from tempfile import TemporaryDirectory
        self.options.ticks = 8000
        self.options.localization_gnss_hz = 20
        self.options.classical = PROFILES/'m14-straight40-v1.json'
        self.options.metric_camera[1] = 's01-40'
        session = dict(case='s01-40', planner='classical', expected_physical_intervals=8000,
                       cruise_reference=False, gnss_hz=20)
        with TemporaryDirectory() as d:
            bridge = Path(d)/'bridge.json'
            with patch.dict(os.environ, STRATADRIVE_M12_BRIDGE=str(bridge)):
                bridge.write_text(json.dumps(session))
                self.assertEqual(classical_case(self.options)['ticks'], 8000)
                for change in [dict(case='s01-20'), dict(gnss_hz=10), dict(planner='learned'),
                               dict(expected_physical_intervals=4500), dict(cruise_reference=True)]:
                    bridge.write_text(json.dumps(session | change))
                    with self.subTest(change=change), self.assertRaises(ValueError):
                        classical_case(self.options)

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

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_extended_obstacle_requires_a_distinct_mission(self):
        self.options.metric_camera[1] = 's01-40-car'
        self.options.localization_gnss_hz = 20
        self.options.ticks = 8000
        self.options.classical = PROFILES/'m14-straight40-v1.json'
        with self.assertRaises(ValueError):
            classical_case(self.options)
        self.options.classical = PROFILES/'m14-stopped-car40-v1.json'
        self.assertEqual(classical_case(self.options)['target']['x_m'], 445)
        with self.assertRaises(ValueError):
            configure(self.options, self.route)
        route = load_route(HERE/'scenarios/m14_straight40_v1.json')
        self.assertEqual(configure(self.options, route)[1]['ticks'], 8000)

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_stopped_car_requires_its_own_route_header_and_target(self):
        self.options.metric_camera[1] = 's01-20-car'
        with self.assertRaises(ValueError):
            classical_case(self.options)
        self.options.classical = PROFILES/'m14-stopped-car20-v1.json'
        self.options.localization_gnss_hz = 20
        self.assertEqual(classical_case(self.options)['target']['x_m'], 145)
        self.assertEqual(configure(self.options, self.route)[0]['mode'], 'control')
        self.options.metric_camera[1] = 's01-20'
        with self.assertRaises(ValueError):
            classical_case(self.options)

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_crossing_requires_its_own_clock_and_frozen_target(self):
        self.options.metric_camera[1] = 's01-20-crossing'
        self.options.classical = PROFILES/'m14-crossing20-v1.json'
        self.options.localization_gnss_hz = 20
        config = classical_case(self.options)
        self.assertEqual(config['target']['start_tick'], 2980)
        self.assertEqual(configure(self.options, self.route)[1]['ticks'], 4500)
        raw = json.loads(self.options.classical.read_text())
        for key, value in (('x_m', 150), ('cross_speed_mps', 0), ('start_tick', 2000), ('stop_after_ticks', 1)):
            with patch.dict(raw['cases']['s01-20-crossing']['target'], {key: value}), \
                    patch.object(Path, 'read_text', return_value=json.dumps(raw)), self.assertRaises(ValueError):
                classical_case(self.options)
        self.options.classical = PROFILES/'m14-stopped-car20-v1.json'
        with self.assertRaises(ValueError):
            classical_case(self.options)

    @patch.dict(os.environ, STRATADRIVE_M12_BRIDGE='')
    def test_follow_requires_its_own_horizon_and_frozen_lead(self):
        self.options.metric_camera[1] = 's01-20-follow'
        self.options.classical = PROFILES/'m14-follow20-v1.json'
        with self.assertRaises(ValueError):
            classical_case(self.options)
        self.options.ticks = 6000
        self.options.localization_gnss_hz = 20
        self.assertEqual(classical_case(self.options)['target']['speed_mps'], 3.6)
        self.assertEqual(configure(self.options, self.route)[1]['ticks'], 6000)
        raw = json.loads(self.options.classical.read_text())
        case = raw['cases']['s01-20-follow']
        for values, key, value in ((case, 'follow_s', [40, 48.34]), (case['target'], 'speed_mps', 3.2),
                                   (case['target'], 'x_m', 32), (case['target'], 'decel_tick', 4900)):
            with patch.dict(values, {key: value}), patch.object(Path, 'read_text', return_value=json.dumps(raw)), \
                    self.assertRaises(ValueError):
                classical_case(self.options)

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
            with self.assertRaisesRegex(ValueError, 'unsupported M14 edge'):
                ground_support(None, {16: {'depth': {}}}, history)


class S01Car(unittest.TestCase):
    def test_requires_observed_car_and_matching_stop_request(self):
        scene = dict(stamp=[42, 7, 140, 900], times=[940, 1100], corridor=[1])
        candidate = dict(sequence=23, normal_stop=True, expiry_ns=1040)
        plan = dict(scene=scene, candidate=candidate, limits=[0]*9+[1, 1], reason=0, release_ns=960)
        track = dict(identity=[5, 140, 900, 1100], status=1, counts=4, relative=[20, 0], **{'class': 2})
        root = dict(frame=140, source_ns=900, request_ns=970, expiry_ns=1030)
        self.assertTrue(confirmed_plan(plan, track, root, 970, 23))
        self.assertFalse(confirmed_plan(plan, track, root, 970, 22))
        for entry, key, value in ((plan, 'reason', 6), (candidate, 'normal_stop', False),
                                  (track, 'counts', 3), (track, 'class', 7), (track, 'status', 0),
                                  (track, 'identity', [5, 139, 800, 1000]), (scene, 'corridor', [2]),
                                  (root, 'frame', 141), (root, 'source_ns', 901),
                                  (root, 'expiry_ns', 1041), (root, 'request_ns', 990)):
            with self.subTest(key=key), patch.dict(entry, {key: value}):
                self.assertFalse(confirmed_plan(plan, track, root, 970, 23))

    def test_unexpired_far_label_needs_fresh_far_depth(self):
        old = {'identity': [3, 100, 0, 200], 'counts': 0, 'reason': 3, 'class': 7,
               'status': 2, 'box': [1250, 658, 1310, 710]}
        current = dict(old, identity=[1, 110, 100, 300])
        history = [dict(scene=dict(stamp=[42, 7, 100, 0], tracks=[old]), release_ns=42),
                   dict(scene=dict(stamp=[42, 7, 110, 100], tracks=[current]), release_ns=142)]
        pairs = {110: dict(depth={})}
        with patch('m14_obstacle.read_pixels', return_value=bytes([10, 0, 0, 255]) * (2560*1536)):
            checks = verify_far_rechecks(None, pairs, history)
            self.assertEqual([(c['track_id'], c['rays']) for c in checks], [(3, 81)])
        with patch('m14_obstacle.read_pixels', return_value=bytes(2560*1536*4)), self.assertRaises(ValueError):
            verify_far_rechecks(None, pairs, history)
        history[-1]['release_ns'] = 200
        self.assertEqual(verify_far_rechecks(None, pairs, history), [])

    def test_target_must_be_stationary_at_the_expected_station(self):
        target = dict(name='stopped-car', blueprint='vehicle.audi.a2', x_m=145, y_m=0)
        metadata = dict(classical=dict(target=target), targets={'stopped-car': dict(type_id=target['blueprint'])})
        gt = {1: {'stopped-car': dict(pose=dict(location=[145, 0, 0]))}}
        rows = [dict(ego_gt=[REAR[0], 0, 0]), dict(frame=1, gap=10, target_speed=0)]
        self.assertEqual(check_target(metadata, gt, rows)['minimum_gap_m'], 10)
        for changes in (dict(gap=None), dict(target_speed=.1)):
            with patch.dict(rows[1], changes), self.assertRaises(ValueError):
                check_target(metadata, gt, rows)
        gt[1]['stopped-car']['pose']['location'][0] += 1
        with self.assertRaises(ValueError):
            check_target(metadata, gt, rows)


class S01Crossing(unittest.TestCase):
    def setUp(self):
        self.binding = dict(fixture_walker_actor='123', fixture_walker_start='2980',
                            fixture_walker_stop_after='3500', fixture_walker_mm_per_s='1200')
        profile = json.loads((PROFILES/'m14-crossing20-v1.json').read_text())
        body = dict(id=123, type_id='walker.pedestrian.0001', extent=[.25, .25, .9], center=[0]*3)
        self.meta = dict(classical=profile['cases']['s01-20-crossing'], targets={'pedestrian': body})
        self.gt = {}
        self.rows = [dict(frame=0, ego_gt=[REAR[0], 0, 0])]
        for i in range(1, 4501):
            y = -3.5 + .012*max(0, min(i, 3499)-2979)
            speed = 1.2 if 2980 <= i < 3500 else 0
            self.gt[i] = dict(pedestrian=dict(pose=dict(location=[143.5, y, 1], rotation=[0]*3),
                                              velocity_ue=[0, speed, 0]))
            self.rows.append(dict(ns=i*10_000_000, frame=i, gap=10, ego_gt=[125, 0, 0]))

    def measure(self, tick=3177):
        return check_crossing(self.meta, self.gt, self.rows, self.binding, tick*10_000_000)

    def test_minimum_is_not_final_gap_or_lane_minimum(self):
        self.rows[3250]['gap'] = 7
        self.rows[3630]['gap'] = 6
        result = self.measure()
        self.assertTrue(result['crossing']['passed'])
        self.assertEqual(result['crossing']['lane_minimum_gap_m'], 7)
        self.assertEqual(result['minimum_gap_m'], 6)
        self.assertEqual(result['final_gap_m'], 10)
        self.assertFalse(self.measure(3000)['crossing']['passed'])
        self.assertFalse(self.measure(3700)['crossing']['passed'])

    def test_script_claim_cannot_replace_motion_or_clearance(self):
        for obj, key, value in ((self.binding, 'fixture_walker_actor', '17'),
                                (self.gt[3120]['pedestrian'], 'velocity_ue', [0, 0, 0]),
                                (self.gt[3250]['pedestrian']['pose'], 'location', [143.5, 1, 1]),
                                (self.rows[3200], 'gap', None)):
            with self.subTest(key=key), patch.dict(obj, {key: value}), self.assertRaises(ValueError):
                self.measure()
        self.rows[3300]['ego_gt'][0] = 139
        self.assertFalse(self.measure()['crossing']['passed'])

    def test_walk_must_decelerate_on_command_and_come_to_rest(self):
        for tick in range(3500, 4501):
            actor = self.gt[tick]['pedestrian']
            speed = max(0, 1.2-.1*(tick-3499))
            previous = self.gt[tick-1]['pedestrian']['pose']['location'][1]
            actor['pose']['location'][1] = previous + .01*speed
            actor['velocity_ue'][1] = speed
        self.assertTrue(self.measure()['crossing']['passed'])
        for tick, velocity in ((3500, 1.2), (3507, .65), (3525, .06)):
            with self.subTest(tick=tick), patch.dict(self.gt[tick]['pedestrian'],
                    velocity_ue=[0, velocity, 0]), self.assertRaises(ValueError):
                self.measure()

    def test_single_loss_requires_every_pixel_and_unchanged_remaining_ids(self):
        old = {'identity': [9, 100, 0, 200_000_000], 'counts': 0, 'reason': 3, 'class': 2,
               'box': [1345.78, 654.39, 1370.8, 667.63]}
        walker = dict(old, identity=[5, 100, 0, 200_000_000], counts=4, reason=0)
        walker['class'] = 0
        current = dict(walker, identity=[5, 110, 100_000_000, 300_000_000])
        history = [dict(scene=dict(stamp=[42, 7, 100, 0], tracks=[walker, old]), release_ns=42_000_000),
                   dict(scene=dict(stamp=[42, 7, 110, 100_000_000], tracks=[current]), release_ns=142_000_000)]
        pairs = {110: dict(depth={}, detections=[dict(class_id=0)])}
        image = bytearray([10, 0, 0, 255]) * (2560*1536)
        with patch('m14_obstacle.read_pixels', return_value=image):
            self.assertEqual(verify_far_rechecks(None, pairs, history)[0]['rays'], 10368)
            with patch.dict(current, identity=[6, 110, 100_000_000, 300_000_000]), self.assertRaises(ValueError):
                verify_far_rechecks(None, pairs, history)
            for blue in (0, 5):
                image[(613*2560+1304)*4] = blue
                with self.subTest(blue=blue), self.assertRaises(ValueError):
                    verify_far_rechecks(None, pairs, history)

    def test_older_loss_is_not_a_new_detection_and_keeps_its_expiry(self):
        walker = {'identity': [8, 100, 100_000_000, 300_000_000], 'counts': 0, 'reason': 3,
                  'class': 0, 'box': [1184, 663, 1200, 700]}
        older = dict(walker, identity=[7, 90, 0, 200_000_000], reason=4)
        history = [dict(scene=dict(stamp=[42, 7, 100, 100_000_000], tracks=[walker, older]),
                        release_ns=142_000_000),
                   dict(scene=dict(stamp=[42, 7, 110, 200_000_000], tracks=[]), release_ns=242_000_000)]
        pairs = {110: dict(depth={}, detections=[])}
        with patch('m14_obstacle.read_pixels', return_value=bytes([10, 0, 0, 255]) * (2560*1536)):
            checks = verify_far_rechecks(None, pairs, history)
            self.assertEqual([item['track_id'] for item in checks], [8])
            with patch.dict(older, identity=[7, 90, 0, 250_000_000]), self.assertRaises(ValueError):
                verify_far_rechecks(None, pairs, history)

    def test_first_ranged_person_can_trigger_but_unassociated_pixels_cannot(self):
        scene = dict(stamp=[42, 7, 140, 900], times=[940, 1100], corridor=[1])
        plan = dict(scene=scene, candidate=dict(sequence=23, normal_stop=True, expiry_ns=1040),
                    limits=[0]*9+[1, 1], reason=0, release_ns=960)
        track = {'identity': [5, 140, 900, 1100], 'status': 0, 'counts': 1, 'relative': [20, 0], 'class': 0}
        root = dict(frame=140, source_ns=900, request_ns=970, expiry_ns=1030)
        self.assertTrue(confirmed_plan(plan, track, root, 970, 23, pedestrian=True))
        self.assertFalse(confirmed_plan(plan, track, root, 970, 23))
        scene['corridor'] = [2]
        self.assertFalse(confirmed_plan(plan, track, root, 970, 23, pedestrian=True))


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

    def test_extended_straight_measures_body_against_40_and_preserves_wheel_limit(self):
        origin = self.controls[0]['origin_ns']
        trigger = origin + 49_740_000_000
        controls = []
        for j in range(2487):
            t = origin + j*20_000_000
            target = min(39.64, max(0, (j-70)*.024))/3.6
            controls.append(dict(sequence=j, release_ns=t, origin_ns=origin, expiry_ns=t+30_000_001,
                                 target_mps=target))
        rows = []
        for j in range(8001):
            t = j*10_000_000
            index = (t-origin)//20_000_000
            selected = controls[index]['target_mps'] if 0 <= index < len(controls) else None
            rows.append(dict(ns=t, frame=j, speed=selected or 0, cross=0, heading_deg=0, selected_speed=selected,
                             normal=t < trigger, normal_stop=t >= trigger, rejection=0,
                             stop_trigger_ns=trigger if t >= trigger else 0))
        measure = tracking(rows, controls, extended=True)
        self.assertTrue(measure['passed'])
        self.assertAlmostEqual(measure['plateau_max_error_kmh'], .36)
        self.assertEqual(measure['plateau_samples'], 200)
        with patch.dict(rows[4200], speed=40.01/3.6):
            self.assertFalse(tracking(rows, controls, extended=True)['passed'])
        with patch.dict(rows[4100], speed=38.99/3.6):
            self.assertFalse(tracking(rows, controls, extended=True)['passed'])
        with patch.dict(controls[100], target_mps=1.):
            with self.assertRaises(ValueError):
                tracking(rows, controls, extended=True)

    def test_curve_has_its_own_fixed_window_and_post_stop_errors(self):
        controls = self.controls[:1180]
        stop = controls[0]['origin_ns'] + 23_600_000_000
        for control in controls:
            control['target_mps'] = min(control['target_mps'], 3.)
        rows = self.rows[:3501]
        for r in rows:
            if r['ns'] < stop:
                if r['selected_speed'] is not None:
                    r['selected_speed'] = r['speed'] = min(r['selected_speed'], 3.)
            else:
                r.update(stop_trigger_ns=stop, speed=0, selected_speed=None)
        result = tracking(rows, controls, curve=True)
        self.assertTrue(result['passed'])
        self.assertEqual(result['plateau_samples'], 200)
        self.assertEqual(result['requested_stop_ns'], stop)
        with patch.dict(rows[1445], speed=9.7/3.6):
            self.assertFalse(tracking(rows, controls, curve=True)['passed'])
        for r in rows[3000:]:
            r['cross'] = .31
        self.assertFalse(tracking(rows, controls, curve=True)['passed'])

    def test_full_window_and_transient(self):
        m = tracking(self.rows, self.controls)
        self.assertTrue(m['passed'])
        self.assertEqual(m['plateau_samples'], 200)
        self.rows[2060]['speed'] = 18.9/3.6  # First scored sample, no shifting after a late arrival.
        self.assertFalse(tracking(self.rows, self.controls)['passed'])
        self.rows[2060]['speed'] = 20/3.6
        self.rows[240]['speed'] = .5/3.6  # Launch spike, before settling.
        self.assertFalse(tracking(self.rows, self.controls)['passed'])

    def test_sensor_stop_does_not_retime_the_plateau(self):
        # The planner selects a stop between controller releases after the plateau.
        decision = self.trigger + 110_000_000
        trigger = self.trigger + 120_000_000
        for _ in range(6):
            prev = self.controls[-1]
            self.controls.append(dict(prev, sequence=len(self.controls),
                                      release_ns=prev['release_ns']+20_000_000,
                                      expiry_ns=prev['expiry_ns']+20_000_000))
        for row in self.rows:
            if row['ns'] >= self.trigger:
                row['stop_trigger_ns'] = trigger if row['ns'] >= trigger else 0
                if row['ns'] < trigger:
                    row['selected_speed'] = 20/3.6
        measured = tracking(self.rows, self.controls, stop_plan_ns=decision)
        self.assertTrue(measured['passed'])
        self.assertEqual(measured['plateau_samples'], 200)
        self.assertEqual(measured['requested_stop_ns'], trigger)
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
