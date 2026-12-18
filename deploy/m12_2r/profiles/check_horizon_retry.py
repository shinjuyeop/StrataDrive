"""Repeated lateral depth evidence cannot extend authority past an old track."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from live_planning import expiring_side_retry
from m12_wall_shadow import DetectionEvidence


class SideRetry(unittest.TestCase):
    def setUp(self):
        self.source = 1_000_000_000
        self.slot = self.source + 190_000_000
        self.end = self.slot + 20_000_000
        self.track = {"identity": [9, 31, self.source, self.source + 200_000_000],
                      "status": 2, "reason": 10, "class": 2}
        self.scene = {"stamp": [1, 7, 38, self.source + 70_000_000], "status": 0, "reason": 0,
                      "tracks": [self.track], "times": [self.source + 90_000_000, self.source + 270_000_000],
                      "corridor": [0, 5, 83, 83, 1.65, 702, 702, None]}

    def test_decision_boundary_and_existing_offer(self):
        self.assertFalse(expiring_side_retry(self.scene, self.slot - 1, self.end))
        self.assertTrue(expiring_side_retry(self.scene, self.slot, self.end))
        self.assertFalse(expiring_side_retry(self.scene, self.slot, self.end - 1))
        self.assertTrue(expiring_side_retry(self.scene, self.slot + 11_000_000, self.end + 11_000_000))

    def test_other_losses_and_uncertain_geometry_still_go_to_supervisor(self):
        for extra in (dict(status=1), dict(status=2), dict(reason=11), dict(tracks=[]),
                      dict(tracks=[self.track, self.track]), dict(times=[self.source, self.end])):
            self.assertFalse(expiring_side_retry(dict(self.scene, **extra), self.slot, self.end))
        for k, v in ((0, 1), (5, 701), (7, 31.0)):
            corridor = self.scene["corridor"].copy()
            corridor[k] = v
            self.assertFalse(expiring_side_retry(dict(self.scene, corridor=corridor), self.slot, self.end))
        for k, v in (("reason", 4), ("status", 1), ("class", 0), ("identity", [0, 31, self.source, self.end]),
                     ("identity", [9, 38, self.source, self.source + 200_000_000])):
            track = {**self.track, k: v}
            self.assertFalse(expiring_side_retry(dict(self.scene, tracks=[track]), self.slot, self.end))

    def test_separate_loss_and_outside_exactly_once(self):
        for limit in (0, 1, 16):
            evidence = DetectionEvidence(limit)
            for n in range(40):
                b = bytes([n])
                raw = b, hashlib.sha256(b).digest()
                tracks = [dict(reason=reason, status=2, frame=n - (2 if n == 2 else 1))
                          for reason in {2: [10], 5: [10], 6: [4], 8: [10]}.get(n, ())]
                evidence.observe(dict(frame=n, detections=[1] if n not in (5, 6, 8) else [],
                                      nx_metric=dict(tracks=tracks)), (raw, raw))
            with tempfile.TemporaryDirectory() as tmp:
                evidence.save(Path(tmp))
                paths = list(Path(tmp).glob("*/*.bgra"))
                self.assertEqual(len(paths), len({p.name for p in paths}))
                if not limit:
                    self.assertFalse(paths)
                    continue
                for frame in (4, 5, 6):
                    for channel in ("rgb", "depth"):
                        p, = Path(tmp).glob(f"*/{frame}-{channel}.bgra")
                        self.assertEqual(p.read_bytes(), bytes([frame]))
                self.assertEqual([p[0] for p in evidence.outside], [4, 5])
                self.assertEqual([p[0] for p in evidence.lost], [5, 6])


if __name__ == "__main__":
    unittest.main()
