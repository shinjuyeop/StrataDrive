"""Check exact PLAN history retention and isolated timing in the S01 profile."""
from contextlib import ExitStack
import gc
from io import BytesIO
import unittest
from unittest.mock import patch

from live_planning import CollectionTrace, PreparationTiming
from nx_metric_shadow import NativeMetricShadow


class History(unittest.TestCase):
    def test_snapshot_survives_overlap_and_eviction(self):
        with patch("nx_metric_shadow.subprocess.Popen") as process:
            native = NativeMetricShadow("test")
            proc = process.return_value
            proc.stdin = BytesIO()
            proc.stdout = BytesIO(b'{"pose":null}\n' * 2)
            def meta(first, end):
                return dict(run="run", session=21, episode=1, ego=2, rgb_sensor=3,
                            depth_sensor=4, clock=5, callback=6, yaw=0, lever=0,
                            poses=[(n, n*100, None, None, 0) for n in range(first, end)])
            native.push(meta(27, 539))
            timing = PreparationTiming(None)
            _, held, owner = native.snapshot(trace=timing)
            self.assertIn("decoded", timing.finish())
            native.push(meta(530, 1701), overlapping=True)
            _, latest, current = native.snapshot()
            self.assertEqual(current, owner)
            self.assertEqual(list(held), list(range(27, 539)))
            self.assertEqual(list(latest), list(range(1189, 1701)))
            self.assertEqual(latest[1700], (170000, None))
            with self.assertRaisesRegex(ValueError, "pose order"):
                native.push(meta(1702, 1703))
            self.assertEqual(native.samples, latest)

    def test_gc_intervals_scoped_to_reader(self):
        with ExitStack() as stack:
            monitor = CollectionTrace(stack)
            gc.collect(0)
            trace = PreparationTiming(None, monitor)
            gc.collect(0)
            data = trace.finish()
            start, end = [data["samples"][k][0] for k in ("begin", "end")]
            self.assertTrue(any(start <= a <= b <= end and generation == 0
                                for a, b, generation in data["collections"]))
            self.assertTrue(all(start < b and a < end for a, b, _ in data["collections"]))
        self.assertNotIn(monitor, gc.callbacks)


if __name__ == "__main__":
    unittest.main()
