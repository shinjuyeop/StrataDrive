"""Run with the generated S01 field profile first on PYTHONPATH."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class FieldTest(unittest.TestCase):
    def setUp(self):
        from m12_1b_transport import PreviousWidth
        resize = SimpleNamespace(handle=1, library=SimpleNamespace(strata_m14_select=Mock(return_value=0)))
        self.selector = PreviousWidth(resize)
        self.selector.apply(True)

    def test_side_car_does_not_toggle_or_disappear(self):
        raw = [(2, .84, [430, 235, 530, 325]), (2, .62, [860, 226, 960, 255])]
        for detections in (raw, raw[::-1]):
            step, boxes = self.selector.finish(detections)
            self.assertEqual(step, .5)
            self.assertEqual([b[:2] for b in boxes], [list(d[:2]) for d in detections])
            self.assertTrue(self.selector.wider)

    def test_ambiguous_centre_and_missing_input_restore_focus(self):
        for other in ([455, 245, 510, 312], [510, 245, 620, 312]):
            self.selector.apply(True)
            self.selector.finish([(2, .81, [430, 235, 530, 325]), (2, .61, other)])
            self.assertFalse(self.selector.wider)
        self.selector.apply(True)
        self.assertEqual(self.selector.finish([]), (.5, []))
        self.assertFalse(self.selector.wider)

    def test_record_an_individual_loss_without_requiring_a_missing_scene(self):
        from m12_wall_shadow import lost_measurement
        lost = dict(status=2, observations=1, reason=4, frame=100)
        self.assertTrue(lost_measurement(dict(status=0, frame=107, tracks=[lost])))
        for change in (dict(frame=93), dict(observations=0), dict(status=0), dict(reason=3)):
            self.assertFalse(lost_measurement(dict(status=0, frame=107, tracks=[dict(lost, **change)])))
        self.assertTrue(lost_measurement(dict(status=1, tracks=[dict(lost, observations=4, reason=9)])))
        self.assertFalse(lost_measurement({}))


if __name__ == '__main__':
    unittest.main()
