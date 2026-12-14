from pathlib import Path
import tempfile
import unittest

from audit_active_plan import verify_history
from replay_learned_handover import central_requests, grid, imu_timing, MS


class LearnedHandoverTest(unittest.TestCase):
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
            self.assertEqual(timing["next_both_minus_slot_ms"]["p50"], 3)
            self.assertEqual(timing["wait_left_after_classical_ms"]["p50"], 4)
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
