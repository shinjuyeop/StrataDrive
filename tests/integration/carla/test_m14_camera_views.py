"""The camera crop is a diagnostic. Off-centre and hidden objects stay in the ledger."""
import copy
import unittest

from deploy.m14_camera_views import MODEL, RESIZE, report


class CameraViewComparison(unittest.TestCase):
    def setUp(self):
        box = [60., 650., 120., 710.]
        detection = dict(class_id=0, score=.9, box=box)
        wide = dict(times_ms=[2., 30., 1., 33.], detections=[detection])
        center = dict(times_ms=[2., 31., 1., 34.], detections=[])
        self.row = dict(frame=10, target='pedestrian', visible=True, reference=[detection],
                        box=box, range_m=50., wide=wide, center=center)
        self.data = dict(model=MODEL, library=RESIZE, backend='test', rows=[self.row])

    def test_off_axis_miss_is_counted_even_when_target_outside_crop(self):
        self.data['rows'].append(dict(self.row, frame=20, visible=False))
        result = report(self.data)
        self.assertEqual(result['exposures'], 2)
        self.assertEqual(result['visible']['pedestrian 50-80'],
                         dict(samples=1, clipped=1, reference=1, wide=1, center=0))
        self.assertFalse(result['control_enabled'] or result['realtime_evaluated'])

    def test_detection_must_match_class_and_projected_box(self):
        for detection in (dict(class_id=2, box=self.row['box']), dict(class_id=0, box=[1, 1, 4, 4])):
            self.row['center']['detections'] = [detection]
            self.assertEqual(report(self.data)['visible']['all']['center'], 0)

    def test_bad_source_and_invalid_timings_are_rejected(self):
        for key in ('library', 'model'):
            with self.assertRaises(ValueError):
                report(dict(self.data, **{key: 'wrong'}))
        with self.assertRaises(ValueError):
            report(dict(self.data, rows=[self.row, copy.deepcopy(self.row)]))
        self.row['wide']['times_ms'][0] = float('nan')
        with self.assertRaises(ValueError):
            report(self.data)
