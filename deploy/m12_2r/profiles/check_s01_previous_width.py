"""Exercise the isolated S01 selector without loading a CUDA model."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from m12_1b_transport import PreviousWidth, restore_camera_box


class PreviousWidthTest(unittest.TestCase):
    centre = [400, 210, 560, 340]

    def setUp(self):
        self.select = Mock(return_value=0)
        resize = SimpleNamespace(handle=17, library=SimpleNamespace(strata_m14_select=self.select))
        self.selector = PreviousWidth(resize)
        self.select.assert_called_once_with(17, 0)

    def duplicate(self):
        return [(2, .60, self.centre), (7, .60, self.centre.copy())]

    def test_retain_labels_and_inverse_of_current_exposure(self):
        step, boxes = self.selector.finish(self.duplicate())
        self.assertEqual(step, .375)
        self.assertEqual(boxes, [[k, .60, restore_camera_box(self.centre, step)] for k in (2, 7)])
        self.select.assert_called_with(17, 2)
        step, boxes = self.selector.finish([(7, .62, self.centre)])
        self.assertEqual(step, .5625)
        self.assertEqual(boxes, [[7, .62, restore_camera_box(self.centre, step)]])
        self.select.assert_called_with(17, 2)
        self.assertEqual(self.selector.finish([]), (.5625, []))
        self.select.assert_called_with(17, 0)

    def test_shifted_or_other_objects_do_not_enter_third_view(self):
        for detections in (
                [(2, .8, self.centre), (7, .9, [401, 210, 560, 340])],
                [(2, .8, self.centre), (7, .9, [600, 210, 760, 340])],
                self.duplicate() + [(0, .7, [90, 60, 110, 140])],
                [(2, .599, self.centre), (7, .8, self.centre)],
                [(k, .8, [460, 210, 500, 260]) for k in (2, 7)],
                [(k, .8, [600, 210, 760, 340]) for k in (2, 7)]):
            with self.subTest(detections=detections):
                self.selector.finish([])
                _, boxes = self.selector.finish(detections)
                self.assertNotEqual(self.selector.view, 2)
                self.assertEqual([b[:2] for b in boxes], [[k, c] for k, c, _ in detections])

    def test_second_vehicle_or_smaller_box_ends_third_view(self):
        for detections in ([(2, .7, self.centre), (2, .7, [40, 210, 220, 330])],
                           [(2, .7, [445, 210, 515, 265])]):
            self.selector.finish(self.duplicate())
            step, _ = self.selector.finish(detections)
            self.assertEqual(step, .5625)
            self.assertNotEqual(self.selector.view, 2)

    def test_selection_failure_does_not_change_inverse(self):
        self.select.return_value = 1
        with self.assertRaises(RuntimeError):
            self.selector.finish(self.duplicate())
        self.assertEqual(self.selector.view, 0)


if __name__ == "__main__":
    unittest.main()
