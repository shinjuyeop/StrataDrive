import unittest

from end_to_end_budget import parent_gaps
from timing_contract import MS


class ParentGapsTest(unittest.TestCase):
    def test_counts_only_releases_whose_entire_clock_range_is_inside(self):
        old = 100 * MS
        new = 120 * MS
        first = 123 * MS
        last = 118 * MS
        due = [(last, last), (last + 1, first - 1), (first - 1, first)]
        bound = parent_gaps([old, new], {old: old + MS, new: first}, due, 12 * MS)
        self.assertEqual(bound["lower_bound_gap_ms"]["min"], 5)
        self.assertEqual(bound["due_strictly_in_gap"], 1)

    def test_skipped_parent_uses_earliest_packet_with_all_newer_parents(self):
        roots = [100 * MS, 120 * MS, 140 * MS]
        bound = parent_gaps(roots, {roots[0]: 101 * MS, roots[2]: 142 * MS}, [], 12 * MS)
        self.assertEqual(bound["matched_pairs"], 2)
        self.assertEqual(bound["lower_bound_gap_ms"]["max"], 24)
        self.assertEqual(bound["lower_bound_gap_ms"]["min"], 4)

    def test_100hz_overlap_is_zero_and_a_held_release_still_counts(self):
        roots = [100 * MS, 110 * MS, 130 * MS]
        first = {root: root + 3 * MS for root in roots}
        bound = parent_gaps(roots, first, [], 12 * MS, period=10 * MS)
        self.assertEqual(bound["positive_pairs"], 1)
        self.assertEqual(bound["matched_pairs"], 2)
        self.assertEqual(bound["lower_bound_gap_ms"]["min"], 0)
        self.assertEqual(bound["lower_bound_gap_ms"]["max"], 5)

    def test_unobserved_transition_has_no_measured_duration(self):
        bound = parent_gaps([100 * MS, 120 * MS], {100 * MS: 103 * MS}, [], 12 * MS)
        self.assertEqual(bound["observed_adjacent_pairs"], 1)
        self.assertEqual(bound["matched_pairs"], 0)
        self.assertEqual(bound["lower_bound_gap_ms"], {"count": 0})


if __name__ == "__main__":
    unittest.main()
