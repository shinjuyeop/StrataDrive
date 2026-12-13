import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_active_boundary import receipts, record_proof


class ActiveBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.result = dict(prior_host_cap_ns=100, prior_nx_expiry_ns=900, host_protection_ns=105,
                           max_roles_before_protection=0, first_partial=None, first_complete=None)

    def record(self, plans, arrival=101, matched=(True, True, True)):
        parents = [dict(plan=p, actual_matched=m) for p, m in zip(plans, matched)]
        record_proof(self.result, {(7, 0)}, 12, arrival, 894, parents)

    def test_mixed_after_protection_is_diagnostic_only(self):
        self.record([(8, 0), (8, 0), (7, 0)], arrival=106)
        self.assertEqual(self.result["first_partial"]["arrival_minus_cap_ns"], 6)
        self.assertEqual(self.result["max_roles_before_protection"], 0)
        self.assertIsNone(self.result["first_complete"])

    def test_different_models_or_missing_actual_cannot_complete_handoff(self):
        self.record([(8, 0), (8, 0), (8, 4302)])
        self.assertEqual(self.result["max_roles_before_protection"], 2)
        self.record([(8, 0)] * 3, matched=(True, True, False))
        self.assertIsNone(self.result["first_complete"])
        with self.assertRaises(ValueError):
            self.record([(8, 0)] * 2)

    def test_old_roots_and_separate_clock_domains(self):
        self.record([(7, 0)] * 3, arrival=99)
        self.assertIsNone(self.result["first_complete"])
        self.record([(8, 0)] * 3)
        complete = self.result["first_complete"]
        self.assertEqual(complete["nx_remaining_ns"], 6)
        self.assertEqual(complete["arrival_minus_cap_ns"], 1)
        self.assertEqual(self.result["max_roles_before_protection"], 3)

    def test_boundary_requires_adjacent_physical_receipts_at_reported_trip(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            rows = [dict(run="r", frame="11", original_actual=dict(admitted_actual=dict(normal=True))),
                    dict(run="r", frame="12", original_actual=dict(admitted_actual=dict(protection=True),
                                                         host_protection_selected_ns="105"))]
            (path / "trace.jsonl").write_text("".join(
                json.dumps(dict(frame=i, receipt=row)) + "\n" for i, row in enumerate(rows)))
            self.assertEqual(receipts(path, dict(last_frame=11, at_ns=105)), rows[0])
            with self.assertRaises(ValueError):
                receipts(path, dict(last_frame=11, at_ns=106))
