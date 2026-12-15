import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from audit_active_boundary import controller_trace, learned_command, receipts, record_proof


class ActiveBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.result = dict(prior_host_cap_ns=100, prior_nx_expiry_ns=900, host_protection_ns=105,
                           max_roles_before_protection=0, first_partial=None, first_complete=None)

    def record(self, plans, arrival=101, matched=(True, True, True)):
        parents = [dict(plan=p, actual_matched=m) for p, m in zip(plans, matched)]
        record_proof(self.result, {(7, 0)}, 12, arrival, 894, parents)

    def test_fault_requires_one_applied_learned_request(self):
        binding = dict(run="test", session=1, actor=12, application=2)
        motion = dict(binding, original_actual=dict(native=dict(commands=["a", "b", "c"])))
        parent = dict(request_ns=10, plan=(5, 4302))
        with patch("audit_active_boundary.command_parent", return_value=parent):
            self.assertEqual(learned_command(motion, binding, {}), parent)
            with self.assertRaisesRegex(ValueError, "physical source"):
                learned_command(dict(motion, actor=13), binding, {})
        for parents in ([parent, parent, dict(parent, request_ns=11)], [dict(parent, plan=(5, 0))]*3):
            with patch("audit_active_boundary.command_parent", side_effect=parents), self.assertRaises(ValueError):
                learned_command(motion, binding, {})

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

    def test_controller_trace_does_not_infer_send_from_batched_receipt(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "nx").mkdir()
            (path / "trial").mkdir()
            (path / "nx/central-1.events.csv").write_text(
                "ns,event,epoch,role,value,deadline\n"
                "899,carla-ai-request,4,7,897,910\n"
                "902,carla-ai-not-ready,4,7,5,11\n"
                "906,carla-controller-held,4,7,901,871\n")
            timing = path / "trial/pose-timing.csv"
            timing.write_text("event,frame,source_ns,begin_ns,end_ns\n"
                              "receipt,10,600,80,91\nreceipt,11,610,90,91\nsent,11,610,91,92\n")
            clock = Mock()
            clock.bounds.return_value = (901, 904)
            trace = controller_trace(path, 4, 900, 905, 11, clock)
            self.assertEqual([e["event"] for e in trace["nx_events"]], ["carla-ai-not-ready"])
            self.assertNotIn("host_sent_ns", trace["pose_frames"][10])
            self.assertEqual(trace["pose_frames"][11]["send_end_nx_bounds_ns"], (901, 904))
            clock.bounds.assert_called_once_with(92)
            with self.assertRaisesRegex(ValueError, "owner"):
                controller_trace(path, 5, 900, 905, 11, clock)
            timing.write_text(timing.read_text().replace("sent,11,610", "sent,11,611"))
            with self.assertRaisesRegex(ValueError, "pose timing"):
                controller_trace(path, 4, 900, 905, 11, clock)
