import unittest
from unittest.mock import patch

from audit_active_renewal import applied, expired_repeats, transition


class ActiveRenewalTest(unittest.TestCase):
    def test_expired_duplicate_requires_unchanged_inputs_and_no_submission(self):
        prior = dict(learned_status=11, slot=30_000_000, pose=[1, 1, 3, 19_400_000],
                     original_pose=[1, 1, 3, 10], pose_sources_ns=[19_400_000]*3)
        row = dict(prior, expired_repeat=True, learned_sequence=4, learned_status=1,
                   classical_reason=1, slot=40_000_000)
        self.assertEqual(expired_repeats([prior, row]), [dict(sequence=4, frame=3, expired_by_ns=600_000)])
        for change in (dict(submitted_ns=1), dict(active_offered=True), dict(pose_sources_ns=[20_000_000]*3),
                       dict(slot=50_000_000), dict(history_only=True)):
            with self.assertRaises(ValueError):
                expired_repeats([prior, dict(row, **change)])
        with self.assertRaisesRegex(ValueError, "newly expired"):
            expired_repeats([dict(r, pose_sources_ns=[20_000_000]*3) for r in (prior, row)])

    def test_m1314e_prior_command_ended_while_plan_and_controller_were_current(self):
        previous = dict(plan=(2927, 4302), request_ns=947158870901359, expires_ns=947158906320824,
                        deadline_ns=947158906320824, command_expiry_ns=947158898874926,
                        physical_expiry_ns=947158898874926)
        current = dict(plan=(2816, 0), request_ns=947158901069117)
        result = transition(previous, current)
        self.assertEqual(result["physical_remaining_ns"], -2194191)
        self.assertEqual(result["controller_remaining_ns"], 5251707)
        for other in (previous, dict(current, request_ns=previous["request_ns"]),
                      dict(current, plan=previous["plan"])):
            with self.assertRaisesRegex(ValueError, "not a successor"):
                transition(previous, other)

    def test_bind_all_three_commands_and_the_earliest_physical_limit(self):
        proof = dict(actual=[], commands=[], release=[], credit=[], permission=0)
        receipt = dict(original_actual=dict(native=proof), original_nx_expiry=80, frame=7)
        roots = {10: dict(plan=(12, 4302), deadline_ns=100)}
        commands = [dict(root_nx=10, root_expiry_nx=100, command_nx=20, expiry_nx=90) for _ in range(3)]
        with patch("audit_active_renewal.parents", return_value=[(3, 10)] * 3) as parents, \
                patch("audit_active_renewal.packet_limits", return_value=(commands, {"wheel": 80}, 0, 0)):
            self.assertEqual(applied(receipt, roots, 1)["limiting"], ["wheel"])
            with self.assertRaisesRegex(ValueError, "physical expiry"):
                applied(dict(receipt, original_nx_expiry=90), roots, 1)
            commands[2]["root_expiry_nx"] = 101
            with self.assertRaisesRegex(ValueError, "parent changed"):
                applied(receipt, roots, 1)
            parents.return_value[2] = (2, 9)
            with self.assertRaisesRegex(ValueError, "mixed"):
                applied(receipt, roots, 1)
            roots[9] = dict(plan=(12, 4302), deadline_ns=95)
            commands[2].update(root_nx=9, root_expiry_nx=95)
            current = applied(receipt, roots, 1)
            self.assertEqual(current["deadline_ns"], 95)
            self.assertEqual(current["parents"][-1], (2, 9))
