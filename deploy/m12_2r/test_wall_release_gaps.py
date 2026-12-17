import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from wall_release_gaps import audit, compare_expiry, gaps

STEP = 10_000_000


class ReleaseGapsTest(unittest.TestCase):
    def setUp(self):
        self.before = dict(frame=7, wall_release_ns=STEP, wall_applied_ns=18_483_800,
                           physics_acquisition_end_ns=19_640_846,
                           wall_authority_expired_during_physics=False)
        self.after = dict(frame=8, wall_release_ns=3*STEP,
                          previous_receipt_encode_begin_ns=19_754_001,
                          previous_receipt_encode_end_ns=20_159_684)

    def test_crossed_in_following_receipt(self):
        gap, = gaps([self.before, self.after], STEP, 2, 1)
        self.assertEqual(gap["first_at_or_after_period"], "previous_receipt_encode_end_ns")
        self.assertFalse(gap["expired_during_physics"])

    def test_extra_precharge_time_does_not_imply_miss(self):
        self.after["wall_release_ns"] -= 1
        self.assertEqual(gaps([self.before, self.after], STEP, 2, 0), [])

    def test_missing_or_misordered_evidence(self):
        for change in (dict(frame=9), dict(previous_receipt_encode_end_ns=19_000_000),
                       dict(wall_release_ns=4*STEP)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                gaps([self.before, dict(self.after, **change)], STEP, 2, 1)


class JournalTimingTest(unittest.TestCase):
    @staticmethod
    def row(frame, remaining):
        applied = STEP * frame
        end = applied + 1_000_000
        r = dict(frame=frame, ticket=str(frame-1), application="1", wall_applied_ns=str(applied),
                 physics_acquisition_end_ns=str(end), wall_authority_expired_during_physics=remaining <= 1_000_000)
        return r, (frame, frame-1, 1, applied, end, applied + remaining)

    def test_expiry_is_exclusive_and_the_final_receipt_is_checked(self):
        receipts, rows = zip(self.row(7, 1_000_001), self.row(8, 0), self.row(9, 1_000_000))
        summary = {}
        self.assertEqual(tuple(compare_expiry(receipts, rows, summary)), receipts)
        self.assertEqual((summary["frames"], summary["expired_at_apply"], summary["expired_after_apply"]),
                         (3, 1, 1))
        early, late = summary["violations"]
        self.assertEqual(early["remaining_at_apply_ns"], 0)
        self.assertEqual(late["remaining_at_acquisition_end_ns"], 0)
        self.assertEqual(late["frame"], 9)

    def test_rejects_missing_extra_mixed_or_restamped_rows(self):
        r, row = self.row(7, 500_000)
        for receipts, rows in (([r], []), ([], [row]), ([r], [self.row(8, 500_000)[1]]),
                               ([dict(r, application=2)], [row]), ([dict(r, ticket=0)], [row]),
                               ([r], [row[:-1]+(row[-1]+STEP,)])):
            with self.subTest(receipts=receipts, rows=rows), self.assertRaises(ValueError):
                list(compare_expiry(receipts, rows, {}))

    def test_only_join_a_sealed_journal_from_the_same_capture(self):
        with tempfile.TemporaryDirectory() as root:
            trial = Path(root) / "trial"
            trial.mkdir()
            identity = dict(run="test", actor=11, session="1")
            binding = dict(identity, physics=dict(generation="2"), model_step_ns=STEP)
            report = dict(binding=binding, completed_physics=2, skipped_wall_releases=0)
            (trial/"result.json").write_text(json.dumps(report))
            db = trial/"native-ev.sqlite"
            connection = sqlite3.connect(db)
            try:
                connection.execute("CREATE TABLE session(run, session, actor, generation, drained)")
                connection.execute("INSERT INTO session VALUES ('test',1,11,2,1)")
                connection.execute("CREATE TABLE receipt(frame, ticket, application, applied, acquired_end, expiry)")
                with (trial/"trace.jsonl").open("w") as stream:
                    for index in (7, 8):
                        r, row = self.row(index, 2_000_000)
                        r.update(identity, wall_release_ns=STEP * index)
                        print(json.dumps(dict(receipt=r)), file=stream)
                        connection.execute("INSERT INTO receipt VALUES (?,?,?,?,?,?)", row)
                connection.commit()
            finally:
                connection.close()
            self.assertNotIn("authority", audit(Path(root)))
            self.assertEqual(audit(Path(root), journal=True)["authority"]["frames"], 2)
            binding["physics"]["generation"] = "3"
            (trial/"result.json").write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "wrong or undrained"):
                audit(Path(root), journal=True)
            (trial/"native-ev.sqlite-wal").write_bytes(b"pending")
            with self.assertRaisesRegex(ValueError, "not checkpointed"):
                audit(Path(root), journal=True)
