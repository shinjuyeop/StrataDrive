"""Run the live planner suite against the generated --reuse profile on Linux."""
from contextlib import ExitStack
import hashlib
from io import BytesIO
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from m12_1b_transport import DepthRows
from nx_metric_shadow import DEPTH_BYTES, DEPTH_STAMP, NativeMetricShadow
import test_live_planning as base

PlannerReplyTest = base.PlannerReplyTest


class HorizonInputs(base.WallPlanInputs):
    def test_shared_depth_publishes_one_complete_stamped_image_per_verdict(self):
        """Adapt the standard copy-in test to verified in-place row decompression."""
        library = Path(os.environ["STRATADRIVE_M14_DEPTH_CODEC"])
        with patch("nx_metric_shadow.subprocess.Popen") as process, ExitStack() as stack:
            metric = NativeMetricShadow("test", shared_depth=True)
            stack.callback(metric.close)
            proc = process.return_value
            proc.stdin = BytesIO()
            proc.wait.return_value = 0
            meta = self.pose_meta()
            result = dict(seq=1, frame=13, source_ns=210, detections=[], model_sha256="x")
            slot = stack.enter_context(metric.depth_output())
            encoder = DepthRows(stack, library)
            decoder = DepthRows(stack, library, output=slot)
            observed = []

            def reply():
                observed.append((DEPTH_STAMP.unpack_from(metric._depth), bytes(slot)))
                return b'{"accepted":true,"scene":null}\n'

            proc.stdout.readline.side_effect = reply
            with self.assertRaisesRegex(ValueError, "unverified"):
                metric.ingest(meta, result, b"x", overlapping=True)
            for seq, n in enumerate((13, 14), start=1):
                result["seq"] = seq
                meta["frame"] = result["frame"] = n
                stamp = meta["source_ns"] = result["source_ns"] = 80 + 10*n
                pixels = bytes([n]) * DEPTH_BYTES
                packed = encoder.compress(1, pixels)
                digest = hashlib.sha256(pixels).digest()

                def restore(key, sha):
                    metric.restore_depth(key, decoder, 1, BytesIO(packed), len(packed), sha)

                key = (seq, n, stamp)
                with self.assertRaisesRegex(ValueError, "digest"):
                    restore(key, bytes(32))
                self.assertIsNone(metric._restored)
                self.assertEqual(DEPTH_STAMP.unpack_from(metric._depth), (0, 0, 0, 0))
                for other in ((seq+1, n, stamp), (seq, n+1, stamp), (seq, n, stamp+1)):
                    restore(other, digest)
                    with self.assertRaisesRegex(ValueError, "unverified"):
                        metric.ingest(meta, result, None, overlapping=True)
                    self.assertIsNone(metric._restored)
                self.assertFalse(observed)
                restore(key, digest)
                metric.ingest(meta, result, None, overlapping=True)
                self.assertEqual(observed, [((int(meta["session"]), meta["clock"], n, stamp), pixels)])
                observed.clear()
                with self.assertRaisesRegex(ValueError, "unverified"):
                    metric.ingest(meta, result, None, overlapping=True)
            self.assertEqual(proc.stdin.getvalue().count(b"PAIR "), 2)
            self.assertLess(len(proc.stdin.getvalue()), 1024)
        self.assertTrue(metric._depth.closed)


if __name__ == "__main__":
    unittest.main()
