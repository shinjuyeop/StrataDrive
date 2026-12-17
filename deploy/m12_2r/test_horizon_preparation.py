import unittest
from audit_horizon_preparation import analyze, final_join


def record(joint, *, slot=100, cached=False):
    stages = ["begin", "sampled", "joined", "lookup", "lock", "locked"]
    stages += ["reused"] if cached else ["plan_sent", "plan_read"]
    stages += ["snapshot", "fixed", "projected", "serialized", "end"]
    samples = {key: [slot+i*10, i*6] for i, key in enumerate(stages)}
    return dict(slot=slot, received=slot+85 if joint else slot, native_submit_ns=slot+130,
                joint_snapshot=joint, latest_loc_frame=7, classical_preparation=dict(samples=samples))


class ClassicalPreparation(unittest.TestCase):
    def test_history_isolates_decode_and_clips_process_collections(self):
        row = record(True)
        row["classical_preparation"].update(decoded=[176, 43], collections=[[80, 105, 1], [200, 228, 0]])
        cached = record(False, slot=500, cached=True)
        cached["classical_preparation"]["collections"] = []
        result = analyze([row, cached])
        stats = result["history_ms"]
        self.assertEqual(result["during_gc"], 1)
        self.assertEqual(stats["gc_overlap"]["max"], .000025)
        self.assertEqual(stats["decode_elapsed"]["samples"], 1)
        self.assertEqual(stats["decode_elapsed"]["max"], .000006)
        self.assertEqual(stats["after_decode_cpu"]["max"], .000005)

    def test_history_rejects_wrong_clock_and_unrelated_collections(self):
        for decoded, events in [([181, 44], []), ([176, 49], []), ([176, 44], [[0, 30, 1]]),
                                ([176, 44], [[115, 120, 1], [116, 125, 0]])]:
            row = record(True)
            row["classical_preparation"].update(decoded=decoded, collections=events)
            with self.assertRaises(ValueError):
                analyze([row])
        row = record(False, cached=True)
        row["classical_preparation"]["collections"] = []
        with self.assertRaises(ValueError):
            analyze([row, record(False, slot=500)])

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


class FinalJoin(unittest.TestCase):
    def setUp(self):
        self.plans = [
            dict(active_offered=True, active_reference=[1, 7, 10, 20, 30_000_000],
                 scene=[1, 2, 5, 4], scene_expiry=30_000_000, slot=10),
            dict(prior_offer_expiry_ns=30_000_000, scene=[1, 2, 8, 5], raw_scene=[1, 3, 8, 6],
                 pose=[1, 2, 10, 31_000_000], pose_sources_ns=[31_000_000, 7, 31_000_000],
                 native_metric_ack=[8, 6, True, 20_000_001], slot=32_000_000, native_decision=33_000_000)]
        self.sent = [dict(event="sent", frame=i, source_ns=t, imu_ns=t, end_ns=t+100)
                     for i, t in [(9, 10_000_000), (10, 31_000_000)]]

    def test_exact_limit_is_not_a_proven_gap(self):
        result = final_join(self.plans, self.sent)
        self.assertTrue(result["no_overlap"])
        self.assertEqual(result["ready_after_imu_window_ns"], 1)
        self.plans[-1]["native_metric_ack"][3] -= 1
        self.assertFalse(final_join(self.plans, self.sent)["no_overlap"])

    def test_reject_missing_duplicate_or_wrong_source(self):
        for invalid in (self.sent[:1], self.sent+self.sent, [self.sent[0], dict(self.sent[1], imu_ns=20)]):
            with self.assertRaises(ValueError):
                final_join(self.plans, invalid)

    def test_reject_unrelated_ack_or_expiry(self):
        for change in (dict(raw_scene=[1, 3, 8, 3]), dict(prior_offer_expiry_ns=30)):
            with self.assertRaises(ValueError):
                final_join([self.plans[0], dict(self.plans[1], **change)], self.sent)


if __name__ == "__main__":
    unittest.main()
