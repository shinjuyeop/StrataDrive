"""Run inside the generated --dense tree, with its own modules on PYTHONPATH."""
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import m12_1b_transport
from m12_wall_shadow import DetectionEvidence


class Receiver(unittest.TestCase):
    def test_codec_failure_restores_interpreter_interval(self):
        prior = sys.getswitchinterval()

        def fail(*_args):
            self.assertAlmostEqual(sys.getswitchinterval(), .001)
            raise OSError("codec unavailable")

        args = SimpleNamespace(candidate_size=None, shadow_zoom=False, model=None,
                               width=2560, height=1536, library=None)
        with patch.object(m12_1b_transport, "Codec", fail), self.assertRaisesRegex(OSError, "codec"):
            m12_1b_transport.receive(args)
        self.assertEqual(sys.getswitchinterval(), prior)


class FirstDetection(unittest.TestCase):
    def record(self, limit, frames):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        output = Path(tmp.name)
        evidence = DetectionEvidence(limit)
        for frame in range(frames):
            pair = [(v, sha256(v).digest()) for v in (bytes([frame]), bytes([frame+1]))]
            evidence.observe(dict(frame=frame, detections=[2] if frame else []), pair)
        evidence.save(output)
        return output

    def test_keep_first_pair_after_tail_rotation(self):
        output = self.record(2, 6)
        self.assertEqual((output / "first-detection/1-rgb.bgra").read_bytes(), bytes([1]))
        self.assertEqual((output / "first-detection/1-depth.bgra").read_bytes(), bytes([2]))
        self.assertEqual(len(list((output / "detection-pairs").iterdir())), 4)

    def test_no_duplicate_or_unrequested_capture(self):
        self.assertFalse((self.record(3, 2) / "first-detection").exists())
        self.assertFalse(any(self.record(0, 4).iterdir()))
        self.assertFalse(any(self.record(3, 1).iterdir()))


if __name__ == "__main__":
    unittest.main()
