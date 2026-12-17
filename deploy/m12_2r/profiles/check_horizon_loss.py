"""Keep one bounded pair around actual track loss, separate from an RGB gap."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from m12_wall_shadow import DetectionEvidence


class TrackLoss(unittest.TestCase):
    def test_first_confirmed_gap_does_not_mask_later_lost_track(self):
        for limit in (0, 1, 16):
            evidence = DetectionEvidence(limit)
            for i in range(28):
                value = bytes([i])
                record = (value, hashlib.sha256(value).digest())
                tracks = [dict(reason=4, status=2, frame=i-1)] if i in (5, 9) else []
                evidence.observe(dict(frame=i, detections=[] if i in (2, 5, 9) else [0],
                                      nx_metric=dict(tracks=tracks)), (record, record))
            with TemporaryDirectory() as tmp:
                evidence.save(Path(tmp))
                if not limit:
                    self.assertFalse(list(Path(tmp).glob("*/*.bgra")))
                    continue
                for frame in (1, 2, 4, 5):
                    for channel in ("rgb", "depth"):
                        path, = Path(tmp).glob(f"*/{frame}-{channel}.bgra")
                        self.assertEqual(path.read_bytes(), bytes([frame]))
                self.assertEqual([p[0] for p in evidence.lost], [4, 5])


if __name__ == "__main__":
    unittest.main()
