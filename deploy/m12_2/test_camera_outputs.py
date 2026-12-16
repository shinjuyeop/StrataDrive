"""The functional vision service must not copy offline tensor diagnostics."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from m12_1b_perception import infer_detections
from physical_ai.perception.contract import FrameIdentity


class CameraOutputTest(unittest.TestCase):
    @patch('m12_1b_perception.digest', side_effect=AssertionError('unexpected diagnostic copy'))
    @patch('m12_1b_perception.decode')
    def test_only_validated_boxes_leave_live_detection(self, decode, digest):
        packet = SimpleNamespace(identity=FrameIdentity(42, 12, 7, 1000, 1, 1))
        detector = Mock()
        prepare = Mock(return_value=object())
        item = SimpleNamespace(class_id=2, score=.85, box=(3., 4., 15., 20.))
        decode.return_value = [item]
        times, boxes = infer_detections(prepare, detector, packet)
        prepare.assert_called_once_with(packet)
        detector.raw.assert_called_once_with(prepare.return_value)
        decode.assert_called_once_with(detector.raw.return_value, 4)
        self.assertEqual(boxes, [(2, .85, [12., 16., 60., 80.])])
        self.assertEqual(len(times), 4)
        self.assertGreaterEqual(times[3], sum(times[:3]))
        digest.assert_not_called()
        item.score = float('nan')
        with self.assertRaises(ValueError):
            infer_detections(prepare, detector, packet)


if __name__ == '__main__':
    unittest.main()
