"""Check bounded evidence capture after applying the horizon evidence profile."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from m12_wall_shadow import DetectionEvidence


def feed(evidence, frame, status=None, detection=False, lost=None):
    payload = str(frame).encode()
    record = (payload, hashlib.sha256(payload).digest())
    message = dict(frame=frame, detections=[1] if detection else [])
    if status is not None:
        tracks = [dict(status=2, frame=lost, reason=4)] if lost is not None else []
        message["nx_metric"] = dict(corridor=dict(status=status), tracks=tracks)
    evidence.observe(message, (record, record))


class InvalidCorridorEvidence(unittest.TestCase):
    def check_files(self, evidence, expected):
        with TemporaryDirectory() as tmp:
            evidence.save(Path(tmp))
            paths = list(Path(tmp).glob("*/*.bgra"))
            self.assertCountEqual([p.name for p in paths],
                                  [f"{n}-{c}.bgra" for n in expected for c in ("rgb", "depth")])
            for path in paths:
                self.assertEqual(path.read_bytes(), path.name.split("-")[0].encode())

    def test_first_transition_only_without_rgb_detections(self):
        e = DetectionEvidence(1)
        for i, status in enumerate((4, 4, 0, 4, 0, 4, 4, 4)):
            feed(e, 100 + i * 3, status)
        self.check_files(e, [106, 109, 112])

    def test_partial_recording_does_not_invent_a_successor(self):
        e = DetectionEvidence(16)
        feed(e, 10, 2)
        feed(e, 17, 4)
        self.check_files(e, [10, 17])

    def test_no_transition_across_missing_or_insufficient_observation(self):
        e = DetectionEvidence(16)
        for i, status in enumerate((0, None, 4, 1, 3, 4)):
            feed(e, i, status)
        self.check_files(e, [])

    def test_overlap_with_lost_track_and_first_gap_is_written_once(self):
        for limit in (0, 1, 16):
            e = DetectionEvidence(limit)
            feed(e, 8, 1, detection=True)
            feed(e, 11, 4, lost=8)
            feed(e, 14, 0)
            feed(e, 17, 0)
            self.check_files(e, [8, 11, 14] if limit else [])

    def test_bad_digest_is_still_rejected(self):
        e = DetectionEvidence(1)
        feed(e, 100, 0)
        bad = (b"changed", hashlib.sha256(b"original").digest())
        e.observe(dict(frame=101, detections=[], nx_metric=dict(corridor=dict(status=4))),
                  (bad, bad))
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "pair changed"):
            e.save(Path(tmp))


if __name__ == "__main__":
    unittest.main()
