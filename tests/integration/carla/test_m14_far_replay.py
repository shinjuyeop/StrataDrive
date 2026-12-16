"""Optical and range diagnostics cannot grant authority to drive."""
import unittest
from unittest.mock import Mock

import numpy as np

from deploy.m14_camera_views import predict
from m14_far_replay import measure, offsets, vehicle_label
from m14_long_range import projection
from m14_range_replay import surface


class FarOptics(unittest.TestCase):
    def setUp(self):
        self.image = np.zeros((1536, 2560, 4), dtype=np.uint8)
        self.box = [1278., 650., 1282., 674.]
        value = round(105*16777215/1000)
        self.image[650:674, 1278:1282, :3] = [value >> 16, (value >> 8) & 255, value & 255]
        self.detection = dict(class_id=0, box=self.box, score=.82)
        self.truth = dict(box=self.box, range_m=105.)

    def test_diagnostic_support_preserves_twenty_distinct_pixels_and_horizon(self):
        self.assertIsNone(surface(self.image, self.box, 0., limit=120))
        self.assertIsNone(surface(self.image, self.box, 0., wide_support=True))
        self.assertAlmostEqual(surface(self.image, self.box, 0., limit=120, wide_support=True), 105., places=3)
        self.image[654:] = 0
        self.assertIsNone(surface(self.image, self.box, 0., limit=120, wide_support=True))

    def test_diagnostic_selects_by_score_and_audits_background(self):
        result = measure(0, self.truth, [self.detection], self.image, True)
        self.assertTrue(result['rgb'])
        self.assertLess(result['error_m'], .5)
        other = dict(self.detection, box=[1100., 650., 1105., 674.], score=.95)
        for candidates in ([other, self.detection], [dict(self.detection, class_id=2)]):
            self.assertFalse(measure(0, self.truth, candidates, self.image, True)['rgb'])
        self.assertEqual(list(offsets(self.detection, self.truth, self.image)), [None]*4)

    def test_depth_watch_requires_ground_height_and_independent_columns(self):
        from m14_depth_watch import raised
        from unittest.mock import patch
        with self.assertRaises(ValueError):
            raised(self.image[:, :, 0])
        self.assertIsNone(raised(self.image))
        with patch('m14_depth_watch.projection', return_value=dict(offset_m=0, slope=0)):
            hit, = raised(self.image)
            self.assertAlmostEqual(hit['range_m'], 105., delta=.5)
            self.assertGreaterEqual(hit['support'], 20)
            self.assertLess(abs(hit['lateral_m']), .05)
            self.image[:, 1279:1282] = 0
            self.assertEqual(raised(self.image), [])

    def test_depth_watch_does_not_merge_touching_objects_at_different_ranges(self):
        from m14_depth_watch import raised
        from unittest.mock import patch
        value = round(90*16777215/1000)
        self.image[650:674, 1282:1286, :3] = [value >> 16, (value >> 8) & 255, value & 255]
        with patch('m14_depth_watch.projection', return_value=dict(offset_m=0, slope=0)):
            near, far = raised(self.image)
            self.assertLess(near['forward_m'], 91.)
            self.assertGreater(far['forward_m'], 104.)
            self.image[654:] = 0
            self.assertEqual(raised(self.image), [])

    def test_horizon_returns_original_pixel_coordinates(self):
        raw = self.image[480:1056, 800:1760].copy().tobytes()
        worker = Mock()
        for view, box in [('center', [478, 170, 482, 194]), ('horizon', [476, 276, 484, 324]),
                          ('zoom4', [472, 264, 488, 360]), ('zoom6', [468, 252, 492, 396])]:
            worker.infer.return_value = ([(0, .82, box)], [1000])
            output = predict(worker, raw, view)
            self.assertEqual(output['detections'][0]['box'], self.box)
            self.assertEqual(len(worker.infer.call_args.args[0]), 960*576*4)

    def test_lane_summary_keeps_gaps_and_unobserved_ground(self):
        from m14_depth_watch import lane_summary
        with self.assertRaises(ValueError):
            lane_summary([])
        result = lane_summary([(120, None), (118, 118), (90, 115), (None, None), (120, 110)])
        self.assertEqual(result['first_cell_m'], 118)
        self.assertEqual(result['first_index'], 1)
        self.assertEqual(result['occupied'], 3)
        self.assertEqual(result['missing_after_first'], 1)
        self.assertEqual(result['insufficient_ground'], 2)
        self.assertIsNone(lane_summary([(120, None)])['first_cell_m'])

    def test_ground_screen_has_an_explicit_range_limit(self):
        for limit in (79, 121, 120.5):
            with self.assertRaises(ValueError):
                projection(self.image, horizon=limit)
        self.assertIsNone(projection(self.image, horizon=120))

    def test_joint_input_maps_both_halves_and_discards_crossing_boxes(self):
        from deploy.m14_camera_views import dual_image, remap
        raw = self.image[480:1056, 800:1760].copy().tobytes()
        canvas = np.frombuffer(dual_image(raw), np.uint8).reshape(576, 960, 4)
        self.assertTrue(np.array_equal(canvas[:288], self.image[544:832, 800:1760]))
        self.assertTrue(np.array_equal(canvas[288::2, ::2], self.image[600:744, 1040:1520]))
        mapped = remap([(0, .8, [478, 106, 482, 130]),
                        (0, .9, [476, 388, 484, 436]), (0, .95, [470, 270, 510, 296])])
        self.assertEqual([item['view'] for item in mapped], ['center', 'horizon'])
        self.assertEqual([item['box'] for item in mapped], [self.box, self.box])

    def test_long_range_credit_does_not_change_existing_screen(self):
        from m14_route_candidates import screen
        args = (60., 1000., 3.86, 2.98863220214844, .330520861, .49827)
        original = screen(*args, 80.)
        proposed = screen(*args, 80., decel=1.5)
        self.assertLess(proposed['range_margin_m'], 0)
        self.assertAlmostEqual(proposed['minimum_camera_range_m'], 101.96396, places=5)
        self.assertAlmostEqual(proposed['route_required_m'], 775.165, places=3)
        self.assertLess(original['range_margin_m'], proposed['range_margin_m'])
        self.assertEqual(screen(*args, 80.), original)
        with self.assertRaises(ValueError):
            screen(*args, 120., decel=0.)

    def test_mismatched_rgb_source_is_rejected(self):
        from m14_far_replay import scenes
        from unittest.mock import patch
        config = {'profile': dict(camera_width=2560, camera_height=1536, camera_fov_deg=90,
                                  camera_pitch_deg=-5), 'targets': {'pedestrian': {}}}
        exposure = dict(frame=1, source_ns=4, rgb=dict(frame=1, source_ns=3), depth=dict(frame=1, source_ns=4))
        pose = dict(location=[0, 0, 0], rotation=[0, -5, 0])
        item = dict(frame=1, rgb_pose=pose, depth_pose=pose)
        from pathlib import Path
        with patch('m14_far_replay.read_json', return_value=config), \
                patch('m14_far_replay.json_rows', side_effect=[[item], [exposure]]), self.assertRaises(ValueError):
            list(scenes(Path('unused')))

    def test_transmitted_band_preserves_every_detector_pixel(self):
        from deploy.m14_camera_views import dual_image
        pixels = np.random.default_rng(23).integers(0, 256, (576, 960, 4), dtype=np.uint8)
        self.assertEqual(dual_image(pixels.tobytes()), dual_image(pixels[64:352].tobytes()))
        with self.assertRaises(ValueError):
            dual_image(pixels[64:351].tobytes())

    def test_timed_playback_checks_digest_and_sequence(self):
        from deploy.m14_far_latency import HEADER, infer
        import hashlib
        import io
        import json
        raw = self.image.tobytes()
        crop = self.image[544:832, 800:1760].tobytes()
        sha = hashlib.sha256(crop).digest()
        proc = Mock()
        proc.stdin = io.BytesIO()
        proc.stdout = io.BytesIO(json.dumps(dict(seq=42, digest=sha.hex())).encode())
        infer(proc, 42, raw, True)
        self.assertEqual(proc.stdin.getvalue(), HEADER.pack(42, sha)+crop)
        for item in (dict(seq=41, digest=sha.hex()), dict(seq=42, digest='bad')):
            proc.stdout = io.BytesIO(json.dumps(item).encode())
            with self.assertRaises(ValueError):
                infer(proc, 42, raw, True)

    def test_sweep_checks_actual_displacement_and_time(self):
        from copy import deepcopy
        from m14_far_replay import verify_sweep
        rows = [dict(index=i, frame=100+2*i, elapsed=13.+.1*i, lateral=-3.5,
                     actor=dict(pose=dict(location=[132., -3.5, .95]), velocity_ue=[0., 0., 0.]),
                     camera=dict(location=[i*60/36, 0., 1.6953], rotation=[0., -5., 0.]))
                for i in range(34)]
        verify_sweep(rows)
        for field, value in [('index', 2), ('elapsed', 14.), ('frame', 123),
                             ('camera', rows[0]['camera'])]:
            changed = deepcopy(rows)
            changed[5][field] = value
            with self.assertRaises(ValueError):
                verify_sweep(changed)
        rows[5]['actor']['pose']['location'][0] += 1
        with self.assertRaises(ValueError):
            verify_sweep(rows)

    def test_lost_surface_interrupts_four_frame_confirmation(self):
        from m14_far_replay import score, VIEWS, MODEL, RESIZE
        from unittest.mock import patch
        from pathlib import Path
        import hashlib
        import tempfile
        detector = dict(detections=[self.detection])
        row = dict(sha256=hashlib.sha256(b'rgb').hexdigest(), **dict.fromkeys(VIEWS, detector))
        data = dict(model=MODEL, library=RESIZE, rows=[row]*5, backend='test')
        samples = [('pedestrian', self.truth, dict(rgb=dict(frame=i), lateral=-3.5, depth={}), i != 2)
                   for i in range(5)]
        with tempfile.TemporaryDirectory() as tmp, patch('m14_far_replay.read_json', side_effect=[data, []]), \
                patch('m14_far_replay.probe_scenes', return_value=samples), \
                patch('m14_far_replay.crop', return_value=b'rgb'), \
                patch('m14_far_replay.read_pixels', return_value=self.image.tobytes()):
            results = Path(tmp)/'results.json'
            results.write_text('{}')
            summary = score([Path(tmp)], results, probe=True)['trials'][0]
            self.assertEqual(summary['visible'], 4)
            wide = summary['views']['dual_wide']
            self.assertEqual(wide['within_half_m'], 4)
            self.assertIsNone(wide['first_four_at_m'])
            self.assertEqual(wide['max_consecutive_misses_or_over_half_m'], 1)

    def test_temporary_map_never_replaces_existing_content(self):
        from pathlib import Path
        import tempfile
        from m14_visibility_probe import map_asset
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asset = root/'OpenDriveMap.xodr'
            with self.assertRaisesRegex(ValueError, 'interrupted'):
                with map_asset(root, True) as name:
                    self.assertEqual(name, 'OpenDriveMap')
                    self.assertTrue(asset.is_file())
                    raise ValueError('interrupted')
            self.assertFalse(asset.is_symlink())
            asset.write_text('existing')
            with self.assertRaises(FileExistsError), map_asset(root, True):
                self.fail()
            self.assertEqual(asset.read_text(), 'existing')

    def test_abba_rejects_changed_detection_and_keeps_late_exposures(self):
        from deploy.m14_far_latency import contrast, SIZE, MODEL, RESIZE
        import json
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp)/str(i) for i in range(4)]
            for i, path in enumerate(paths):
                size = SIZE if i in (0, 3) else SIZE//2
                meta = dict(bytes_per_frame=size, model=MODEL, library=RESIZE, version='test')
                row = dict(frame=3, source_ns=7, rgb='a', depth='b', measured={}, timing_ms=dict(total=99+i),
                           reply=dict(seq=10, digest=str(size), detections=[]))
                data = dict(runtime=meta, driving=False, period_ms=100, rows=[row])
                path.write_text(json.dumps(data))
            stats = contrast(paths)
            for section in ('full', 'band'):
                self.assertEqual(stats[section]['over_100_ms'], 1)
            row['reply']['detections'].append(self.detection)
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                contrast(paths)


class VehicleLabels(unittest.TestCase):
    def test_top_score_before_geometry_never_changes_class_metric(self):
        from unittest.mock import patch
        truth = dict(box=[10., 10., 30., 30.], range_m=112.)
        good = dict(box=truth['box'], class_id=7, score=.70)
        off = dict(box=[40., 40., 60., 60.], class_id=2, score=.75)
        with patch('m14_far_replay.surface', return_value=111.50) as distance:
            self.assertEqual(vehicle_label(truth, [dict(good, class_id=0)], None), 'missing')
            self.assertEqual(vehicle_label(truth, [good, off], None), 'wrong_box')
            self.assertFalse(measure(2, truth, [good], None, True)['rgb'])
            distance.assert_not_called()
            for label, expected in ((7, 'truck'), (2, 'car'), (5, 'bus')):
                self.assertEqual(vehicle_label(truth, [dict(good, class_id=label)], None), expected)
            for value in (None, 111.49, 112.51):
                distance.return_value = value
                self.assertEqual(vehicle_label(truth, [good], None), 'wrong_range')
