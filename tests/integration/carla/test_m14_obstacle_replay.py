from copy import deepcopy
from unittest import TestCase

from deploy.m14_obstacle_replay import releases, translate


class ObstacleReplay(TestCase):
    def line(self, ns, frame):
        return ' '.join([str(ns), '15', '42', '1', str(frame)] + ['0']*110)

    def test_includes_decision_at_trigger_and_excludes_later_input(self):
        lines = [self.line(ns, frame) for frame, ns in enumerate([0, 50_000_000, 100_000_000, 150_000_000])]
        self.assertEqual(list(releases(lines, 10_000_000, 100_000_000)), [1, 2])

    def test_missing_slot_or_unreported_track_fails(self):
        first = self.line(0, 0)
        final = self.line(100_000_000, 10)
        for lines in ([first], [first, final], [first, self.line(50_000_000, 0), final],
                      [first, self.line(50_000_000, 5)[:-1]+'1', final]):
            with self.assertRaises(ValueError):
                releases(lines, 0, 100_000_000)

    def test_single_translation_preserves_age_identity_and_wall_receipts(self):
        pose = dict(stamp=[42, 1, 13, 190], sources=[190, 140, 190])
        row = dict(release_ns=200, pose=pose, capture_pose=deepcopy(pose),
                   force=[42, 170, 170, 240, 500, 600, 0, 200, 1],
                   scene=dict(stamp=[42, 1, 12, 100], times=[140, 300, 5000, 5100],
                              tracks=[dict(identity=[71, 12, 100, 300])]))
        original = deepcopy(row)
        translate(row, 500)
        self.assertEqual(row['pose']['sources'], [690, 640, 690])
        self.assertEqual(row['force'][1:4], [670, 670, 740])
        self.assertEqual(row['scene']['times'], [640, 800, 5000, 5100])
        self.assertEqual(row['scene']['tracks'][0]['identity'], [71, 12, 600, 800])
        translate(row, -500)
        self.assertEqual(row, original)
