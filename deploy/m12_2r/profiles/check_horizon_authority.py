"""Run only against an isolated --authority tree, with its modules on PYTHONPATH."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_active_plan import person_expiry
from live_planning import dispatch_expiry, validate_dispatch

MS = 1_000_000
SOURCE = 1000 * MS
CAPTURE = SOURCE + 70 * MS
END = SOURCE + 200 * MS
SLOT = END - 35 * MS


class AuthorityTest(unittest.TestCase):
    def setUp(self):
        track = dict(identity=[1, 7, SOURCE, END], status=2, reason=4,
                     geometry=[0]*10 + [3], counts=0, **{"class": 0})
        self.scene = dict(stamp=[1, 11, 14, CAPTURE], times=[CAPTURE, CAPTURE+200*MS],
                          status=1, reason=11, tracks=[track],
                          corridor=[2, 4, 82, 83, 1.65, 702, 702, 82])
        self.prior = dict(id=1, frame=7, status=2, reason=3, source_ns=SOURCE,
                          expires_ns=END, observations=0, class_id=0)
        self.transport = {7: dict(nx_metric=dict(frame=7, source_ns=SOURCE, accepted=True,
                                                tracks=[self.prior]))}
        self.verdict = dict(frame=14, source_ns=CAPTURE, status=1, reason=11,
                            tracks=[dict(self.prior, reason=4)])
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        (self.run_dir/'nx').mkdir()
        self.csv = self.run_dir/'nx/pose-pipeline.csv'
        self.csv.write_text('event,frame,source_ns,end_ns\n'
                            f'receipt,7,{SOURCE},{SOURCE+MS}\n'
                            f'receipt,14,{CAPTURE},{CAPTURE+MS}\n')

    def audit(self, slot=SLOT):
        return person_expiry(self.run_dir, self.transport, self.verdict, CAPTURE, slot)

    def test_native_reference_cannot_take_newer_scene_lifetime(self):
        pose = dict(stamp=[1, 11, 29, SLOT-MS])
        data = dict(pose=pose, scene=self.scene, force=[1, 11, SLOT-MS])
        ref = [1, 29, SLOT-MS, SLOT, END, SLOT+MS, 0, 0, CAPTURE, CAPTURE+200*MS, SLOT-MS] + [0]*7
        message = dict(active_reference=ref, release_ns=SLOT, scheduled_ns=SLOT+10*MS,
                       prepared_ns=SLOT, decision_ns=SLOT+MS)
        validate_dispatch(message, SLOT, data)
        for expiry in (END-1, END+1, SLOT+80*MS, CAPTURE+200*MS):
            ref[4] = expiry
            with self.assertRaises(ValueError):
                validate_dispatch(message, SLOT, data)

    def test_strict_slot_boundary_and_unchanged_nonmargin(self):
        for slot in (CAPTURE+2*MS, SLOT, END-10*MS-1):
            expected = min(END, slot+80*MS)
            self.assertEqual(dispatch_expiry(self.scene, slot), expected)
            self.assertEqual(self.audit(slot), expected)
        with self.assertRaises(ValueError):
            dispatch_expiry(self.scene, END-10*MS)
        with self.assertRaises(ValueError):
            self.audit(END-10*MS)
        self.assertEqual(dispatch_expiry(dict(self.scene, reason=0), SLOT), SLOT+80*MS)

    def test_invalid_lost_track(self):
        with self.assertRaises(ValueError):
            dispatch_expiry(self.scene, SLOT, learned=True)
        for field, value in (('reason', 3), ('status', 1), ('counts', 1), ('class', 2),
                             ('geometry', [0]*11), ('identity', [1, 7, SOURCE, END+1])):
            scene = copy.deepcopy(self.scene)
            scene['tracks'][0][field] = value
            with self.assertRaises(ValueError):
                dispatch_expiry(scene, SLOT)
        with self.assertRaises(ValueError):
            dispatch_expiry(dict(self.scene, tracks=self.scene['tracks']*2), SLOT)

    def test_requires_original_matching_identity_and_receipts(self):
        self.prior['id'] += 1
        with self.assertRaises(ValueError):
            self.audit()
        self.prior['id'] -= 1
        original = self.csv.read_text()
        for data in (original.split('receipt,14')[0],
                     original + f'receipt,7,{SOURCE+1},{SOURCE+MS}\n',
                     original.replace(str(CAPTURE+MS), str(SLOT+1))):
            self.csv.write_text(data)
            with self.assertRaises(ValueError):
                self.audit()


if __name__ == '__main__':
    unittest.main()
