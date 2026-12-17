import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from audit_s01_command_gap import LEAVES, batch, supply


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


if __name__ == "__main__":
    unittest.main()
