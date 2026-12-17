"""Host checks for exact ownership of the 2K camera bytes."""
import array
from types import SimpleNamespace
import unittest

from m12_wall_shadow import camera_pixels


class CameraCopy(unittest.TestCase):
    def test_owned_snapshot_survives_source_reuse(self):
        pixels = bytearray(range(256)) * (2560*1536*4//256)
        expected = bytes(pixels)
        copies = []
        for source in (memoryview(pixels), memoryview(pixels).toreadonly(), expected):
            result = camera_pixels(SimpleNamespace(raw_data=source))
            copies.append(result)
            self.assertIs(type(result), bytes)
            self.assertEqual(result, expected)
        pixels[0] = 0xff
        for copy in copies:
            self.assertEqual(copy, expected)

    def test_reject_non_byte_or_non_contiguous_buffers_and_short_input(self):
        for raw in (b"short", memoryview(bytearray(16))[::2], array.array("H", [1])*(2560*1536*2)):
            with self.assertRaises((BufferError, ValueError)):
                camera_pixels(SimpleNamespace(raw_data=raw))


if __name__ == "__main__":
    unittest.main()
