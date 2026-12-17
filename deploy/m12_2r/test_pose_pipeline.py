from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_pose_pipeline import (stages, controller, plant_receipts, joint_lookups, active_observations,
                                 fixed_slot_receipts)


class PosePipelineTest(unittest.TestCase):
    def test_empty_slot_requires_proof_of_late_receipt_before_ordering(self):
        common = dict(raw_scene=[1, 3, 10, 60], raw_scene_times=[75, 40_000_060],
                      native_metric_ack=[10, 60, True, 17_000_000],
                      original_pose=[1, 3, 21, 202], raw_pose_sources=[202]*3)
        empty = dict(**common, slot=20_000_000, received=23_000_000, pose=None, scene=None,
                     latest_loc_frame=21, active_offered=False, active_reference=None, supervisor=None)
        ordered = dict(**common, slot=30_000_000, received=32_000_000, pose=[1, 2, 21, 18_000_000],
                       pose_sources_ns=[18_000_000]*3, latest_loc_frame=22, grid_successor=22,
                       scene=[1, 2, 10, 10_000_000], capture_pose=[1, 2, 10, 10_000_000], scene_expiry=50_000_000)
        records = {21: dict(receipt=dict(source_ns=18_000_000, end_ns=20_168_221),
                            tap_dequeue=dict(end_ns=20_400_000), udp=dict(source_ns=202),
                            sent=dict(source_ns=18_000_000, end_ns=22_000_000, imu_ns=18_000_000,
                                      gnss_ns=18_000_000, wheel_ns=18_000_000)),
                   22: dict(receipt=dict(source_ns=28_000_000, end_ns=29_700_000),
                            udp=dict(begin_ns=29_900_000), sent=dict(source_ns=28_000_000,
                            begin_ns=31_000_000, end_ns=31_500_000))}
        audit = fixed_slot_receipts([empty, ordered], records)
        self.assertEqual((audit["checked"], audit["ordered_poses"]), (1, 1))
        for edits in (dict(active_offered=True), dict(supervisor=[3, 1, 0]), dict(raw_scene=None),
                      dict(received=21_999_999), dict(latest_loc_frame=20), dict(original_pose=[1, 3, 21, 203]),
                      dict(raw_pose_sources=[202, 201, 202]), dict(native_metric_ack=[10, 60, True, 20_000_001])):
            with self.assertRaisesRegex(ValueError, "late receipt"):
                fixed_slot_receipts([dict(empty, **edits), ordered], records)
        records[21]["receipt"]["end_ns"] = empty["slot"]
        with self.assertRaisesRegex(ValueError, "late receipt"):
            fixed_slot_receipts([empty, ordered], records)

    def test_two_publications_before_release_require_the_previous_deferral(self):
        frames = {}
        for n, source, sent in ((19, 8, 9), (20, 18, 19), (21, 19, 21), (22, 28, 29)):
            stamp = source * 1_000_000
            frames[n] = dict(receipt=dict(source_ns=stamp, end_ns=stamp+100),
                             tap_dequeue=dict(end_ns=stamp+200), udp=dict(begin_ns=stamp+300),
                             sent=dict(begin_ns=sent*1_000_000-10, end_ns=sent*1_000_000, source_ns=stamp,
                                       imu_ns=stamp, gnss_ns=stamp, wheel_ns=stamp))
        plans = []
        for n in (19, 20, 21):
            source = frames[n]["sent"]["source_ns"]
            slot = (n-18)*10_000_000
            row = dict(slot=slot, received=slot+2_000_000, pose=[1, 2, n, source],
                       pose_sources_ns=[source]*3, scene=[1, 2, 10, 12])
            if n > 19:
                row.update(grid_successor=n+1, latest_loc_frame=n+1)
            plans.append(row)
        self.assertEqual(fixed_slot_receipts(plans, frames)["ordered_poses"], 2)
        del plans[1]["grid_successor"]
        with self.assertRaisesRegex(ValueError, "unbound ordered grid"):
            fixed_slot_receipts(plans, frames)

    def test_ordered_grid_pose_is_bound_to_publication_and_successor_datagram(self):
        first = dict(slot=20_000_000, pose=[1, 2, 20, 18_000_000], scene=[1, 2, 10, 12],
                     received=21_000_000)
        second = dict(first, slot=30_000_000, received=31_000_000, pose=[1, 2, 21, 28_000_000],
                      pose_sources_ns=[28_000_000, 16_000_000, 28_000_000],
                      latest_loc_frame=22, grid_successor=22)
        frames = {n: dict(receipt=dict(source_ns=s, end_ns=s+100), tap_dequeue=dict(end_ns=s+200))
                  for n, s in [(20, 18_000_000), (21, 28_000_000), (22, 29_000_000)]}
        frames[21]["sent"] = dict(end_ns=29_000_000, source_ns=28_000_000, imu_ns=28_000_000,
                                  wheel_ns=28_000_000, gnss_ns=16_000_000)
        frames[22]["udp"] = dict(begin_ns=30_000_001)
        frames[22]["sent"] = dict(begin_ns=30_100_000, end_ns=30_200_000, source_ns=29_000_000)
        self.assertEqual(fixed_slot_receipts([first, second], frames)["ordered_poses"], 1)
        # m1324a. A PAIR advanced during this release, after its admission cutoff.
        admitted = dict(first, raw_scene=[1, 3, 10, 75], native_metric_ack=[10, 75, True, 19_000_000],
                        scene_expiry=50_000_000, capture_pose=first["scene"])
        advanced = dict(admitted, **second, raw_scene=[1, 3, 17, 145],
                        active_offered=False, active_reference=[1])
        self.assertEqual(fixed_slot_receipts([admitted, advanced], frames)["ordered_poses"], 1)
        # Another exposure admitted before this slot must keep its own
        # capture and projected expiry when using the intervening pose.
        stamp = [1, 2, 17, 21_000_000]
        changed = dict(advanced, scene=stamp, capture_pose=stamp, raw_scene_times=[146, 30_000_145],
                       original_pose=[1, 3, 21, 202], native_metric_ack=[17, 145, True, 29_000_000],
                       scene_expiry=51_000_000, active_offered=True)
        self.assertEqual(fixed_slot_receipts([admitted, changed], frames)["ordered_poses"], 1)
        for changes in (dict(scene_expiry=51_000_001), dict(capture_pose=first["scene"]),
                        dict(native_metric_ack=[17, 145, True, 30_000_001]),
                        dict(raw_scene_times=[203, 30_000_145]), dict(raw_scene=[1, 3, 18, 145])):
            with self.assertRaisesRegex(ValueError, "ordered scene advance"):
                fixed_slot_receipts([admitted, dict(changed, **changes)], frames)
        for changes in (dict(raw_scene=[1, 4, 17, 145]), dict(raw_scene=[1, 3, 17, 75]),
                        dict(scene_expiry=50_000_001), dict(capture_pose=None), dict(active_offered=True),
                        dict(native_metric_ack=[17, 145, True, 30_000_001])):
            with self.assertRaisesRegex(ValueError, "ordered release scene"):
                fixed_slot_receipts([admitted, dict(advanced, **changes)], frames)
        pair = dict(second, pair_input_frame=22, original_pose=[1, 3, 21, 202])
        frames[21]["udp"] = dict(source_ns=202)
        self.assertEqual(fixed_slot_receipts([first, pair], frames)["ordered_poses"], 1)
        for bad in (dict(pair, pair_input_frame=21), dict(pair, original_pose=[1, 3, 22, 202]),
                    dict(pair, original_pose=[1, 3, 21, 203])):
            with self.assertRaises(ValueError):
                fixed_slot_receipts([first, bad], frames)
        for invalid in (dict(second, grid_successor=23), dict(second, scene=None), dict(second, pose=None)):
            with self.assertRaisesRegex(ValueError, "ordered grid"):
                fixed_slot_receipts([first, invalid], frames)
        frames[22]["udp"]["begin_ns"] = second["slot"] - 95_136
        self.assertEqual(fixed_slot_receipts([first, second], frames)["ordered_poses"], 1)
        frames[22]["sent"].update(begin_ns=29_999_900, end_ns=second["slot"])
        with self.assertRaisesRegex(ValueError, "unbound"):
            fixed_slot_receipts([first, second], frames)
        del frames[22]["sent"]
        with self.assertRaisesRegex(ValueError, "unbound"):
            fixed_slot_receipts([first, second], frames)

    def setUp(self):
        self.header = "event,frame,begin_ns,end_ns,source_ns,imu_ns,gnss_ns,wheel_ns\n"
        self.receipt = "receipt,15,90200000,90200000,90000000,0,0,0\n"
        self.sent = "sent,15,90300000,90400000,90000000,90000000,60000000,90000000\n"
        self.events = [
            ("carla-ai-pose-rx", 15, 90000000),
            ("carla-ai-not-ready", 5, 17),
            ("carla-ai-age-check", 15, 114000000),
            ("carla-ai-age-imu", 90000000, 90000000),
            ("carla-ai-age-gnss", 60000000, 90000000),
            ("carla-ai-controller-wait", 113800000, 130000000),
            ("carla-controller-held", 113800000, 90000000),
        ]

    def inputs(self, data):
        with TemporaryDirectory() as root:
            path = Path(root) / "pose.csv"
            path.write_text(self.header + data)
            return stages(path)[0]

    def test_loc_plan_timing_requires_matching_pose_and_snapshot_completion(self):
        snapshot = "snapshot,15,90200000,90300000,90000000,0,0,0\n"
        query = "loc_plan,15,90100000,90300000,90000000,0,0,0\n"
        self.assertEqual(self.inputs(snapshot + query)[15]["loc_plan"]["begin_ns"], 90100000)
        pair = query.replace("loc_plan", "loc_pair")
        self.assertEqual(self.inputs(snapshot + pair)[15]["loc_pair"]["begin_ns"], 90100000)
        for data in (query, pair, snapshot + query + pair, snapshot + pair + query,
                     snapshot + query * 2, snapshot + query.replace("15,", "16,"),
                     snapshot + query.replace("90100000", "90200001"),
                     snapshot + query.replace("90000000", "89999999"),
                     snapshot + query.replace("90300000", "90300001")):
            with self.assertRaisesRegex(ValueError, "invalid LOC PLAN"):
                self.inputs(data)

    def replay(self):
        rows = [dict(ns=114000100+i, epoch=1, role=7, event=e, value=v, deadline=d)
                for i, (e, v, d) in enumerate(self.events)]
        return controller(rows, self.inputs(self.receipt + self.sent), 1)

    def test_bind_sensor_clocks_and_keep_newer_physical_frame_distinct(self):
        _, (age,) = self.replay()
        self.assertEqual((age["physical_frame"], age["used_frame"]), (17, 15))
        self.assertEqual(age["stale"], ["imu"])
        self.assertTrue(age["held"])
        self.assertIsNone(age["same_slot_request"])
        self.assertFalse(age["physical_pose"])

    def test_recovery_needs_an_issued_request_in_the_same_slot(self):
        self.events.pop()
        self.events.extend([("carla-ai-pose-rx", 16, 100000000),
                            ("carla-ai-pose", 16, 100000000),
                            ("carla-ai-plan", 123, 0),
                            ("carla-ai-request", 118300000, 140000000)])
        data = self.receipt + self.sent
        data += "receipt,16,110000000,110000000,100000000,0,0,0\n"
        data += "sent,16,111000000,111001000,100000000,100000000,60000000,100000000\n"

        def recovery():
            rows = [dict(ns=118301000+i, epoch=1, role=7, event=e, value=v, deadline=d)
                    for i, (e, v, d) in enumerate(self.events)]
            _, (age,) = controller(rows, self.inputs(data), 1)
            return age["same_slot_request"]

        self.assertEqual(recovery()["frame"], 16)
        self.events[-1] = ("carla-ai-request", 118300001, 140000000)
        self.assertIsNone(recovery())

    def test_missing_central_ingress_or_mismatched_witness(self):
        self.events[3] = ("carla-ai-age-imu", 90000001, 90000000)
        with self.assertRaisesRegex(ValueError, "unbound"):
            self.replay()
        self.events.pop(3)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.replay()

    def test_reject_unmatched_or_renewed_sender(self):
        for data in (self.sent, self.receipt + self.sent * 2,
                     self.receipt + self.sent.replace("90000000", "90000001", 1)):
            with self.assertRaises(ValueError):
                self.inputs(data)

    def test_tap_read_and_dequeue_must_match_and_precede_publication(self):
        taken = "tap_dequeue,15,90200000,90290000,90000000,0,0,0\n"
        self.inputs(self.receipt + taken + self.sent)
        for invalid in (taken + taken, taken.replace("90290000", "90300001"),
                        taken.replace("90000000", "90000001"), taken.replace("90200000", "90200001")):
            with self.assertRaises(ValueError):
                self.inputs(self.receipt + invalid + self.sent)

    def test_planner_must_consume_pre_slot_receipt_before_using_pose(self):
        frames = {15: dict(receipt=dict(source_ns=80, end_ns=90), tap_dequeue=dict(end_ns=110))}
        plan = dict(pose=[1, 2, 15, 80], slot=100, received=115, active_offered=True)
        result = fixed_slot_receipts([plan], frames)
        self.assertEqual((result["checked"], result["taken_after_slot"], result["offered"]), (1, 1, 1))
        for changed in (dict(plan, slot=89), dict(plan, received=109), dict(plan, pose=[1, 2, 15, 79])):
            with self.assertRaisesRegex(ValueError, "cutoff"):
                fixed_slot_receipts([changed], frames)

    def test_cached_join_depends_on_completed_snapshot_and_receipt(self):
        snap = "snapshot,15,90150000,90190000,600,0,0,0\n"
        joined = "cached,15,90210000,90290000,600,0,0,0\n"
        valid = snap + self.receipt + joined + self.sent
        self.assertIn("sent", self.inputs(valid)[15])
        for invalid in (valid.replace("90210000", "90199000"),
                        valid.replace("90190000", "90220000"),
                        valid.replace("90290000", "90400001")):
            with self.assertRaisesRegex(ValueError, "cached pose"):
                self.inputs(invalid)

    def test_rx_and_use_must_be_in_order(self):
        self.events = [("carla-ai-pose", 15, 90000000), self.events[0]]
        with self.assertRaisesRegex(ValueError, "before Central"):
            self.replay()

    def test_m136a_plant_read_before_planner_but_after_full_slot_start(self):
        frames = {5166: dict(receipt=dict(source_ns=868790232537958, end_ns=868790243209071))}
        sensor = dict(frame=5166, received_ns=868790233864125)
        result = plant_receipts([sensor], frames)
        self.assertEqual(result["plant_to_reader_ms"]["max"], 9.344946)
        self.assertEqual(result["past_full_slot_start"][0]["frame"], 5166)
        for bad in ([], [sensor, sensor], [dict(sensor, received_ns=868790243209072)]):
            with self.assertRaises(ValueError):
                plant_receipts(bad, frames)
        frames[5166]["receipt"]["end_ns"] = 868790242537958
        self.assertFalse(plant_receipts([sensor], frames)["past_full_slot_start"])

    def test_shared_lookup_time_is_part_of_the_original_decision_budget(self):
        frames = self.inputs(self.receipt + "snapshot,15,90210000,90290000,600,0,0,0\n" + self.sent)
        plan = dict(joint_snapshot=True, active_offered=True, latest_loc_frame=15, provider=90210000,
                    native_metric_ack=[8, 500, True, 90200000], original_pose=[1, 2, 15, 600],
                    slot=90210000, native_decision=100210000,
                    active_reference=[1, 15, 90000000, 90210000, 170210000, 100210000])
        self.assertEqual(joint_lookups([plan], frames)["lookup_to_decision_ms"]["max"], 10.)
        for invalid in (dict(provider=90210001), dict(slot=90400000), dict(latest_loc_frame=16),
                        dict(native_decision=100210001), dict(native_decision=100209999),
                        dict(active_reference=plan["active_reference"][:-1]+[100210001])):
            with self.assertRaises(ValueError):
                joint_lookups([dict(plan, **invalid)], frames)

    def test_m136f_late_supervisor_withdrawal_is_not_an_offered_reference(self):
        frames = self.inputs("receipt,22516,873560071661258,873560071661258,873560069306847,0,0,0\n"
                             "snapshot,22516,873560071956598,873560075284316,224794581082,0,0,0\n")
        plan = dict(joint_snapshot=True, active_offered=True, active_reference=None,
                    latest_loc_frame=22516, provider=873560069127331,
                    native_metric_ack=[22507, 224704581084, True, 873560070698083],
                    slot=873560071956598, received=873560078330168, classical_ready=873560082344410,
                    native_decision=873560082349179, supervisor=[3, 3, 0], dispatch_ns=873560082897681)
        audit = joint_lookups([plan], frames)
        self.assertEqual(audit["attempts"], 1)
        self.assertEqual(audit["lookup_to_decision_ms"]["samples"], 0)
        late, = audit["late_decisions"]
        self.assertEqual(late["overrun_ns"], 392581)
        self.assertEqual(late["withdrawal_sent_ns"], plan["dispatch_ns"])
        for invalid in (dict(provider=plan["slot"]+1), dict(supervisor=[1, 1, 0]),
                        dict(dispatch_ns=None), dict(dispatch_ns=plan["native_decision"]-1)):
            with self.assertRaises(ValueError):
                joint_lookups([dict(plan, **invalid)], frames)

    def test_native_and_pose_can_finish_in_either_order_but_both_precede_dispatch(self):
        frames = self.inputs(self.receipt + "snapshot,15,90210000,90290000,600,0,0,0\n" + self.sent)
        plan = dict(joint_snapshot=True, active_offered=True, reactive_release=True,
                    latest_loc_frame=15, provider=90210000, native_metric_ack=[8, 500, True, 90200000],
                    original_pose=[1, 2, 15, 600], slot=90210000, received=90291000,
                    request_before_pose_ns=[90292000, 90295000], classical_input_ns=90294000,
                    classical_ready=90350000, native_decision=90360000, observed=90401000,
                    active_reference=[1, 15, 90000000, 90210000, 170210000, 90360000],
                    active_pose_ordered=True, active_pose_frame=15, dispatch_ns=90410000)
        result = joint_lookups([plan], frames)["concurrent"]
        self.assertEqual(result["overlapping"], 1)
        self.assertEqual(result["advanced_at_dispatch"], 0)
        self.assertEqual(result["overlap_ms"]["max"], .05)
        self.assertEqual(result["decision_to_later_pose_end_ms"]["max"], .04)
        for wrong in (dict(joint_snapshot=False), dict(reactive_release=False),
                      dict(request_before_pose_ns=None), dict(classical_input_ns=90291999),
                      dict(request_before_pose_ns=[90292000,90300001]), dict(active_pose_frame=16),
                      dict(dispatch_ns=90399999), dict(observed=90399999), dict(classical_ready=90360001)):
            with self.assertRaises(ValueError):
                joint_lookups([dict(plan, **wrong)], frames)
        plan.update(classical_input_ns=90401000, classical_ready=90402000, native_decision=90403000,
                    observed=90404000)
        plan["active_reference"][5] = plan["native_decision"]
        self.assertEqual(joint_lookups([plan], frames)["concurrent"]["overlapping"], 0)

    def test_concurrent_reader_advances_without_reanchoring_classical_plan(self):
        records = (self.receipt + "snapshot,15,90210000,90290000,600,0,0,0\n" + self.sent +
                   "receipt,16,97001000,97001000,97000000,0,0,0\n"
                   "sent,16,97005000,97100000,97000000,97000000,60000000,97000000\n")
        frames = self.inputs(records)
        plan = dict(joint_snapshot=True, reactive_release=True, active_offered=True,
                    latest_loc_frame=15, provider=90210000, native_metric_ack=[8, 500, True, 90200000],
                    original_pose=[1, 2, 15, 600], slot=90210000, received=90291000,
                    request_before_pose_ns=[90292000, 90295000], classical_input_ns=90310000,
                    classical_ready=98000000, native_decision=98100000, observed=98200000,
                    active_reference=[1, 15, 90000000, 90210000, 99000000, 98100000],
                    active_pose_ordered=True, active_pose_frame=16, dispatch_ns=98300000)
        audit = joint_lookups([plan], frames)
        self.assertEqual(audit["concurrent"]["advanced_at_dispatch"], 1)
        self.assertEqual(audit["lookup_to_decision_ms"]["max"], 7.89)
        for edits in (dict(active_pose_frame=15), dict(active_pose_frame=17),
                      dict(active_pose_ordered=False), dict(dispatch_ns=99000000),
                      dict(latest_loc_frame=16)):
            with self.assertRaises(ValueError):
                joint_lookups([dict(plan, **edits)], frames)
        with self.assertRaises(ValueError):
            joint_lookups([dict(plan, active_pose_frame=17)], self.inputs(records.replace(",16,", ",17,")))
        for invalid in (records.replace("97100000", "98400000"),
                        records.replace("97000000", "90000000")):
            with self.assertRaises(ValueError):
                joint_lookups([plan], self.inputs(invalid))

    def test_m136f_active_root_uses_observation_time_not_later_event_logging(self):
        slot = 873560074338370
        root = 873560077925479
        observed = dict(ns=873560077956329, epoch=1, role=7, event="carla-controller-late-root",
                        value=slot, deadline=root)
        issued = dict(ns=873560077956873, epoch=1, role=7, event="carla-ai-request",
                      value=root, deadline=873560103760822)
        result = active_observations([observed, issued], 1)
        self.assertEqual(result["minimum_remaining_ns"], 912891)
        for stream in ([issued], [dict(observed, value=root-4500001), issued],
                       [observed, issued, observed, issued], [observed, dict(issued, epoch=2)]):
            with self.assertRaises(ValueError):
                active_observations(stream, 1)
