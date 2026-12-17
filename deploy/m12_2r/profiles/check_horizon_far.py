"""Verify the --far recorder after the first label has left the rolling buffer."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from m12_wall_shadow import DetectionEvidence


class MissingLabel(unittest.TestCase):
    def test_retain_only_first_gap_without_duplicates(self):
        for limit in (1, 2, 16):
            evidence = DetectionEvidence(limit)
            for frame in range(10):
                raw = bytes([frame])
                record = (raw, hashlib.sha256(raw).digest())
                evidence.observe(dict(frame=frame, detections=[0] if frame in (1, 2, 5, 8) else []),
                                 (record, record))
            with TemporaryDirectory() as tmp:
                result = Path(tmp)
                evidence.save(result)
                for frame in (1, 2, 3):
                    for kind in ("rgb", "depth"):
                        path, = result.glob(f"*/{frame}-{kind}.bgra")
                        self.assertEqual(path.read_bytes(), bytes([frame]))
                self.assertFalse((result/"first-gap/6-depth.bgra").exists())


if __name__ == "__main__":
    unittest.main()
