"""Post-reply accounting across overlapping renderer and client clocks."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from m10_camera_phase_report import summarize


class CameraPhases(unittest.TestCase):
    def setUp(self):
        self.log = ["M10_CAMERA_V1 7 11 15 20 25 30 35 40 45 50 65"]
        self.renderer = {
            "ticks": [{"renderer_frame": 7, "tick_begin_ns": 10, "tick_end_ns": 32}],
            "raw": [{"frame": 7, "received_wall_ns": 60}],
            "mapped": [{"renderer_frame": 7, "callback_received_ns": 60}],
        }

    def test_only_part_after_reply_counts(self):
        _, report = summarize(self.renderer, self.log)
        parts = report["post_reply_components"]
        self.assertEqual(parts["query_wait"]["median_ms"], 0)
        self.assertEqual(parts["worker_dispatch"]["median_ms"], 3e-6)
        self.assertAlmostEqual(sum(p["median_ms"] for p in parts.values()), 28e-6)
        self.renderer["ticks"][0]["tick_end_ns"] = 70
        _, report = summarize(self.renderer, self.log)
        self.assertEqual(report["callback_before_reply"], 1)
        self.assertEqual(
            sum(p["median_ms"] for p in report["post_reply_components"].values()), 0
        )

    def test_mirrored_logger_output(self):
        _, report = summarize(self.renderer, self.log * 2)
        self.assertEqual(report["mirrored_log_lines"], 1)
        self.assertEqual(report["server_traces"], 1)

    def test_missing_duplicate_and_misordered_clocks_fail(self):
        for lines in (
            [],
            self.log + [self.log[0].replace("65", "66")],
            [self.log[0].replace("35 40", "41 40")],
        ):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                summarize(self.renderer, lines)
