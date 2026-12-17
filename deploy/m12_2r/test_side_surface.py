import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from audit_side_surface import audit, check_prefetched_plan, check_strip


class SideSurfaceAudit(unittest.TestCase):
    def setUp(self):
        self.first = dict(id=4, frame=21, source_ns=100, expires_ns=200000100, status=0, reason=1,
                          class_id=2, observations=1, latest=None, confidence=.61, box=[1, 2, 3, 4],
                          range_m=11., world_m=[13., 4.7], sigma_position_m=[.4, .6], extent=[2.7, 1.2, 8])
        self.prior = dict(frame=21, source_ns=100, tracks=[self.first])
        self.track = dict(self.first, status=2, reason=6)
        self.scene = dict(frame=28, source_ns=70000100, accepted=True, detector_empty=True, status=0,
                          corridor=dict(status=0, first_obstacle_m=None), tracks=[self.track])

    def test_no_changed_authority_or_stale_evidence(self):
        check_strip(self.scene, self.track, self.prior)
        for bad in (dict(expires_ns=270000100), dict(id=5), dict(class_id=0),
                    dict(observations=2), dict(status=0), dict(source_ns=70000100)):
            changed = dict(self.track, **bad)
            with self.assertRaises(ValueError):
                check_strip(dict(self.scene, tracks=[changed]), changed, self.prior)
        for bad in (dict(detector_empty=False), dict(corridor=dict(status=1, first_obstacle_m=8.)),
                    dict(source_ns=150000101), dict(tracks=[self.track, self.track])):
            with self.assertRaises(ValueError):
                check_strip(dict(self.scene, **bad), self.track, self.prior)

    def test_overlap_requires_previous_proof_and_natural_expiry(self):
        fresh = dict(self.first, id=5, frame=35, source_ns=140000100, expires_ns=340000100)
        tail = dict(self.track, reason=4)
        both = dict(self.scene, frame=35, source_ns=fresh["source_ns"], detector_empty=False,
                    tracks=[fresh, tail])
        current = dict(fresh, status=2, reason=6)
        next_scene = dict(self.scene, frame=42, source_ns=210000100, tracks=[current])
        check_strip(next_scene, current, both, self.scene)
        for earlier in (None, dict(self.scene, tracks=[tail])):
            with self.assertRaises(ValueError):
                check_strip(next_scene, current, both, earlier)
        for change in (dict(id=5), dict(expires_ns=235000100), dict(world_m=[14., 4.7]),
                       dict(box=[4, 2, 5, 4])):
            earlier = dict(self.scene, tracks=[dict(self.track, **change)])
            prior = dict(both, tracks=[fresh, dict(tail, **change)])
            with self.assertRaises(ValueError):
                check_strip(next_scene, current, prior, earlier)

    def test_prefetch_comparison_cannot_fall_back_to_two_direct_queries(self):
        def snapshot(*, reuse=False, trace=None):
            if trace:
                trace.mark(source)
            return self.scene, {28: (70000100, None)}, "original" if reuse else owner

        native = SimpleNamespace(snapshot=snapshot)
        source, owner = "prefetched", "original"
        check_prefetched_plan(native)
        for source, owner in (("plan_sent", "original"), ("cached", "original"), ("prefetched", "other")):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "PLAN"):
                check_prefetched_plan(native)

    def test_enclosed_divider_requires_full_history_and_strict_enclosure(self):
        def detection(n, box):
            stamp = 100 + (n - 1) * 70_000_000
            track = dict(self.first, frame=14 + 7*n, source_ns=stamp, expires_ns=stamp+200_000_000,
                         observations=n, box=box)
            return dict(self.scene, frame=track["frame"], source_ns=stamp, detector_empty=False, tracks=[track])

        a = detection(1, [20, 22, 60, 34])
        b = detection(2, [21, 22, 61, 34])
        c = detection(3, [15, 20, 62, 36])
        lost = dict(c["tracks"][0], reason=12, status=2)
        result = dict(self.scene, frame=42, source_ns=210000100, tracks=[lost])
        check_strip(result, lost, c, b, a)
        check_strip(dict(result, frame=49, source_ns=280000100), lost, result, c, b)
        for bad in (None, dict(a, detector_empty=True), dict(a, tracks=[])):
            with self.assertRaises(ValueError):
                check_strip(result, lost, c, b, bad)
        for box in ([15, 22, 62, 36], [17, 20, 60, 36], [21, 22, 61, 34]):
            wrong = detection(3, box)
            track = dict(lost, box=box)
            with self.assertRaises(ValueError):
                check_strip(dict(result, tracks=[track]), track, wrong, b, a)
        with self.assertRaises(ValueError):
            check_strip(result, dict(lost, reason=7), c, b, a)

    def test_two_detection_divider_needs_both_boxes_and_preserves_second(self):
        first = dict(self.scene, frame=21, source_ns=100, detector_empty=False, tracks=[self.first])
        second = dict(self.first, frame=28, source_ns=70000100, expires_ns=270000100, observations=2)
        prior = dict(self.scene, detector_empty=False, tracks=[second])
        lost = dict(second, status=2, reason=7)
        current = dict(self.scene, frame=35, source_ns=140000100, tracks=[lost])
        check_strip(current, lost, prior, first)
        later = dict(current, frame=42, source_ns=210000100)
        check_strip(later, lost, current, prior)
        for change in (dict(id=7), dict(class_id=0), dict(observations=2),
                       dict(world_m=[13.3, 4.7]), dict(box=[4, 5, 6, 7])):
            with self.assertRaises(ValueError):
                check_strip(current, lost, prior, dict(first, tracks=[dict(self.first, **change)]))
        for earlier in (None, dict(first, tracks=[]), dict(first, detector_empty=True)):
            with self.assertRaises(ValueError):
                check_strip(current, lost, prior, earlier)
        for change in (dict(reason=6), dict(expires_ns=340000100), dict(observations=1)):
            changed = dict(lost, **change)
            with self.assertRaises(ValueError):
                check_strip(dict(later, tracks=[changed]), changed, current, prior)

    def test_raw_files_must_match_the_original_exposure_and_reply(self):
        with TemporaryDirectory() as name:
            trial = Path(name)
            folder = trial / "detection-pairs"
            folder.mkdir()
            original = bytes(960*576*4)
            digest = hashlib.sha256(original).hexdigest()
            row = dict(run="r", frame=21, source_ns=100, width=960, height=576,
                       depth_sha256=digest, rgb_sha256=digest)
            (trial / "shadow-pairs.jsonl").write_text(json.dumps(row))
            (trial / "shadow-transport.json").write_text(json.dumps([
                dict(row, nx_metric=dict(self.prior, accepted=True), detections=[[2, .61, [1, 2, 3, 4]]])]))
            (folder / "21-depth.bgra").write_bytes(original)
            with self.assertRaises(ValueError):
                audit(trial)
            rgb = folder / "21-rgb.bgra"
            rgb.write_bytes(original)
            self.assertEqual(audit(trial)["pairs"][21]["depth"], digest)
            with self.assertRaisesRegex(ValueError, "native replay"):
                audit(trial, check_prefetch=True)
            rgb.write_bytes(b"x" + original[1:])
            with self.assertRaises(ValueError):
                audit(trial)

    def test_missing_whole_pair_and_overlapping_windows_at_capacity(self):
        with TemporaryDirectory() as name:
            trial = Path(name)
            folder = trial / "detection-pairs"
            folder.mkdir()
            raw = bytes(960 * 576 * 4)
            digest = hashlib.sha256(raw).hexdigest()
            rows = [dict(run="r", frame=n, source_ns=n * 10_000_000, width=960, height=576,
                         depth_sha256=digest, rgb_sha256=digest) for n in range(7, 57, 7)]
            (trial / "shadow-pairs.jsonl").write_text("\n".join(map(json.dumps, rows)))
            replies = [dict(row, nx_metric=dict(accepted=False),
                            detections=[2] if row["frame"] in (21, 28) else []) for row in rows]
            (trial / "shadow-transport.json").write_text(json.dumps(replies))
            self.assertFalse(audit(trial, retain_limit=0)["pairs"])
            for n in (21, 28, 35, 42):
                for kind in ("rgb", "depth"):
                    (folder / f"{n}-{kind}.bgra").write_bytes(raw)
            self.assertEqual(list(audit(trial, retain_limit=4)["pairs"]), [21, 28, 35, 42])
            with self.assertRaisesRegex(ValueError, "detection window"):
                audit(trial, retain_limit=16)
