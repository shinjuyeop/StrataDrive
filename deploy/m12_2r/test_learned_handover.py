from pathlib import Path
import tempfile
import unittest

from audit_active_plan import verify_empty_phase, verify_history
from replay_learned_handover import central_requests, completion_timing, controller_timing, grid, imu_timing, reply_timing, scene_windows, MS


class LearnedHandoverTest(unittest.TestCase):
    def test_m1313e_duplicate_is_only_an_empty_phase_after_a_sample(self):
        prior = dict(slot=944348273556219, history_only=True, pose=[1, 2, 1579, 944348272388617],
                     pose_sources_ns=[944348272388617, 944348252630059, 944348272388617],
                     original_pose=[1, 3, 1579, 15827763035], scene=[1, 2, 1567, 944348152384789],
                     scene_expiry=944348352384789, prior_offer_expiry_ns=944348343556219)
        row = dict(prior, slot=944348283556219, history_only=False, learned_status=1,
                   classical_reason=2, classical=dict(normal_stop=0), classical_ready=944348284796475,
                   native_decision=944348284801435, force=[1, 2, 3, 944348331587755])
        verify_empty_phase(prior, row)
        for change in (dict(slot=row["slot"]+1), dict(learned_status=2), dict(scene=None),
                       dict(submitted_ns=row["classical_ready"]), dict(pose=[1, 2, 1580, 944348282371536]),
                       dict(native_decision=944348293556219), dict(prior_offer_expiry_ns=944348353556219)):
            with self.assertRaises(ValueError):
                verify_empty_phase(prior, dict(row, **change))
        with self.assertRaises(ValueError):
            verify_empty_phase(dict(prior, history_only=False), row)
        # m1313g had a new, dispatched Learned reference before the duplicate.
        expiry = prior["prior_offer_expiry_ns"]
        dispatched = dict(prior, history_only=False, learned_status=10, active_offered=True,
                          prior_offer_expiry_ns=expiry-MS, active_reference=[0]*4+[expiry, 0, 3887, 4302])
        verify_empty_phase(dispatched, row)
        for change in (dict(active_offered=False), dict(prior_offer_expiry_ns=expiry),
                       dict(learned_status=4), dict(empty_phase=True)):
            with self.assertRaises(ValueError):
                verify_empty_phase(dict(dispatched, **change), row)

    def test_alternative_offer_is_distinct_from_an_observed_replacement(self):
        offers = {}
        for seq, end in ((1, 80), (2, 80), (3, 150)):
            ref = [0]*18
            ref[4] = ref[9] = end*MS
            ref[16:] = [.5, 1.]
            offers[seq, 0] = ref
        dispatched = {(1, 0): 32*MS, (2, 0): 46*MS, (3, 0): 66*MS}
        initial = ("event,value,deadline\ncarla-controller-late-root,44000000,44000000\n"
                   "carla-ai-plan,1,0\ncarla-ai-request,44000000,80000000\n")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.csv"
            path.write_text(initial + "carla-controller-late-root,64000000,64000000\n"
                            "carla-ai-plan,2,0\ncarla-ai-request,64000000,80000000\n")
            possible = scene_windows(path, offers, dispatched)
            self.assertEqual(possible["later_offers"][0]["alternative"], (3, 0))
            self.assertFalse(possible["observed_waits"])
            path.write_text(initial + "carla-ai-controller-wait,64000000,80000000\n"
                            "carla-ai-scene-refresh,2,80000000\n"
                            "carla-controller-late-root,64000000,67000000\n"
                            "carla-ai-plan,3,0\ncarla-ai-request,67000000,110000000\n")
            actual = scene_windows(path, offers, dispatched)
            self.assertEqual(actual["observed_waits"][0]["selected"], (3, 0))
            self.assertFalse(actual["later_offers"])
            offers[2, 0][16] = .3
            with self.assertRaisesRegex(ValueError, "model or limits"):
                scene_windows(path, offers, dispatched)

    def test_ingress_is_counted_once_and_replies_cannot_overlap(self):
        item = dict(slot=10, received=11, native_submit_ns=12, classical_ready=13,
                    native_decision=15, observed=17, pose=[1, 1, 7, 9])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pose-pipeline.csv"
            path.write_text("event,frame,begin_ns,end_ns\nreceipt,8,15,15\npush,8,15,16\n"
                            "sent,8,17,18\nplanner,7,10,23\nplanner,8,20,29\n")
            timing = reply_timing(path, [item], 10, 20)
            self.assertEqual(timing["during_native"], dict(receipt=1, push=0, sent=0))
            self.assertEqual(timing["during_reply"], dict(receipt=0, push=1, sent=1))
            with self.assertRaisesRegex(ValueError, "overlapping"):
                reply_timing(path, [item, dict(slot=20, received=21, classical_ready=22,
                                              native_decision=25, observed=27, pose=[1, 1, 8, 19])], 10, 20)
            with self.assertRaisesRegex(ValueError, "invalid reply order"):
                reply_timing(path, [dict(item, native_submit_ns=14)], 10, 20)

    def test_closed_wait_window_only_allows_unsubmitted_timeout_at_or_after_cutoff(self):
        row = dict(slot=21*MS, pose=[1, 1, 7, 10*MS], pose_sources_ns=[10*MS]*3,
                   active_offered=True, learned_status=4, prior_offer_expiry_ns=60*MS,
                   force=[0, 0, 0, 60*MS], scene_expiry=70*MS, admission_ns=29*MS+1,
                   classical_ready=28*MS, release_return_ns=29*MS, native_decision=30*MS,
                   learned_sequence=1, active_reference=[0]*6+[4, 0], inference_wall_ns=0,
                   skipped_submit_ns=29*MS, fixed_live_decision=True)
        result = completion_timing([row])
        self.assertEqual(result["skipped_submissions"][0]["limits"], ["imu"])
        self.assertEqual(result["skipped_submissions"][0]["classical_offer"], 4)
        with self.assertRaisesRegex(ValueError, "exported"):
            completion_timing([dict(row, active_reference=[0]*6+[4, 4302])])
        self.assertEqual(result["imu_with_inference"], 0)
        for change in (dict(skipped_submit_ns=29*MS-1), dict(inference_wall_ns=1),
                       dict(moving_timeout=True), dict(learned_status=10), dict(learned_raw=[1.])):
            with self.assertRaisesRegex(ValueError, "unjustified"):
                completion_timing([dict(row, **change)])
        early = dict(row, prior_offer_expiry_ns=47*MS)
        self.assertEqual(completion_timing([early])["skipped_submissions"][0]["late_by_ns"], 2*MS)
        late = dict(slot=31*MS, classical_ready=33*MS, release_return_ns=34*MS,
                    native_decision=36*MS, learned_sequence=2, discarded_completion=dict(
                        sequence=1, wall_ns=1, enqueue_to_finish_ns=2, inference_status=10))
        with self.assertRaisesRegex(ValueError, "discarded"):
            completion_timing([row, late])

    def test_discarded_completion_belongs_to_prior_timeout_only(self):
        first = dict(slot=21*MS, pose=[1, 1, 7, 10*MS], pose_sources_ns=[10*MS]*3,
                     active_offered=True, learned_status=4, prior_offer_expiry_ns=60*MS,
                     force=[0, 0, 0, 60*MS], scene_expiry=70*MS, admission_ns=29*MS,
                     classical_ready=24*MS, release_return_ns=25*MS, native_decision=29*MS,
                     learned_sequence=1, active_reference=[0]*6+[4, 0], inference_wall_ns=0)
        item = dict(sequence=1, wall_ns=6*MS, enqueue_to_finish_ns=7*MS, inference_status=10)
        second = dict(slot=31*MS, classical_ready=33*MS, release_return_ns=34*MS,
                      native_decision=36*MS, learned_sequence=2, discarded_completion=item)
        self.assertEqual(completion_timing([first])["imu_with_inference"], 0)
        result = completion_timing([first, second])
        self.assertEqual((result["imu_with_discarded"], result["exceeds_remaining"]), (1, 1))
        self.assertEqual(result["samples"][0]["timeout_sequence"], 4)
        self.assertEqual(result["samples"][0]["remaining_ns"], 5*MS)
        self.assertEqual(result["discarded_after_closed_window"], [])
        # Older runs queued work even though the prior handoff had already
        # consumed the reserve at Classical readiness. The late job ran
        # through the next real slot without extending the original lease.
        prior = dict(first, prior_offer_expiry_ns=44*MS)
        self.assertEqual(completion_timing([prior, second])["discarded_after_closed_window"],
                         [dict(sequence=1, slot_ns=21*MS, inference_ns=6*MS,
                               limits=["handover"], reaches_next_slot=True)])
        for item_change in (dict(sequence=2), dict(wall_ns=8*MS), dict(enqueue_to_finish_ns=11*MS)):
            with self.assertRaises(ValueError):
                completion_timing([first, dict(second, discarded_completion=dict(item, **item_change))])
        for previous in (dict(first, inference_wall_ns=1), dict(first, learned_status=10)):
            with self.assertRaises(ValueError):
                completion_timing([previous, second])
        with self.assertRaises(ValueError):
            completion_timing([first, second, dict(second, learned_sequence=3)])

    def test_imu_limit_joins_the_first_request_not_the_nearest_pose_or_log(self):
        slot = 21*MS
        row = dict(slot=slot, pose=[1, 1, 7, 10*MS], pose_sources_ns=[10*MS]*3,
                   active_offered=True, learned_status=4, prior_offer_expiry_ns=60*MS,
                   force=[0, 0, 0, 60*MS], scene_expiry=70*MS, admission_ns=29*MS,
                   native_decision=29*MS, dispatch_ns=30*MS, active_reference=[0]*6+[4, 0])
        frames = {8: dict(receipt=dict(source_ns=20*MS, end_ns=22*MS),
                          push=dict(end_ns=23*MS), first_snapshot=dict(end_ns=24*MS))}
        def choice(at, n):
            return dict(request_ns=at, selected_ns=at+10, frame=n, plan=3, model=4302)
        # The first event was logged after the slot began but used an older request.
        choices = [choice(slot-5, 7), choice(24*MS, 7), choice(31*MS, 8)]
        result = controller_timing(frames, choices, [row])
        self.assertEqual(result["next_snapshot_by_selection"], 1)
        self.assertIsNone(result["samples"][0]["timeout_request_ns"])
        choices.append(dict(choice(34*MS, 8), plan=4, model=0))
        self.assertEqual(controller_timing(frames, choices, [row])["slot_to_timeout_request_ms"]["p50"], 13)
        with self.assertRaises(ValueError):
            controller_timing(frames, [dict(choice(24*MS, 7), plan=4, model=0)], [row])
        self.assertEqual(result["next_pose_selected"], 0)
        self.assertEqual(result["selection_before_decision"], 1)
        self.assertEqual(result["samples"][0]["request_ns"], 3*MS)
        self.assertEqual(controller_timing(frames, choices[2:], [row])["with_selection"], 0)
        self.assertEqual(controller_timing(frames, [choice(25*MS, 8)], [row])["next_pose_selected"], 1)
        with self.assertRaises(ValueError):
            controller_timing(frames, choices, [dict(row, dispatch_ns=28*MS)])
        with self.assertRaises(ValueError):
            controller_timing({}, choices, [row])

    def test_next_imu_source_does_not_imply_arrival_of_both_inputs(self):
        row = dict(slot=21*MS, pose=[1, 1, 7, 10*MS], pose_sources_ns=[10*MS]*3,
                   received=23*MS, classical_ready=25*MS, admission_ns=29*MS,
                   active_offered=True, learned_status=4, prior_offer_expiry_ns=60*MS,
                   force=[0, 0, 0, 60*MS], scene_expiry=70*MS)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pose-pipeline.csv"
            path.write_text("event,frame,source_ns,end_ns\nreceipt,7,10000000,12000000\n"
                            "receipt,8,20000000,22000000\npush,8,0,24000000\n")
            timing = imu_timing(path, [row])
            self.assertEqual(timing["next_source_by_slot"], 1)
            self.assertEqual(timing["next_both_by_read"], 0)
            self.assertEqual(timing["next_last_event"], dict(receipt=0, push=1, simultaneous=0))
            self.assertEqual(timing["next_both_by_classical_ready"], 1)
            self.assertEqual(timing["next_both_by_selected_imu_cutoff"], 1)
            self.assertEqual(timing["next_both_minus_slot_ms"]["p50"], 3)
            self.assertEqual(timing["wait_left_after_classical_ms"]["p50"], 4)
            original = path.read_text()
            for at, last, ready in [(24, "simultaneous", 1), (29, "receipt", 1), (30, "receipt", 0)]:
                path.write_text(original.replace("22000000", str(at*MS)))
                timing = imu_timing(path, [row])
                self.assertEqual(timing["next_last_event"][last], 1)
                self.assertEqual(timing["next_both_by_classical_ready"], int(at <= 25))
                self.assertEqual(timing["next_both_by_selected_imu_cutoff"], ready)
            path.write_text(path.read_text().split("push,")[0])
            with self.assertRaises(ValueError):
                imu_timing(path, [row])

    def test_wait_budget_includes_both_full_intervals(self):
        for expiry, count in ((36*MS, 0), (36*MS-1, 1)):
            report = grid({0: expiry, 100*MS: 200*MS}, 0, 20*MS, 0, 10*MS, 6*MS)
            self.assertEqual(report["comparisons"], 1)
            self.assertEqual(report["handover_budget_short"], count)

    def test_new_ack_during_computation_cannot_refresh_previous_offer(self):
        report = grid({0: 42*MS, 11*MS: 110*MS, 15*MS: 115*MS, 100*MS: 200*MS},
                      0, 30*MS, 0, 10*MS, 6*MS)
        self.assertEqual(report["superseded_during_calculation"], 1)
        self.assertEqual(report["handover_budget_short"], 1)

    def test_request_deadline_cannot_exceed_the_selected_model(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.csv"
            path.write_text("ns,event,value,deadline\n24,carla-ai-plan,1,4302\n25,carla-ai-request,23,30\n")
            self.assertEqual(central_requests(path, {(1, 4302): [0]*4+[30, 22]}), [(25, 30)])
            for ref in ({(1, 0): [0]*4+[30, 22]}, {(1, 4302): [0]*4+[29, 22]}):
                with self.assertRaises(ValueError):
                    central_requests(path, ref)

    def test_only_latest_verified_request_with_full_margin_can_defer(self):
        requests = [(4*MS, (8, 4302), 30*MS), (8*MS, (9, 0), 40*MS)]
        sample = (7*MS, 9*MS, [8, 4302, 30*MS], 45*MS)
        self.assertEqual(verify_history([sample], requests),
                         dict(confirmed=1, minimum_margin_ns=21*MS))
        for provider, checked in ((8*MS, 9*MS), (7*MS, 10*MS), (3*MS, 9*MS)):
            with self.assertRaises(ValueError):
                verify_history([(provider, checked, *sample[2:])], requests)
