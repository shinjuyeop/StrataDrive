import io
import json
import os
from contextlib import ExitStack
import tempfile
import time
import unittest
from unittest.mock import patch

from audit_learned_worker import preparation_timing, reader_distribution, release_path, submission_path, worker_timing
from live_planning import PreparationTiming, reader_scheduler, scheduler_wait
from nx_metric_shadow import NativeMetricShadow
from replay_learned_handover import MS


class ReleasePathTest(unittest.TestCase):
    def test_separate_release_and_consumer_clocks(self):
        first = dict(slot=10*MS, provider=11*MS, tap_release_ns=[12*MS, 13*MS],
                     received=14*MS, native_submit_ns=15*MS)
        second = dict(slot=20*MS, provider=21*MS, tap_release_ns=[22*MS, 24*MS],
                      received=25*MS, native_submit_ns=26*MS,
                      pose=[1, 5, 170, 19*MS],
                      pose_deferral=dict(expected_slot_ns=20*MS, start_ns=21*MS, frame=170))
        observed = release_path([first, second])
        self.assertEqual(observed["tap_release_ms"]["to_planner"]["max"], 2)
        self.assertEqual(observed["deferred_pose_ms"]["max"], 3)
        for item in ({}, dict(second, slot=21*MS), dict(second, pose=[1, 5, 169, 18*MS]),
                     dict(second, tap_release_ns=[19*MS, 24*MS]),
                     dict(second, pose_deferral=dict(second["pose_deferral"], start_ns=19*MS))):
            with self.assertRaises(ValueError):
                release_path([first, item])


