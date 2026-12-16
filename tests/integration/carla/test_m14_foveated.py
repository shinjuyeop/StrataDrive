import unittest

import numpy as np

from deploy.m14_foveated import (
    WIDTH, HEIGHT, W, H, HORIZON, SCALES, PROFILES, axis_map, distinct_groups, project_box, vehicle_overlap,
)


class FoveatedProjection(unittest.TestCase):
    def test_monotonic_axes_fix_horizon_and_preserve_full_bounds(self):
        for scale in SCALES.values():
            for length, pivot, source in ((W, WIDTH/2, WIDTH), (H, HORIZON, HEIGHT)):
                y = axis_map(np.arange(length+1), length, pivot, scale)
                self.assertTrue(np.all(np.diff(y) > 0))
                self.assertAlmostEqual(y[0], 0.)
                self.assertAlmostEqual(y[-1], source)
                mid = pivot*length/source
                eps = 1e-4
                a, b, c = axis_map(np.array([mid-eps, mid, mid+eps]), length, pivot, scale)
                self.assertAlmostEqual(b, pivot)
                self.assertAlmostEqual((c-a)/(2*eps), scale)

    def test_uniform_and_central_boxes_return_to_source_coordinates(self):
        box = [400., 200., 525., 332.]
        np.testing.assert_allclose(project_box(box, SCALES['uniform']), np.array(box)*WIDTH/W)
        for scale in SCALES.values():
            self.assertEqual(project_box([0, 0, W, H], scale), [0, 0, WIDTH, HEIGHT])
            self.assertTrue(project_box(box, scale)[0] < WIDTH/2 < project_box(box, scale)[2])
        self.assertEqual(box, [400., 200., 525., 332.])
        for bad in ([1, 2, 1, 3], [0, 0, W+1, H], [0, 0, 5, np.nan], [1, 2]):
            with self.assertRaises(ValueError):
                project_box(bad, 1.)

    def test_square_profile_preserves_local_angular_ratio(self):
        step = PROFILES['square']['square']
        self.assertEqual(project_box([0, 0, W, H], step), [0, 0, WIDTH, HEIGHT])
        dx, dy = W / 640, H / 640
        y = HORIZON * H / HEIGHT
        box = project_box([W/2, y, W/2+dx, y+dy], step)
        self.assertAlmostEqual(box[2]-box[0], box[3]-box[1], places=4)
        for invalid in ([0, 1], [1], [1, np.nan], [3, .25]):
            with self.assertRaises(ValueError):
                project_box([0, 0, W, H], invalid)

    def test_coarse_vehicle_count_does_not_double_count_or_include_pedestrians(self):
        box = [3, 5, 13, 15]
        def row(labels, distance):
            objects = [dict(class_id=k, box=box) for k in labels]
            return dict(box=box, range_m=distance, square=dict(detections=objects))
        result = vehicle_overlap([row([5, 7], 102), row([0], 101), row([2], 98)], 'square')
        self.assertEqual(result['window'], '101')
        self.assertEqual((result['matched'], result['beyond_102m'], result['longest_miss']), (2, 1, 1))

    def test_duplicate_archive_between_sets_is_not_independent(self):
        samples = [[{'sha256': 'first'}], [{'sha256': 'second'}]]
        self.assertEqual(distinct_groups(samples), 2)
        with self.assertRaises(ValueError):
            distinct_groups(samples+samples)


class TimedFullFrame(unittest.TestCase):
    def test_zstd_bounds_before_decode(self):
        from io import BytesIO
        from unittest.mock import Mock
        from deploy.m14_far_latency import LENGTH, read_compressed

        codec = Mock(packed=bytearray(64))
        for n, data in [(0, b''), (65, b'a'*65), (2, b'a')]:
            with self.assertRaises(ValueError):
                read_compressed(BytesIO(LENGTH.pack(n)+data), codec, b'hash')
        codec.decompress.assert_not_called()
        codec.output.raw = b'restored'
        self.assertEqual(read_compressed(BytesIO(LENGTH.pack(2)+b'ab'), codec, b'hash'), b'restored')
        codec.decompress.assert_called_once_with(0, b'ab', 2, b'hash')

    def test_full_frame_comparison_rejects_changes_and_keeps_delays(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from deploy.m14_far_latency import contrast, MODEL, RESIZE, SIZE

        with TemporaryDirectory() as tmp:
            paths = [Path(tmp)/str(i) for i in range(4)]
            for i, p in enumerate(paths):
                packed = i in (1, 2)
                runtime = dict(model=MODEL, library=RESIZE, version='test', foveated=True,
                               bytes_per_frame=SIZE, zstd=packed)
                row = dict(frame=4, source_ns=7, depth='d', rgb='r', measured={}, timing_ms=dict(total=99+i),
                           reply=dict(seq=10, digest='restored', detections=[], payload_bytes=2 if packed else SIZE))
                data = dict(runtime=runtime, driving=False, period_ms=100, rows=[row])
                p.write_text(json.dumps(data))
            report = contrast(paths, foveated=True)
            self.assertEqual(report['payload_bytes'], [SIZE, 2, 2, SIZE])
            self.assertEqual(report['zstd']['over_100_ms'], 1)
            with self.assertRaises(ValueError):
                contrast(paths)
            for item, key, new in [(runtime, 'zstd', True), (row['reply'], 'digest', 'damaged'),
                                   (row['reply'], 'payload_bytes', 1), (row, 'depth', 'new')]:
                old = item[key]
                item[key] = new
                paths[3].write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    contrast(paths, foveated=True)
                item[key] = old
