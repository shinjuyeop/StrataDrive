import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from audit_s01_command_gap import LEAVES, NORMAL_PROOF_AGE, batch, ingress_age, supply


class CommandGapTest(unittest.TestCase):
    def setUp(self):
        self.commands = [dict(leaf=leaf, root_sequence=4, root_nx=40, root_expiry_nx=85,
                              sequence=7, command_nx=50, actual_nx=58, actual_causal=7,
                              expiry_nx=80 + i) for i, leaf in enumerate(LEAVES)]

    def test_earliest_original_expiry(self):
        result = batch(self.commands)
        self.assertEqual(result["expiry_ns"], 80)
        self.assertTrue(result["causal"])

    def test_mixed_parent_missing_or_duplicate_leaf_is_not_a_batch(self):
        self.assertIsNone(batch(self.commands[:2]))
        for change in (dict(leaf=LEAVES[1]), dict(root_sequence=3), dict(root_expiry_nx=90),
                       dict(root_nx=38), dict(leaf="unknown")):
            self.assertIsNone(batch([dict(self.commands[0], **change), *self.commands[1:]]))

    def test_prior_actual_is_not_a_causal_successor(self):
        for change in (dict(actual_nx=49), dict(actual_causal=6)):
            self.assertFalse(batch([dict(self.commands[0], **change), *self.commands[1:]])["causal"])

    def test_no_extension_past_parent(self):
        self.commands[1]["expiry_nx"] = 86
        with self.assertRaisesRegex(ValueError, "chronology"):
            batch(self.commands)

    def test_both_ends_must_match_in_order_and_content(self):
        clock = Mock()
        clock.bounds.return_value = (10, 14)
        host = [((4, 1), 12, b"host")]
        for peer in ([], [((4, 1), 11, b"different")], [((4, 1), 15, b"host")]):
            with patch("audit_s01_command_gap.records", side_effect=[host, peer]):
                with self.assertRaises(ValueError):
                    list(supply(Path("."), {}, clock, 10, 16))


class IngressAgeTest(unittest.TestCase):
    def setUp(self):
        self.clock = Mock(dynamic=True)
        self.clock.count.return_value = 7
        self.upper = 100 + NORMAL_PROOF_AGE + 1
        self.clock.bounds.side_effect = lambda t, n=None: (
            (self.upper - 200, self.upper) if n == 6 else (200, 220))
        self.gate = dict(phase="ingress", reason="native_ingress_context", observed="100",
                         attempts=1, first="500", last="500", generation="6")
        self.ingress = {100: (500, ["a", "b", "c", "d"], 0)}
        self.outputs = [(12, 150, 475, b"wire")]
        self.proof = (100, (1, 1, 255, 255, 255), ["a", "b", "c", "cmd", "d"], 0)

    def inspect(self, **gate):
        with patch("audit_s01_command_gap.proof_bytes", return_value=self.proof):
            return ingress_age(self.clock, dict(self.gate, **gate), 510, self.ingress, self.outputs)

    def test_recorded_generation_and_wire_bounds_are_distinct(self):
        result = self.inspect()
        self.assertEqual(result["age_margin_ns"], -1)
        self.assertEqual(result["age_bounds_ns"], [NORMAL_PROOF_AGE - 199, NORMAL_PROOF_AGE + 1])
        self.assertEqual(result["wire_interval_ns"], dict(wire_lower=50, wire_upper=70))
        self.assertEqual(result["host_to_ingress_ns"], 25)

    def test_age_limit_is_inclusive(self):
        self.upper -= 1
        with self.assertRaisesRegex(ValueError, "age does not explain"):
            self.inspect()

    def test_other_gate_rejections_and_unknown_generations_are_not_age_evidence(self):
        for update in (dict(reason="native_clock_or_service"), dict(phase="preview"),
                       dict(attempts=2), dict(first="499"), dict(generation="0"), dict(generation="8")):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.inspect(**update)

    def test_ingress_identity_and_rejection_must_match(self):
        _, packets, _ = self.ingress[100]
        for item in ((499, packets, 0), (500, packets, 1), (500, packets[::-1], 0)):
            self.ingress = {100: item}
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.inspect()

    def test_reject_ambiguous_missing_and_noncausal_records(self):
        for rows in ([], self.outputs * 2, [(12, 99, 475, b"wire")], [(12, 150, 501, b"wire")],
                     [(12, 221, 475, b"wire")]):
            self.outputs = rows
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.inspect()

    def test_late_capture_error_is_not_masked_by_a_match(self):
        def broken():
            yield 12, 150, 475, b"wire"
            raise ValueError("missing NX output")
        self.outputs = broken()
        with self.assertRaisesRegex(ValueError, "missing NX"):
            self.inspect()


if __name__ == "__main__":
    unittest.main()
