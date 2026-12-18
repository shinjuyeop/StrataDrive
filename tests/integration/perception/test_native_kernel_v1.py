"""Native resize ABI boundaries and full-frame exact Pillow/tensor comparisons."""

import unittest

import numpy as np
from PIL import Image

from native_resize_fixture import resize_fixture

from physical_ai.perception.async_native_v1 import BgraPacket
from physical_ai.perception.contract import FrameIdentity
from physical_ai.perception.native_kernel_v1 import NativeResize
from physical_ai.perception.native_preprocess_v1 import prepare_packet


class NativeKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resize = resize_fixture(cls, NativeResize, "native_resize_v1.cpp")

    def compare(self, raw):
        expected = np.asarray(
            Image.frombytes("RGB", (3840, 2304), raw, "raw", "BGRX").resize(
                (960, 960), Image.Resampling.BILINEAR
            )
        )
        for threads in (1, 4):
            self.resize.threads = threads
            np.testing.assert_array_equal(self.resize.resize(raw), expected)

    def test_seeded_noise_alpha_and_boundary_impulses(self):
        rng = np.random.default_rng(9731)
        raw = rng.integers(0, 256, (2304, 3840, 4), dtype=np.uint8)
        self.compare(raw.tobytes())
        raw.fill(0)
        raw[:, 0, :3] = 255
        raw[0, :, 1] = 255
        raw[-1, :, 2] = 255
        raw[:, -1, 0] = 255
        raw[1100:1103, 1800:1803, :3] = 255
        self.compare(raw.tobytes())

    def test_constant_extremes_checkerboard_and_full_tensor(self):
        raw = np.empty((2304, 3840, 4), np.uint8)
        for value in (0, 255):
            raw.fill(value)
            self.compare(raw.tobytes())
        raw[::2, ::2] = [0, 255, 17, 1]
        raw[1::2, 1::2] = [255, 0, 231, 254]
        data = raw.tobytes()
        self.compare(data)
        packet = BgraPacket(FrameIdentity(1, 77, 1, 10_000_000), data, 1)
        old = prepare_packet(packet)
        new = self.resize.prepare(packet)
        for key in old[0]:
            np.testing.assert_array_equal(old[0][key], new[0][key])
        self.assertEqual(old[1:3], new[1:3])

    def test_rejects_layout_null_abi_and_invalid_threads(self):
        for raw in (b"", bytearray(3840 * 2304 * 4)):
            with self.assertRaises(ValueError):
                self.resize.resize(raw)
        self.assertEqual(self.resize.call(None, 0, None, 0, None, 0, 4), 1)
        before = self.resize.output.copy()
        self.resize.threads = 5
        with self.assertRaises(ValueError):
            self.resize.resize(bytes(3840 * 2304 * 4))
        np.testing.assert_array_equal(before, self.resize.output)
        self.resize.threads = 4


if __name__ == "__main__":
    unittest.main()
