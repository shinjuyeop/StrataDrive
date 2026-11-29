import copy
import unittest

from render_box_packet import BOX, HEADER, MAX_BOXES, packet


class RenderBoxPacket(unittest.TestCase):
    def setUp(self):
        self.binding = dict(run="ab" * 16, epoch=42, world=5, generation=6)
        self.renderer = dict(
            instance="bc" * 16, calibration_sha256="ef" * 32, camera_id=17, world=4
        )
        self.mapping = dict(
            physical_source_ns=80, renderer_source_ns=10, original_acquisition_end_ns=60
        )
        self.row = dict(
            scene_sha256="12" * 32,
            physical_frame=71,
            renderer_frame=7,
            original_acquisition_ns=40,
            callback_ns=72,
            end_ns=90,
            detections=[dict(class_id=0, score=0.75, box=[1.25, 2, 3, 4])],
        )

    def encode(self, row):
        return packet(self.binding, self.renderer, bytes(32), self.mapping, row)

    def test_order_clocks_and_full_precision_boxes(self):
        data = self.encode(self.row)
        fields = HEADER.unpack_from(data)
        self.assertEqual(fields[0], b"RBX1")
        self.assertEqual(
            fields[6:], (42, 5, 6, 4, 17, 71, 80, 7, 10, 40, 60, 72, 90, 1)
        )
        self.assertEqual(BOX.unpack_from(data, HEADER.size), (0, 0.75, 1.25, 2, 3, 4))

    def test_empty_and_largest_result_fit_native_buffer(self):
        for n in (0, MAX_BOXES):
            data = self.encode(dict(self.row, detections=self.row["detections"] * n))
            self.assertEqual(len(data), HEADER.size + n * BOX.size)
            self.assertLessEqual(len(data), 4608)

    def test_rejects_short_hash_and_reversed_clock(self):
        for change in (dict(scene_sha256="12" * 31), dict(end_ns=71)):
            with self.assertRaises(ValueError):
                self.encode(dict(self.row, **change))

    def test_rejects_invalid_or_excess_boxes(self):
        for key, value in (
            ("class_id", True),
            ("class_id", 9),
            ("score", float("nan")),
            ("box", [0, 0, float("inf"), 4]),
            ("box", [1, 1, 1, 5]),
        ):
            row = copy.deepcopy(self.row)
            row["detections"][0][key] = value
            with self.assertRaises(ValueError):
                self.encode(row)
        with self.assertRaises(ValueError):
            self.encode(
                dict(self.row, detections=self.row["detections"] * (MAX_BOXES + 1))
            )
