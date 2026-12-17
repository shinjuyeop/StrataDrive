"""Isolated checks for the Horizon --early camera reader."""
import os
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from m12_wall_shadow import WallShadow, prepare_horizon_rgb


class EarlyPreparation(unittest.TestCase):
    def setUp(self):
        cfg = dict(mode="infer", frames="run", live_planner=True, period_frames=7, nx_metric=True)
        with patch.dict(os.environ, STRATADRIVE_M13_WALL_ACTIVE="classical"):
            self.camera = WallShadow(Path("."), cfg)
        self.camera.identity = {}
        self.pool = self.camera.early_pool = Mock()
        self.job = self.pool.submit.return_value = Future()
        self.addCleanup(self.camera.stop)

    def test_at_most_one_job_and_no_cross_pairing(self):
        self.camera.receive("rgb", SimpleNamespace(frame=9))
        self.camera.receive("depth", SimpleNamespace(frame=10))
        self.assertTrue(self.camera.queue.empty())
        self.camera.receive("rgb", SimpleNamespace(frame=10))
        self.assertIsNone(self.camera.queue.get_nowait()["rgb"][2])
        self.job.set_result(None)
        self.camera.receive("depth", SimpleNamespace(frame=9))
        self.assertIs(self.camera.queue.get_nowait()["rgb"][2], self.job)
        self.pool.submit.assert_called_once()

    def test_duplicate_job_and_shutdown(self):
        image = SimpleNamespace(frame=42)
        self.camera.receive("rgb", image)
        self.camera.receive("rgb", image)
        self.assertEqual(self.camera.errors, ["duplicate rgb"])
        self.pool.submit.assert_called_once()
        self.camera.stop()
        self.pool.shutdown.assert_called_once_with(wait=True, cancel_futures=True)

    def test_same_projection_and_original(self):
        raw = np.arange(1536*2560*4, dtype=np.uint8).reshape(1536, 2560, 4)
        expected = cv2.remap(raw, *self.camera.maps, interpolation=cv2.INTER_LINEAR)
        image = SimpleNamespace(raw_data=raw.tobytes())
        original, color, begin, end = prepare_horizon_rgb(image, self.camera.maps)
        self.assertEqual(original, image.raw_data)
        self.assertEqual(color, expected.tobytes())
        self.assertLess(begin, end)
        self.assertRaises(ValueError, prepare_horizon_rgb, SimpleNamespace(raw_data=b"bad"), self.camera.maps)


if __name__ == "__main__":
    unittest.main()