class WorkerTimingTest(unittest.TestCase):
    def test_reader_samples_bracket_native_and_cached_plan_lookups(self):
        with patch("nx_metric_shadow.subprocess.Popen") as process:
            metric = NativeMetricShadow("test")
            metric.samples[7] = (10*MS, (0., 0.))
            metric.last_pose = 7
            process.return_value.stdin = io.BytesIO()
            process.return_value.stdout = io.BytesIO(b'{"pose":null}\n' * 2)
            for source in ("native", "cached", "prefetched", "pair", "pose"):
                start = time.monotonic_ns()
                trace = PreparationTiming(None)
                trace.mark("joined")
                trace.mark("lookup")
                if source != "pair":
                    metric._prefetched = source == "prefetched"
                    if source == "pose":
                        metric._current_snapshot = None
                        metric._pose_plan_sent = start
                    metric.snapshot(reuse=True, trace=trace)
                for key in ("snapshot", "fixed", "projected"):
                    trace.mark(key)
                row = dict(preparation_timing=trace.finish(), latest_loc_frame=7,
                           received=start, native_submit_ns=time.monotonic_ns())
                if source == "pair":
                    row["pair_input_frame"] = 7
                result = preparation_timing(json.loads(json.dumps(row)))
                self.assertEqual(result["source"], source)
                self.assertNotIn("runqueue_ns", result)
                self.assertEqual("plan_read" in result["elapsed_ns"], source == "native")
                self.assertEqual(sum(result["elapsed_ns"].values())+result["outside_samples_ns"],
                                 row["native_submit_ns"]-start)
            self.assertEqual(process.return_value.stdin.getvalue(), b"PLAN 10000000\n")

    def test_schedstat_requires_explicit_opt_in_and_is_not_a_zero_wait(self):
        with ExitStack() as stack, patch.dict(os.environ, STRATADRIVE_M13_READER_SCHEDSTAT="0"), \
                patch("builtins.open") as probe:
            self.assertNotIn("runqueue_ns", PreparationTiming(reader_scheduler(stack)).finish())
            probe.assert_not_called()
            os.environ["STRATADRIVE_M13_READER_SCHEDSTAT"] = "1"
            self.assertIsNotNone(reader_scheduler(stack))
            probe.assert_called_once()
            probe.side_effect = OSError()
            self.assertIsNone(reader_scheduler(stack))

    def test_reader_wait_is_optional_and_uses_its_own_file_offset(self):
        for raw, expected in ((b"10 21 3\n", 21), (b"10 0 3\n", 0), (b"10 1", None),
                              (b"10 -1 3\n", None), (b"10 21 3", None)):
            with tempfile.TemporaryFile() as stream:
                stream.write(raw)
                stream.flush()
                self.assertEqual(scheduler_wait(stream), expected)
                self.assertEqual(stream.tell(), len(raw))
        with patch("live_planning.scheduler_wait", side_effect=[20, 19]):
            self.assertNotIn("runqueue_ns", PreparationTiming(None).finish())

    def test_reader_rejects_invalid_intervals_and_missing_stages(self):
        stages = ("begin", "sampled", "joined", "lookup", "lock", "locked", "plan_sent",
                  "plan_read", "snapshot", "fixed", "projected", "serialized", "end")
        samples = {key: (10*n, n) for n, key in enumerate(stages)}
        row = dict(received=0, native_submit_ns=125, preparation_timing=dict(samples=samples, runqueue_ns=110))
        result = preparation_timing(row)
        self.assertEqual((result["outside_samples_ns"], result["residual_ns"]), (5, -2))
        inputs = [dict(row, slot=0, learned_sequence=1, learned_status=11, classical_ready=130),
                  dict(row, slot=0, learned_sequence=2, learned_status=10, classical_ready=130, submitted_ns=131)]
        paths = submission_path(inputs, [], [])
        self.assertEqual(paths["reader"]["sources"], {"native": 2})
        self.assertEqual(paths["submitted_reader"]["by_source_ms"]["native"]["samples"], 1)
        self.assertEqual(paths["submitted_reader"]["stage_cpu_ms"]["plan_read"]["max"], 1e-6)
        self.assertEqual(reader_distribution([])["measured"], 0)
        with self.assertRaisesRegex(ValueError, "partial"):
            reader_distribution([dict(reader=result), {}])
        for key, value in (("plan_read", (59, 7)), ("fixed", (90, 6)), ("lookup", (True, 3)),
                           ("end", (126, 12))):
            with patch.dict(samples, {key: value}), self.assertRaises(ValueError):
                preparation_timing(row)
        with self.assertRaises(ValueError):
            preparation_timing(dict(row, pair_input_frame=7))
        del samples["plan_read"]
        with self.assertRaisesRegex(ValueError, "stages"):
            preparation_timing(row)

    def setUp(self):
        self.first = dict(slot=21*MS, pose=[1, 1, 7, 10*MS], pose_sources_ns=[10*MS]*3,
                          active_offered=True, learned_status=4, prior_offer_expiry_ns=60*MS,
                          force=[0, 0, 0, 60*MS], scene_expiry=70*MS, admission_ns=29*MS,
                          classical_ready=22*MS, release_return_ns=23*MS, native_decision=30*MS,
                          learned_sequence=1, active_reference=[0]*6+[40, 0], inference_wall_ns=0,
                          submitted_ns=23*MS, fixed_live_decision=True)
        self.timing = dict(started_ns=24*MS, finished_ns=31*MS, cpu_ns=4*MS,
                           voluntary_switches=0, involuntary_switches=2)
        self.late = dict(sequence=1, wall_ns=6*MS, enqueue_to_finish_ns=8*MS,
                         worker_timing=self.timing)
        self.second = dict(slot=31*MS, classical_ready=32*MS, native_decision=36*MS,
                           learned_status=4, release_return_ns=33*MS, active_offered=False,
                           learned_sequence=2, discarded_completion=self.late, inference_wall_ns=0)
        self.transition = dict(sequence=40, cause="timeout")

    def test_scheduler_wait_is_optional_and_signed_remainder_is_preserved(self):
        rows = [self.first, self.second]
        self.assertEqual(worker_timing(rows, [])["submitted"]["runqueue_ms"], {"samples": 0})
        self.timing["runqueue_ns"] = 3*MS+1000
        result = worker_timing(rows, [])["submitted"]
        self.assertEqual(result["runqueue_ms"]["p50"], 3.001)
        self.assertEqual(result["unaccounted_ms"]["max"], -.001)
        for value in (-1, True, .1):
            self.timing["runqueue_ns"] = value
            with self.assertRaisesRegex(ValueError, "scheduler delay"):
                worker_timing(rows, [])

    def test_overlapping_pair_needs_original_ack_and_latest_pose_at_dispatch(self):
        camera = [dict(frame=4, source_ns=8*MS, nx_metric_end_ns=20*MS, nx_metric_ns=MS),
                  dict(frame=8, source_ns=14*MS, nx_metric_end_ns=24*MS, nx_metric_ns=3*MS)]
        ack = [4, 8*MS, True, 20*MS]
        scene = [1, 1, 4, 8*MS]
        row = dict(self.first, pair_input_frame=7, native_metric_ack=ack, raw_scene=scene, scene=scene,
                   received=21*MS, native_submit_ns=22*MS, original_pose=self.first["pose"],
                   latest_loc_frame=7, dispatch_check=[30*MS, ack])
        recovery = dict(self.second, received=31*MS, native_submit_ns=32*MS, learned_status=10)
        event = dict(learned_sequence=2, cause="recovery")
        result = submission_path([row, recovery], [event], camera)
        self.assertEqual(result["pair_inputs"], 1)
        self.assertEqual(event["preceding_interruption"]["metric_overlap"], 8)
        self.assertIsNone(event["preparation"]["metric_overlap"])
        event.pop("preceding_interruption")
        submission_path([row, dict(recovery, slot=30*MS)], [event], camera)
        self.assertNotIn("preceding_interruption", event)
        for change in (dict(pair_input_frame=6), dict(dispatch_check=None), dict(raw_scene=None),
                       dict(native_metric_ack=[4, 8*MS, False, 20*MS]), dict(native_submit_ns=20*MS)):
            with self.assertRaises(ValueError):
                submission_path([dict(row, **change)], [], camera)
        with self.assertRaises(ValueError):
            submission_path([row], [], camera[:1])
        # m1323c used the frozen snapshot while a newer scene was being computed.
        ordered = dict(row, latest_loc_frame=8, pair_input_frame=8, grid_successor=8)
        self.assertEqual(submission_path([ordered], [], camera)["pair_inputs"], 1)
        for changes in (dict(grid_successor=9), dict(latest_loc_frame=7), dict(dispatch_check=None),
                        dict(original_pose=[1, 1, 8, 11*MS]), dict(pose_deferral={"frame": 8})):
            with self.assertRaises(ValueError):
                submission_path([dict(ordered, **changes)], [], camera)

    def test_discarded_uses_original_window_and_classical_sequence(self):
        result = worker_timing([self.first, self.second], [self.transition])
        item, = result["moving_transitions"]
        self.assertEqual(item["learned_sequence"], 1)
        self.assertEqual(item["outcome"], "elapsed_only_exceeds_window")
        self.assertEqual(item["queue_ns"], MS)
        self.assertEqual(item["remaining_ns"], 5*MS)
        self.assertEqual(result["moving_timeouts"]["with_involuntary"], 1)
        self.assertEqual(result["timeouts"]["measured"], 1)
        self.assertEqual(result["timeouts"]["total"], 2)
        self.timing["cpu_ns"] = 6*MS
        self.assertEqual(worker_timing([self.first, self.second], [])["submitted"]["outcomes"],
                         {"cpu_exceeds_window": 1})

    def test_missing_and_late_start_are_distinct(self):
        self.assertEqual(worker_timing([self.first], [])["submitted"]["measured"], 0)
        self.timing.update(started_ns=29*MS, cpu_ns=2*MS)
        self.late.update(wall_ns=2*MS)
        self.assertEqual(worker_timing([self.first, self.second], [])["submitted"]["outcomes"],
                         {"late_start": 1})

    def test_camera_group_uses_start_in_half_open_nx_interval(self):
        pair = dict(nx_begin_ns=24*MS, rx_to_pair_ns=2*MS)
        for start, expected in ((24*MS, 1), (22*MS, 0), (25*MS, 0)):
            result = worker_timing([self.first, self.second], [], [dict(pair, nx_begin_ns=start)])
            self.assertEqual(result["started_during_restore"]["total"], expected)
            self.assertEqual(result["started_outside_restore"]["total"], 1-expected)
        with self.assertRaisesRegex(ValueError, "camera interval"):
            worker_timing([self.first, self.second], [], [pair, pair])

    def test_unsubmitted_timeout_requires_proven_overlap_for_attribution(self):
        other = dict(self.second, slot=41*MS, classical_ready=42*MS, release_return_ns=43*MS,
                     native_decision=44*MS, learned_sequence=3)
        del self.second["discarded_completion"]
        self.timing.update(finished_ns=34*MS)
        self.late.update(enqueue_to_finish_ns=11*MS)
        result = worker_timing([self.first, self.second, other], [])
        self.assertEqual(result["timeouts"]["outcomes"]["prior_still_running"], 1)
        with self.assertRaisesRegex(ValueError, "after collection"):
            worker_timing([self.first, dict(self.second, discarded_completion=self.late)], [])
        with self.assertRaisesRegex(ValueError, "overlapping"):
            worker_timing([self.first, dict(self.second, submitted_ns=33*MS, pose=self.first["pose"],
                          pose_sources_ns=[30*MS]*3, force=self.first["force"], scene_expiry=70*MS,
                          prior_offer_expiry_ns=0), other], [])

    def test_direct_result_must_be_visible_and_on_time_to_be_accepted(self):
        self.timing.update(finished_ns=29*MS)
        row = dict(self.first, worker_timing=self.timing, learned_status=10, inference_wall_ns=4*MS)
        self.assertEqual(worker_timing([row], [dict(self.transition, cause="recovery")])
                         ["moving_timeouts"]["total"], 0)
        self.timing.update(finished_ns=29*MS+1)
        with self.assertRaisesRegex(ValueError, "after admission"):
            worker_timing([row], [])
        with self.assertRaisesRegex(ValueError, "late worker accepted"):
            worker_timing([dict(row, admission_ns=30*MS)], [])

    def test_injected_timeout_cannot_be_charged_to_worker(self):
        injected = dict(self.first, moving_timeout=True, learned_sequence=2, slot=31*MS,
                        classical_ready=32*MS, release_return_ns=32*MS, native_decision=33*MS,
                        active_reference=[0]*6+[41, 0])
        del injected["submitted_ns"]
        event = dict(sequence=41, cause="injected_timeout")
        result = worker_timing([self.first, injected], [event])
        self.assertEqual(result["moving_transitions"][0]["outcome"], "injected")
        self.assertEqual(result["moving_timeouts"]["total"], 0)
        self.assertEqual(result["submitted"]["outcomes"], {"unmeasured": 1})
        with self.assertRaisesRegex(ValueError, "without submission"):
            worker_timing([self.first, dict(injected, worker_timing=self.timing)], [event])

    def test_older_log_is_not_zero_cost_work(self):
        del self.first["submitted_ns"]
        with self.assertRaisesRegex(ValueError, "missing worker submission"):
            worker_timing([self.first], [])

    def test_reject_bad_identity_order_and_counters(self):
        with self.assertRaisesRegex(ValueError, "unmatched physical"):
            worker_timing([self.first], [dict(self.transition, sequence=1)])
        with self.assertRaisesRegex(ValueError, "duplicate worker"):
            worker_timing([dict(self.first, worker_timing=self.timing), self.second], [])
        for change in (dict(started_ns=22*MS), dict(finished_ns=32*MS), dict(cpu_ns=-1),
                       dict(involuntary_switches=1.5)):
            late = dict(self.late, worker_timing=dict(self.timing, **change))
            with self.assertRaises(ValueError):
                worker_timing([self.first, dict(self.second, discarded_completion=late)], [])
        for change in (dict(submitted_ns=21*MS), dict(submitted_ns=29*MS), dict(moving_timeout=True)):
            with self.assertRaises(ValueError):
                worker_timing([dict(self.first, **change), self.second], [])
