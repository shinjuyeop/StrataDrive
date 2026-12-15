import unittest

from audit_parent_handover import successor_timing


class SuccessorTimingTest(unittest.TestCase):
    receipt = dict(frame=17, wall_release_ns=100, wall_selected_pump_ns=120,
                   wall_stage_admission_ns=130, wall_staged_ns=140, wall_applied_ns=150)
    packets = ["steer", "brake", "drive", "command", "permission"]
    actuals = ["steer", "brake", "drive", "permission"]

    def test_on_time_wire_read_after_staging(self):
        timing = successor_timing(self.receipt, 115, 900, self.packets, (145, self.actuals, 1))
        self.assertEqual(timing["ingress_status"], "accepted")
        self.assertEqual(timing["wire_to_ingress_ns"], 30)
        self.assertGreater(timing["ingress_after_due_ns"], timing["staged_after_due_ns"])
        self.assertFalse(timing["ingress_before_selected_pump"])
        self.assertFalse(timing["ingress_before_stage_admission"])

    def test_unrecorded_and_early_rejection_are_distinct(self):
        missing = successor_timing(self.receipt, 95, 900, self.packets, None)
        self.assertEqual(missing["ingress_status"], "unrecorded")
        self.assertNotIn("ingress_after_due_ns", missing)
        rejected = successor_timing(self.receipt, 95, 900, self.packets, (99, self.actuals, 0))
        self.assertEqual(rejected["ingress_status"], "rejected")
        self.assertEqual(rejected["ingress_after_due_ns"], -1)
        self.assertTrue(rejected["ingress_before_selected_pump"])

    def test_unmatched_or_noncausal_ingress_is_invalid(self):
        for entry in ((114, self.actuals, 1), (116, self.actuals[:3] + ["other"], 1),
                      (116, ["other"] + self.actuals[1:], 1)):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                successor_timing(self.receipt, 115, 900, self.packets, entry)
