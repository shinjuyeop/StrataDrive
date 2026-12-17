import unittest
from audit_horizon_preparation import analyze


def record(joint, *, slot=100, cached=False):
    stages = ["begin", "sampled", "joined", "lookup", "lock", "locked"]
    stages += ["reused"] if cached else ["plan_sent", "plan_read"]
    stages += ["snapshot", "fixed", "projected", "serialized", "end"]
    samples = {key: [slot+i*10, i*6] for i, key in enumerate(stages)}
    return dict(slot=slot, received=slot+85 if joint else slot, native_submit_ns=slot+130,
                joint_snapshot=joint, latest_loc_frame=7, classical_preparation=dict(samples=samples))


class ClassicalPreparation(unittest.TestCase):
    def test_joint_lookup_counts_from_release_and_missing_runqueue_is_unknown(self):
        first = record(True)
        second = record(False, slot=500, cached=True)
        first["classical_preparation"]["runqueue_ns"] = 15
        report = analyze([first, second])
        self.assertEqual(report["sources"], {"native": 1, "reused": 1})
        self.assertEqual(report["joint"], 1)
        self.assertEqual(report["runqueue_ms"]["samples"], 1)
        self.assertEqual(report["stages_ms"]["locked"]["samples"], 2)
        self.assertEqual(report["slot_to_submit_ms"]["max"], .000130)
        self.assertEqual(report["slowest"]["reader"]["outside_samples_ns"], 10)

    def test_reject_wrong_origin_and_lost_first_lookup(self):
        for bad in (dict(record(False, cached=True), latest_loc_frame=0),
                    record(True, cached=True), dict(record(True), received=115),
                    dict(record(False), received=115), dict(record(False), native_submit_ns=200)):
            with self.assertRaises(ValueError):
                analyze([bad])
        row = record(True)
        del row["classical_preparation"]["samples"]["locked"]
        with self.assertRaises(ValueError):
            analyze([row])

    def test_reject_duplicate_or_empty(self):
        row = record(False)
        for data in ([], [row, row]):
            with self.assertRaises(ValueError):
                analyze(data)


if __name__ == "__main__":
    unittest.main()
