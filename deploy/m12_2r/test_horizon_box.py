"""Original 2560 x 1536 samples only. No model inference or route qualification."""
import unittest

from audit_horizon_box import full_depth, samples


class DepthBox(unittest.TestCase):
    box = [1324.86, 658.02, 1333.66, 672.41]

    def setUp(self):
        self.raw = bytearray(2560*1536*4)
        for y in range(658, 673):
            for x in range(1324, 1334):
                self.write(x, y, 110)

    def write(self, x, y, meters):
        offset = 4*(2560*y+x)
        self.raw[offset:offset+3] = round(meters*16777215/1000).to_bytes(3, 'big')

    def test_distinct_samples_and_all_pixel_bounds(self):
        self.assertEqual(samples(self.box), 15)
        result = full_depth(self.raw, self.box)
        self.assertEqual((result["pixels"], result["interior"]), (150, 104))
        self.assertTrue(result["eligible"])
        # Axial depth differs from horizontal range for the pitched camera.
        self.assertAlmostEqual(result["nearest_m"], 110.363, places=3)

    def test_partial_pixel_on_last_row_cannot_be_ignored(self):
        for meters in (79, 0, 1000):
            self.write(1333, 672, meters)
            self.assertFalse(full_depth(self.raw, self.box)["eligible"])

    def test_invalid_camera_or_small_footprint(self):
        with self.assertRaises(ValueError):
            samples([-1, 0, 1, 1])
        with self.assertRaises(ValueError):
            full_depth(b"invalid", self.box)
        self.assertFalse(full_depth(self.raw, [1325, 659, 1329, 663])["eligible"])


if __name__ == "__main__":
    unittest.main()
