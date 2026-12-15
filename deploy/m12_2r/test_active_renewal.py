import unittest
from unittest.mock import patch

from audit_active_renewal import applied, duplicate_boundaries, expired_repeats, transition


class ActiveRenewalTest(unittest.TestCase):
    def test_m1315g_first_refresh_requires_matching_controller_and_three_full_slots(self):
        dispatch = dict(active_offered=True, active_reference=[
            1, 4539, 949954621153918, 949954632757427, 949954712757427,
            949954637626229, 4328, 4302, 949954541426178])
        prior = dict(slot=949954652757427, history_only=True, pose=[1, 2, 4542, 949954650972072],
                     pose_sources_ns=[949954650972072, 949954641070021, 949954650972072],
                     original_pose=[1, 3, 4542, 45481274812], scene=[1, 2, 4531, 949954541426178],
                     scene_expiry=949954741426178, prior_offer_expiry_ns=949954712757427)
        # Counterfactual empty slot at the recorded protection boundary.
        row = dict(prior, slot=949954662757427, history_only=False, empty_phase=True,
                   learned_sequence=4331, learned_status=1, classical_reason=2,
                   classical=dict(normal_stop=False), classical_ready=949954664874125,
                   native_decision=949954664881901, force=[1, 2, 3, 949954710878576],
                   controller_request=[4328, 4302, 949954700876675])
        boundary, = duplicate_boundaries([dispatch, prior, row])
        self.assertEqual((boundary["margin_ns"], boundary["outcome"]), (36_002_550, "empty"))
        for change in (dict(controller_request=[4325, 4302, 949954700876675]),
                       dict(controller_request=[4328, 4302, 949954694874125]),
                       dict(dispatch_ns=1), dict(inference_wall_ns=1)):
            with self.assertRaises(ValueError):
                duplicate_boundaries([dispatch, prior, dict(row, **change)])
        dispatch["active_reference"][3] -= 10_000_000
        with self.assertRaisesRegex(ValueError, "duplicate refresh"):
            duplicate_boundaries([dispatch, prior, row])

    def test_m1315h_protection_retains_both_classical_sequences(self):
        dispatch = dict(active_offered=True, active_reference=[
            1, 2952, 950398398836133, 950398401377233, 950398470339919,
            950398407599026, 2632, 0, 950398270339919], pose=[1, 2, 2952, 950398398836133])
        row = dict(learned_sequence=2747, pose=dispatch["pose"], supervisor=[3, 1, 0],
                   classical_reason=2, slot=950398411377233, classical_ready=950398412259082,
                   active_offered=True, scene_expiry=950398470339919,
                   controller_request=[2631, 0, 950398439486825])
        boundary, = duplicate_boundaries([dispatch, row])
        self.assertEqual((boundary["dispatched_plan"], boundary["controller_plan"],
                          boundary["margin_ns"], boundary["outcome"]),
                         ([2632, 0], [2631, 0], 27_227_743, "protection"))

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
