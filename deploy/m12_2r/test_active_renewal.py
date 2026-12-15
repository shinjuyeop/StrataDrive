import unittest
from unittest.mock import patch

from audit_active_plan import verify_empty_phase, verify_history
from audit_active_renewal import applied, duplicate_boundaries, expired_repeats, power_handoffs, transition


class ActiveRenewalTest(unittest.TestCase):
    def test_classical_power_handoff_requires_two_advances_and_the_original_end(self):
        def event(kind, value, deadline):
            return dict(event="carla-ai-" + kind, value=value, deadline=deadline, epoch=1, role=7)

        old, new, end = 950398394405418, 950398408100000, 950398439486825
        roots = {t: dict(request_ns=t, deadline_ns=end, plan=(seq, 0), scene_frame=2940)
                 for t, seq in ((old, 2631), (new, 2632))}
        stream = [event("pose", 2951, 950398380298049), event("request", old, end),
                  event("power-handoff", 950398370368386, end),
                  event("wheel-advance", 950398380298049, 950398398836133),
                  event("pose", 2952, 950398398836133), event("request", new, end)]
        self.assertEqual(power_handoffs(stream, roots, 1)[new]["prior"], (2631, 0))
        for index, change in ((2, dict(deadline=end+1)), (3, dict(value=950398398836133)),
                              (4, dict(value=2951)), (5, dict(epoch=2))):
            bad = list(stream)
            bad[index] = dict(stream[index], **change)
            with self.assertRaises(ValueError):
                power_handoffs(bad, roots, 1)
        for missing in (2, 3, 5):
            with self.assertRaises(ValueError):
                power_handoffs(stream[:missing]+stream[missing+1:], roots, 1)
        for change in (dict(plan=(2632, 4302)), dict(scene_frame=2947)):
            with self.assertRaises(ValueError):
                power_handoffs(stream, {old: roots[old], new: dict(roots[new], **change)}, 1)

    def test_m1315h_only_the_exact_controller_request_can_cover_the_empty_recovery_slot(self):
        # Replay the duplicate with an explicitly hypothetical 2632 receipt.
        end = 950398439486825
        expiry = 950398470339919
        prior = dict(slot=950398401377233, active_offered=True, supervisor=[1, 0, 1],
                     learned_status=10, prior_offer_expiry_ns=expiry,
                     pose=[1, 2, 2952, 950398398836133], original_pose=[1, 3, 2952, 29617661197],
                     pose_sources_ns=[950398398836133, 950398380298049, 950398398836133],
                     scene=[1, 2, 2940, 950398270339919], scene_expiry=expiry,
                     active_reference=[1, 2952, 950398398836133, 950398401377233, expiry,
                                       950398407599026, 2632, 0, 950398270339919])
        row = dict(prior, slot=950398411377233, active_offered=False, supervisor=None,
                   active_reference=None, empty_phase=True, learned_status=1, learned_sequence=2747,
                   classical_reason=2, classical=dict(normal_stop=False), classical_ready=950398412259082,
                   native_decision=950398412265450, force=[1, 2, 3, 950398450298050],
                   controller_request=[2632, 0, end])
        self.assertTrue(verify_empty_phase(prior, row))
        self.assertEqual(duplicate_boundaries([prior, row])[0]["outcome"], "empty")
        for change in (dict(controller_request=[2631, 0, end]), dict(controller_request=[2632, 4302, end]),
                       dict(scene_expiry=expiry+1), dict(submitted_ns=1), dict(active_offered=True)):
            with self.assertRaises(ValueError):
                duplicate_boundaries([prior, dict(row, **change)])
        with self.assertRaises(ValueError):
            verify_empty_phase(dict(prior, supervisor=[1, 1, 0]), row)
        samples = [(row["slot"], row["classical_ready"], row["controller_request"], expiry)]
        requests = [(950398408100000, (2632, 0), end)]
        self.assertEqual(verify_history(samples, requests, classical=True)["minimum_margin_ns"], 27_227_743)
        with self.assertRaises(ValueError):
            verify_history(samples, requests)
        with self.assertRaises(ValueError):
            verify_history(samples, [(requests[0][0], (2631, 0), end)], classical=True)

    def test_m1316d_confirms_two_consecutive_classical_dispatches_on_the_same_scene(self):
        slot, expiry = 953933792058964, 953933840967719
        pose = [1, 2, 3988, 953933780680441]
        scene = [1, 2, 3974, 953933640967719]
        ref = [1, *pose[2:], slot-10_000_000, expiry, 953933787473686, 3648, 0,
               scene[3], expiry, 953933760697553, 0, 0, 0, 0, 0, .5, 1]
        prior = dict(slot=ref[3], active_offered=True, supervisor=[1, 0, 4], learned_status=10,
                     pose=pose, pose_sources_ns=[pose[3], 953933750734784, pose[3]], original_pose=pose,
                     scene=scene, scene_expiry=expiry, active_reference=ref, prior_offer_expiry_ns=expiry)
        old = [1, 3986, 953933760697553, slot-20_000_000, expiry, 953933776778871, 3647, 0,
               scene[3], expiry, 953933750734784, *ref[11:]]
        earlier = dict(prior, slot=old[3], active_reference=old, pose=[1, 2, *old[1:3]])
        row = dict(prior, slot=slot, active_offered=False, supervisor=None, active_reference=None,
                   empty_phase=True, learned_status=1, learned_sequence=3763, classical_reason=2,
                   classical=dict(normal_stop=False), classical_ready=953933793098480,
                   native_decision=953933793104529, force=[1, 2, 3, 953933840233442],
                   controller_request=[3647, 0, 953933830231166])
        boundary, = duplicate_boundaries([earlier, prior, row])
        self.assertEqual((boundary["outcome"], boundary["margin_ns"]), ("empty", 37_132_686))
        for i in (1, 2, 3, 4, 6, 7, 8, 9, 10, 16, 17):
            changed = old.copy()
            changed[i] = ref[i]+1
            with self.subTest(index=i), self.assertRaises(ValueError):
                duplicate_boundaries([dict(earlier, active_reference=changed), prior, row])
        with self.assertRaises(ValueError):
            duplicate_boundaries([dict(earlier, active_offered=False), prior, row])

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
