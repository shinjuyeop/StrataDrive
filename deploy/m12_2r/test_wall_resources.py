from pathlib import Path
import tempfile
import unittest

from wall_resources import resource_peaks, throttle_counts, transport


class WallResourceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "log"

    def test_package_counts_are_deltas_per_cpu_and_resets_are_rejected(self):
        data = "cpu,package_throttle_count\n0,500\n1,504\n0,502\n1,506\n2,unavailable\n"
        self.path.write_text(data)
        self.assertEqual(throttle_counts(self.path), {"0": 2, "1": 2})
        self.path.write_text(data + "0,1\n")
        with self.assertRaisesRegex(ValueError, "reset"):
            throttle_counts(self.path)

    def test_board_means_do_not_change_existing_verdict_format(self):
        self.path.write_text(
            "RAM 1/8MB CPU [0%@900,50%@900] GR3D_FREQ 99% tj@60C VDD_IN 13000mW\n"
            "RAM 2/8MB CPU [25%@900,75%@900] GR3D_FREQ 1% tj@62C VDD_IN 14000mW\n")
        summary = resource_peaks(self.path, include_means=True)
        self.assertEqual(summary.pop("mean_cpu_percent"), 37.5)
        self.assertEqual(summary.pop("mean_gpu_percent"), 50)
        self.assertEqual(summary, resource_peaks(self.path))
        self.assertEqual(summary["max_gpu_percent"], 99)
        self.path.write_text(self.path.read_text().replace("tj@60C", ""))
        with self.assertRaisesRegex(ValueError, "partial"):
            resource_peaks(self.path, include_means=True)

    def test_percentile_uses_complete_pairs_in_source_order(self):
        pairs = [dict(source_ns=i, rgb_bytes=40, depth_bytes=60, start_to_ack_ns=i*1000000)
                 for i in range(1, 21)]
        result = transport(pairs)
        self.assertEqual(result["mean_bytes"], 100)
        self.assertEqual(result["start_to_ack_ms"]["p95"], 19)
        for bad in ([], pairs[::-1], pairs + pairs[-1:], [dict(pairs[0], depth_bytes=0)]):
            with self.assertRaises(ValueError):
                transport(bad)
