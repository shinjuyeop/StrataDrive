from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
import select
import socket
import threading
import time
import unittest
from unittest.mock import patch

from nx_metric_shadow import DEPTH_BYTES, DEPTH_STAMP, NativeMetricShadow

from live_planning import (joint_release, same_join, submit_with_pose, joined_at_release, read_tap, FRAME, RELEASE, LEARNED_RELEASE, LivePlanning, PendingPoses, admitted_snapshot, covers_classical_slot, force_input, pose_covers_decision,
                           fixed_snapshot, project, project_live_pose, retry_timeout, validate_dispatch, verify_dispatch,
                           CLASSICAL_INTERVAL_NS, WALL_CLOCK, PlannerReplies, TapInbox, planner_prefix,
                           due_release_window, late_grid_pose, ordered_grid_pose)


class PlannerReplyTest(unittest.TestCase):
    def test_only_due_release_with_no_new_plant_frame_can_precede_udp(self):
        prior = (2, 3, 50_000_000)
        frames = {12: (49, "run", 3, 3, 8, 50)}
        self.assertEqual(due_release_window(prior, frames, 12, 60_000_000), (60_000_000, 10_000_000))
        self.assertEqual(due_release_window(prior, frames, 12, 69_999_999), (60_000_000, 1))
        for stamp in (59_999_999, 70_000_000):
            self.assertIsNone(due_release_window(prior, frames, 12, stamp))
        for old in (None, (2, 4, 50_000_000)):
            self.assertIsNone(due_release_window(old, frames, 12, 60_000_000))
        frames[13] = (51, "run", 3, 3, 8, 52)
        self.assertIsNone(due_release_window(prior, frames, 12, 60_000_000))

    def test_receipt_during_native_lookup_keeps_ingress_but_cannot_cross_release(self):
        tx, rx = socket.socketpair(type=socket.SOCK_DGRAM)
        with tx, rx:
            inbox = TapInbox(rx)
            try:
                frames, log = OrderedDict(), []
                tx.send(FRAME.pack(1, 7, 7, 41, 90, 120, b"r"*36))
                self.assertTrue(select.select([inbox], [], [], 2)[0])
                slot = time.monotonic_ns()
                tx.send(LEARNED_RELEASE.pack(2, 7, slot, 0, 0, 0, 0, 0, 0., 0., 0., 0., 1, 4302, slot+40))
                tx.send(FRAME.pack(1, 7, 7, 41, 91, 130, b"r"*36))
                release = None
                while not release:
                    self.assertTrue(select.select([inbox], [], [], 2)[0])
                    _, release = read_tap(inbox, frames, log.append, batch=False, through_release=True)
                self.assertEqual(list(frames), [90])
                self.assertLessEqual(slot, inbox.release_times[0])
                self.assertLessEqual(*inbox.release_times)
                self.assertLessEqual(frames[90][5], release[2])
                self.assertEqual(log[1][0:3], ("tap_dequeue", 90, frames[90][5]))
                self.assertGreaterEqual(log[1][3], slot)
                self.assertTrue(select.select([inbox], [], [], 2)[0])
                read_tap(inbox, frames, log.append, batch=False, through_release=True)
                self.assertGreater(frames[91][5], slot)
                self.assertFalse(joined_at_release(release, frames, 91))
            finally:
                inbox.close()

    def test_tap_rejects_malformed_packet_and_propagates_worker_failure(self):
        tx, rx = socket.socketpair(type=socket.SOCK_DGRAM)
        with tx, rx:
            inbox = TapInbox(rx)
            tx.send(b"bad")
            self.assertTrue(select.select([inbox], [], [], 2)[0])
            with self.assertRaises(RuntimeError):
                inbox.receive()
            with self.assertRaises(RuntimeError):
                inbox.close()

    def test_split_inference_is_opt_in_and_requires_two_available_cpus(self):
        self.assertEqual(planner_prefix(None, None, {2}), [])
        self.assertEqual(planner_prefix("2", None, {2}), ["taskset", "-c", "2"])
        self.assertEqual(planner_prefix("2", "3", {2, 3}), ["taskset", "-c", "2,3"])
        for cpu, worker in ((None, "3"), ("2", "2"), ("2", "02"), ("2", "4"),
                            ("4", "3"), ("2", ""), ("2", "-1"), ("2", "2,3")):
            with self.assertRaises(ValueError):
                planner_prefix(cpu, worker, {2, 3})

    def test_learned_drain_stops_at_first_release_and_keeps_every_receipt(self):
        tx, rx = socket.socketpair(type=socket.SOCK_DGRAM)
        with tx, rx:
            frames = OrderedDict()
            for n in (27, 29):
                for f in (n-1, n):
                    tx.send(FRAME.pack(1, 7, 7, 41, f, 120+f, b"r"*36))
                tx.send(LEARNED_RELEASE.pack(2, 7, n, 0, 0, 0, 0, 0, 0., 0., 0., 0., 1, 4302, n+40))
            for n in (27, 29):
                epoch, release = read_tap(rx, frames, None, batch=False, through_release=True)
                self.assertEqual((epoch, release[2]), (7, n))
                self.assertEqual(list(frames), list(range(26, n+1)))
            self.assertEqual(read_tap(rx, frames, None, batch=False, through_release=True), (None, None))

    def test_udp_deferral_needs_the_latest_eligible_pose_in_this_epoch(self):
        frames = {7: (10, "r", 1, 1, 1, 15), 8: (20, "r", 1, 1, 1, 25)}
        self.assertTrue(joined_at_release((2, 1, 24), frames, 7))
        self.assertFalse(joined_at_release((2, 1, 24), frames, 8))
        self.assertFalse(joined_at_release((2, 1, 25), frames, 7))
        self.assertFalse(joined_at_release((2, 2, 25), frames, 8))
        self.assertFalse(joined_at_release((2, 1, 14), frames, 7))
        self.assertFalse(joined_at_release(None, frames, 7))

    def test_busy_planner_does_not_stop_receipts_or_admit_a_second_request(self):
        replies = PlannerReplies()
        waiting, finish = threading.Event(), threading.Event()
        self.addCleanup(replies.close)
        self.addCleanup(finish.set)

        def reply():
            waiting.set()
            self.assertTrue(finish.wait(2))

        replies.submit(reply)
        self.assertTrue(waiting.wait(1))
        replies.join(wait=False)
        tx, rx = socket.socketpair(type=socket.SOCK_DGRAM)
        with tx, rx:
            frames = OrderedDict()
            tx.send(FRAME.pack(1, 7, 7, 41, 27, 120, b"r"*36))
            self.assertEqual(read_tap(rx, frames, None, batch=False), (7, None))
            self.assertEqual(frames[27][:5], (120, "r"*36, 7, 7, 41))
        with self.assertRaisesRegex(RuntimeError, "overlapping"):
            replies.submit(reply)
        finish.set()
        replies.join()
        self.assertIsNone(replies.pending)

    def test_reply_errors_propagate_at_next_release_or_shutdown(self):
        def failed():
            raise ValueError("invalid dispatch")

        for closing in (False, True):
            replies = PlannerReplies()
            self.addCleanup(replies.close)
            replies.submit(failed)
            with self.assertRaisesRegex(ValueError, "invalid dispatch"):
                (replies.close if closing else replies.join)()


class WallPlanInputs(unittest.TestCase):
    def setUp(self):
        self.packet = (2, 1, 1000, 1001, 900, 900, 1500, 1, 100.0, 200.0, 0.0, 10.0)
        self.owner = ("session-run", 1, 91, 92, 93, 94, 95, 0.0, 0.4)
        pose = dict(stamp=[1, 95, 12, 200], sources=[200, 200, 200])
        scene = dict(
            stamp=pose["stamp"],
            pair=[91, 92, 93, 94],
            times=[200, 400, 44, 45],
            tracks=[],
        )
        self.snapshot = (
            dict(release_ns=200, scene=scene, pose=pose, capture_pose=pose),
            {12: (200, (0.1, 0.2))},
            self.owner,
        )
        self.frames = {12: (900, "session-run", 1, 1, 92, 920)}
        self.ack = (12, 200, True, 990)

    def test_only_a_validated_pair_can_share_the_frozen_plan_during_ingest(self):
        meta = dict(zip(("run", "session", "episode", "ego", "rgb_sensor", "depth_sensor",
                         "clock", "yaw", "lever"), self.owner))
        meta.update(poses=[(12, 200, (.1, .2), None, 0.)], callback=203, frame=13,
                    source_ns=210, host_barrier=400, state_source=211, acquired=201)
        result = dict(frame=13, source_ns=210, detections=[], model_sha256="x")
        self.snapshot[0]["pose"]["status"] = 1
        for case in ("pair", "miss", "advance", "owner", "stale", "error"):
            with self.subTest(case=case), patch("nx_metric_shadow.subprocess.Popen") as process:
                metric = NativeMetricShadow("test")
                process.return_value.stdin = BytesIO()
                metric.push(meta)
                metric._current_snapshot = self.snapshot
                seen = []

                def reply():
                    seen.append(metric.pair_input(12, self.ack, 1000))
                    for ack in (None, (12, 200, False, 990), (12, 200, True, 1001), (11, 200, True, 990)):
                        self.assertIsNone(metric.pair_input(12, ack, 1000))
                    self.assertIsNone(metric.pair_input(13, self.ack, 1000))
                    return b"" if case == "error" else b"{}"

                process.return_value.stdout.readline.side_effect = reply
                data, exposure = dict(meta), dict(result)
                if case == "miss":
                    data["acquired"] = None
                if case == "advance":
                    data["poses"] = [(13, 210, (.1, .2), None, 0.)]
                if case == "stale":
                    data["frame"] = exposure["frame"] = 12
                if case == "owner":
                    with self.assertRaisesRegex(ValueError, "owner changed"):
                        metric.ingest(dict(data, ego=100), exposure, b"", overlapping=True)
                    self.assertFalse(seen)
                elif case == "error":
                    with self.assertRaisesRegex(RuntimeError, "missing native"):
                        metric.ingest(data, exposure, b"", overlapping=True)
                else:
                    metric.ingest(data, exposure, b"", overlapping=True)
                    self.assertEqual(seen, [self.snapshot if case == "pair" else None])
                self.assertIsNone(metric.pair_input(12, self.ack, 1000))
                self.assertIsNone(metric._current_snapshot)

    def test_plan_prefetch_consumes_both_replies_and_preserves_source_time(self):
        meta = dict(zip(("run", "session", "episode", "ego", "rgb_sensor", "depth_sensor",
                         "clock", "yaw", "lever"), self.owner))
        meta.update(poses=[(12, 200, (.1, .2), None, 0.)], callback=203, frame=13,
                    source_ns=210, host_barrier=400, state_source=211, acquired=201)
        result = dict(frame=13, source_ns=210, detections=[], model_sha256="x")
        for case in ("accepted", "rejected", "missing", "miss", "offline"):
            with self.subTest(case=case), patch("nx_metric_shadow.subprocess.Popen") as process:
                metric = NativeMetricShadow("test", prefetch_plan=True)
                proc = process.return_value
                proc.stdin = BytesIO()
                verdict = b'{"accepted":false}\n' if case == "rejected" else b'{"accepted":true}\n'
                prefetched = case in ("accepted", "rejected")
                replies = verdict + (b'{"id":1}\n' if prefetched else b'')
                proc.stdout = BytesIO(replies if case == "missing" else replies + b'{"id":2}\n')
                if case == "missing":
                    with self.assertRaisesRegex(RuntimeError, "missing native NX PLAN"):
                        metric.ingest(meta, result, b"pixels", overlapping=True)
                    self.assertIsNone(metric._current_snapshot)
                    continue
                data = dict(meta, acquired=None) if case == "miss" else meta
                metric.ingest(data, result, b"pixels", overlapping=case != "offline")
                self.assertEqual(proc.stdin.getvalue().endswith(b"pixels\nPLAN 200\n"), prefetched)
                self.assertEqual(proc.stdout.tell(), len(replies))
                if case == "accepted":
                    snap = metric.snapshot(reuse=True)
                    self.assertEqual(snap, ({"id": 1}, {12: (200, (.1, .2))}, self.owner))
                    self.assertEqual(proc.stdin.getvalue().count(b"PLAN "), 1)
                    metric.push(meta, overlapping=True)
                self.assertIsNone(metric._current_snapshot)
                self.assertEqual(metric.snapshot(reuse=True)[0]["id"], 2)

    def pose_meta(self):
        meta = dict(zip(("run", "session", "episode", "ego", "rgb_sensor", "depth_sensor",
                         "clock", "yaw", "lever"), self.owner))
        return dict(meta, poses=[(12, 200, (.1, .2), None, 0.)], callback=203, frame=13,
                    source_ns=210, host_barrier=400, state_source=211, acquired=201)

    @unittest.skipUnless(hasattr(os, "memfd_create"), "Linux memfd")
    def test_shared_depth_publishes_one_complete_stamped_image_per_verdict(self):
        with patch("nx_metric_shadow.subprocess.Popen") as process:
            metric = NativeMetricShadow("test", shared_depth=True, prefetch_plan=True)
            proc = process.return_value
            proc.stdin = BytesIO()
            proc.wait.return_value = 0
            meta = self.pose_meta()
            result = dict(frame=13, source_ns=210, detections=[], model_sha256="x")
            observed = []

            def reply():
                observed.append((DEPTH_STAMP.unpack_from(metric._depth), metric._depth[DEPTH_STAMP.size:]))
                return b'{"accepted":true,"scene":null}\n'

            proc.stdout.readline.side_effect = reply
            try:
                with self.assertRaisesRegex(ValueError, "depth size"):
                    metric.ingest(meta, result, b"x", overlapping=True)
                self.assertNotIn(b"PAIR ", proc.stdin.getvalue())
                for n in (13, 14):
                    meta["frame"] = result["frame"] = n
                    meta["source_ns"] = result["source_ns"] = 80 + 10*n
                    pixels = bytes([n]) * DEPTH_BYTES
                    metric.ingest(meta, result, pixels, overlapping=True)
                    self.assertEqual(observed, [((int(meta["session"]), meta["clock"], n, meta["source_ns"]),
                                                 pixels)] * 2)
                    observed.clear()
                self.assertEqual(proc.stdin.getvalue().count(b"PAIR "), 2)
                self.assertLess(len(proc.stdin.getvalue()), 1024)
            finally:
                metric.close()
            self.assertTrue(metric._depth.closed)

    def test_loc_query_uses_one_flush_and_defers_the_read_until_after_receipts(self):
        for enabled, overlap, request in ((True, True, True), (True, True, False),
                                          (False, True, True), (True, False, True)):
            with self.subTest(enabled=enabled, overlap=overlap, request=request), \
                    patch("nx_metric_shadow.subprocess.Popen") as process:
                metric = NativeMetricShadow("test", prefetch_plan=enabled)
                proc = process.return_value
                proc.stdout = BytesIO(b'{"id":1}\n')
                metric.push(self.pose_meta(), overlapping=overlap, request_plan=request)
                queued = enabled and overlap and request
                self.assertEqual(proc.stdout.tell(), 0)
                proc.stdin.flush.assert_called_once()
                writes = [c.args[0] for c in proc.stdin.write.call_args_list]
                self.assertEqual(writes[-1] == b"PLAN 200\n", queued)
                self.assertTrue(writes[1].startswith(b"LOC "))
                query = []
                snap = metric.snapshot(pose_query=query)
                self.assertEqual(snap, ({"id": 1}, {12: (200, (.1, .2))}, self.owner))
                self.assertIs(metric.snapshot(reuse=True), snap)
                self.assertEqual(len(query), int(queued))
                if queued:
                    self.assertEqual(query[0][:2], (12, 200))
                    self.assertEqual(query[0][3], "loc_plan")
                self.assertEqual(proc.stdin.flush.call_count, 1 if queued else 2)

    def test_intervening_pose_pair_or_miss_cannot_relabel_a_pending_reply(self):
        for change in ("duplicate", "gap", "advance", "pair", "miss"):
            with self.subTest(change=change), patch("nx_metric_shadow.subprocess.Popen") as process:
                metric = NativeMetricShadow("test", prefetch_plan=True)
                proc = process.return_value
                proc.stdin = BytesIO()
                camera = change in ("pair", "miss")
                verdict = b'{"accepted":true}\n' if camera else b''
                proc.stdout = BytesIO(b'{"id":1}\n' + verdict + b'{"id":2}\n')
                meta = self.pose_meta()
                metric.push(meta, overlapping=True, request_plan=True)
                if camera:
                    if change == "miss":
                        meta["acquired"] = None
                    result = dict(frame=13, source_ns=210, detections=[], model_sha256="x")
                    self.assertEqual(metric.ingest(meta, result, b"pixels", overlapping=True),
                                     {"accepted": True})
                else:
                    if change != "duplicate":
                        meta["poses"] = [(14 if change == "gap" else 13, 210, None, None, 0.)]
                    metric.push(meta, overlapping=True, request_plan=True)
                self.assertEqual(proc.stdin.getvalue().count(b"PLAN "), 1 + (change in ("pair", "advance")))
                snap = metric.snapshot(reuse=True)
                self.assertEqual(snap[0]["id"], 2)
                self.assertEqual(max(snap[1]), 13 if change == "advance" else 12)
                self.assertEqual(proc.stdout.read(), b"")

    def test_pending_loc_is_delivered_while_the_next_pair_owns_the_pipe(self):
        meta = self.pose_meta()
        result = dict(frame=13, source_ns=210, detections=[], model_sha256="x")
        self.snapshot[0]["pose"]["status"] = 1
        for accepted in (True, False):
            with self.subTest(accepted=accepted), patch("nx_metric_shadow.subprocess.Popen") as process, \
                    ThreadPoolExecutor(max_workers=2) as pool:
                metric = NativeMetricShadow("test", prefetch_plan=True)
                proc = process.return_value
                proc.stdin = BytesIO()
                started, finish = threading.Event(), threading.Event()
                lines = iter((self.snapshot[0], dict(accepted=accepted), dict(id=2), dict(id=3)))

                def reply():
                    line = next(lines)
                    if "accepted" in line:
                        started.set()
                        self.assertTrue(finish.wait(5))
                    return json.dumps(line).encode()

                proc.stdout.readline.side_effect = reply
                metric.push(meta, overlapping=True, request_plan=True)
                sent = metric._pose_plan_sent
                writer = pool.submit(metric.ingest, meta, result, b"pixels", overlapping=True)
                try:
                    self.assertTrue(started.wait(2))
                    query = []
                    snap = pool.submit(metric.snapshot, pose_query=query).result(timeout=2)
                    self.assertEqual(query, [(12, 200, sent, "loc_pair")])
                    self.assertEqual(snap, (dict(pose=self.snapshot[0]["pose"], scene=None),
                                            self.snapshot[1], self.owner))
                    self.assertIsNone(metric._pair_pose)
                    self.assertFalse(metric.still_current(snap))
                    self.assertEqual(project_live_pose(snap, self.frames, 1, 1000)["stamp"][3], 900)
                    self.assertIsNone(project_live_pose(snap, self.frames, 1, 919))
                    self.assertEqual(metric.pair_input(12, self.ack, 1000), self.snapshot)
                    self.assertIsNone(metric.pair_input(12, self.ack, 989))
                    self.assertEqual(proc.stdout.readline.call_count, 2)
                finally:
                    finish.set()
                self.assertEqual(writer.result(timeout=2), dict(accepted=accepted))
                self.assertIsNone(metric.pair_input(12, self.ack, 1000))
                self.assertEqual(metric.snapshot(reuse=True)[0], dict(id=2 if accepted else 3))

    def test_pending_loc_handoff_requires_same_pose_owner_and_newer_pair(self):
        for case in ("miss", "advance", "owner", "stale", "bad_stamp", "invalid", "error"):
            with self.subTest(case=case), patch("nx_metric_shadow.subprocess.Popen") as process:
                metric = NativeMetricShadow("test", prefetch_plan=True)
                meta = self.pose_meta()
                metric.push(meta, overlapping=True, request_plan=True)
                pose = dict(self.snapshot[0]["pose"], status=0 if case == "invalid" else 1)
                if case == "bad_stamp":
                    pose["stamp"] = [1, 95, 12, 199]
                if case == "miss":
                    meta["acquired"] = None
                if case == "advance":
                    meta["poses"] = [(13, 210, (.1, .2), None, 0.)]
                if case == "owner":
                    meta["ego"] += 1
                if case == "stale":
                    meta["source_ns"] = 200
                result = dict(frame=13, source_ns=meta["source_ns"], detections=[], model_sha256="x")
                lines = iter((json.dumps(dict(self.snapshot[0], pose=pose)).encode(), b'{}', b'{}'))

                def reply():
                    if case != "error":
                        self.assertIsNone(metric._pair_pose)
                        self.assertIsNone(metric._pair_input)
                    return b'' if case == "error" and metric._pair_pose else next(lines)

                process.return_value.stdout.readline.side_effect = reply
                if case in ("owner", "error"):
                    with self.assertRaises(ValueError if case == "owner" else RuntimeError):
                        metric.ingest(meta, result, b"", overlapping=True)
                else:
                    metric.ingest(meta, result, b"", overlapping=True)
                self.assertIsNone(metric._pair_pose)
                self.assertIsNone(metric._pair_input)
                self.assertIsNone(metric._current_snapshot)
                self.assertFalse(metric._pose_gate.locked())

    def test_missing_or_malformed_loc_reply_fails_before_the_next_write_or_close(self):
        for reply, error in ((b"", RuntimeError), (b"bad\n", ValueError)):
            for closing in (True, False):
                with self.subTest(reply=reply, closing=closing), patch("nx_metric_shadow.subprocess.Popen") as process:
                    metric = NativeMetricShadow("test", prefetch_plan=True)
                    proc = process.return_value
                    proc.stdout = BytesIO(reply)
                    proc.wait.return_value = 0
                    metric.push(self.pose_meta(), overlapping=True, request_plan=True)
                    with self.assertRaises(error):
                        if closing:
                            metric.close()
                        else:
                            metric.push(self.pose_meta(), overlapping=True)
                    self.assertEqual(proc.stdout.closed, closing)
                    proc.stdin.flush.assert_called_once()
                    self.assertIsNone(metric._current_snapshot)

    def test_m136e_joint_lookup_must_include_localization_time_in_the_deadline(self):
        source, ready = 871891012911907, 871891022273317
        last = 871890971090630
        ack = (23976, 239392864918, True, 871891016455110)
        frames = {23985: (source, "r", 1, 1, 1, 871891020771683)}
        # Only the sensor, ACK, and lookup times come from this trace. Force
        # packets for rejected attempts were not captured.
        packet = (2, 1, ready-2, ready-1, 1, ready-5, ready+25_000_000, 1, 100., 200., 0., 10.)
        release = joint_release(ready, last, 23985, frames, ack, packet)
        pose = dict(stamp=[1, WALL_CLOCK, 23985, source], sources=[source]*3)
        self.assertTrue(pose_covers_decision(pose, release[0]))
        self.assertEqual(release[0]+10_000_000, 871891032273317)
        self.assertFalse(pose_covers_decision(pose, 871891026471164))
        for t, previous, frame, scene in [
                (ready, ready-29_999_999, 23985, ack), (ready, last, 23986, ack),
                (ready, last, 23985, (*ack[:3], ready+1)),
                (ready, last, 23985, None), (ready-2, last, 23985, ack)]:
            self.assertIsNone(joint_release(t, previous, frame, frames, scene, packet))

    def test_push_invalidates_snapshot_even_for_an_overlapping_frame(self):
        from types import SimpleNamespace

        proc = SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(b'{}\n'))
        with patch("nx_metric_shadow.subprocess.Popen", return_value=proc):
            metric = NativeMetricShadow("unused")
        meta = dict(zip(("run","session","episode","ego","rgb_sensor","depth_sensor","clock","yaw","lever"),
                        self.owner))
        meta.update(poses=[(12, 200, (0., 0.), None, 0.)], callback=201)
        metric.push(meta)
        snap = metric.snapshot()
        self.assertIs(metric.snapshot(reuse=True), snap)
        release = (200, self.ack, self.packet, 12)
        self.assertTrue(same_join(metric, snap, release, self.ack, self.packet))
        self.assertFalse(same_join(metric, snap, release, None, self.packet))
        self.assertFalse(same_join(metric, snap, (*release[:3], 11), self.ack, self.packet))
        self.assertFalse(same_join(metric, snap, release, self.ack, self.packet[:-1]))
        # A concurrent update must not stall an independently ready pose.
        held, resume = threading.Event(), threading.Event()
        def writer():
            with metric.lock:
                held.set()
                resume.wait(2)
        thread = threading.Thread(target=writer)
        thread.start()
        try:
            self.assertTrue(held.wait(1))
            self.assertFalse(same_join(metric, snap, release, self.ack, self.packet))
        finally:
            resume.set()
            thread.join()
        metric.push(meta, overlapping=True)
        self.assertFalse(same_join(metric, snap, release, self.ack, self.packet))

    def test_native_request_is_flushed_before_pose_without_waiting_for_decision(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb", buffering=0) as source, os.fdopen(write, "w") as sink:
            os.set_blocking(read, False)
            seen = []
            def publish(pose):
                seen.append((pose, source.read()))
                return False  # Publication can fail independently.
            window = submit_with_pose(sink, "22516", self.snapshot[0]["pose"], publish)
            self.assertEqual(seen, [(self.snapshot[0]["pose"], b"22516\n")])
            self.assertLessEqual(window[0], window[1])
            self.assertTrue(os.get_blocking(write))
            self.assertIsNone(source.read())

    def test_backpressure_and_oversize_send_pose_first_without_partial_native_request(self):
        for full in (True, False):
            read, write = os.pipe()
            with os.fdopen(read, "rb", buffering=0) as source, os.fdopen(write, "w") as sink:
                amount = 0
                if full:
                    os.set_blocking(write, False)
                    try:
                        while True:
                            amount += os.write(write, b"x" * select.PIPE_BUF)
                    except BlockingIOError:
                        os.set_blocking(write, True)
                request = "22516" if full else "y" * select.PIPE_BUF
                def drain(pose):
                    self.assertTrue(os.get_blocking(write))
                    os.set_blocking(read, False)
                    self.assertEqual(source.read() or b"", b"x" * amount)
                self.assertIsNone(submit_with_pose(sink, request, {}, drain))
                self.assertEqual(source.read(), (request+"\n").encode())

    def test_controller_observation_preserves_original_force_packet(self):
        tx, rx = socket.socketpair(type=socket.SOCK_DGRAM)
        with tx, rx:
            expected = (*self.packet, 501, 4302, 1400)
            tx.send(LEARNED_RELEASE.pack(*expected))
            _, packet = read_tap(rx, OrderedDict(), None, batch=False)
            self.assertEqual(packet, expected)
            self.assertEqual(force_input(packet[:12], 1, 1000), force_input(self.packet, 1, 1000))

    def test_m136a_drain_queued_receipts_before_next_localization(self):
        tx, rx = socket.socketpair(type=socket.SOCK_DGRAM)
        frames, timing = OrderedDict(), []
        with tx, rx:
            tx.send(RELEASE.pack(*self.packet))
            for n, wall in [(5166, 868790232537958), (5167, 868790242592031), (5168, 868790252508910)]:
                tx.send(FRAME.pack(1, 1, 1, 92, n, wall, b"x"*36))
            withdrawn = (2, 1, 1010, 1011) + (0,) * 8
            tx.send(RELEASE.pack(*withdrawn))
            self.assertEqual(read_tap(rx, frames, timing.append, batch=True), (1, withdrawn))
            self.assertEqual(list(frames), [5166, 5167, 5168])
            self.assertEqual([row[4] for row in timing], [v[0] for v in frames.values()])
            self.assertIsNone(force_input(withdrawn, 1, 1011))
            self.assertEqual(read_tap(rx, frames, None, batch=True), (None, None))

    def test_tap_respects_work_bound_and_single_release_modes(self):
        tx, rx = socket.socketpair(type=socket.SOCK_DGRAM)
        frames = OrderedDict()
        with tx, rx:
            for n in range(10):
                tx.send(FRAME.pack(1, 1, 1, 92, n, n, b"x"*36))
            read_tap(rx, frames, None, batch=False)
            self.assertEqual(len(frames), 1)
            read_tap(rx, frames, None, batch=True)
            self.assertEqual(len(frames), 9)

    def test_native_sources_join_without_renewing_expiry(self):
        row, imu = project(self.snapshot, self.frames, self.ack, self.packet)
        self.assertEqual(row["pose"]["stamp"], [1, WALL_CLOCK, 12, 900])
        self.assertEqual(row["scene"]["times"], [900, 1100, 44, 45])
        self.assertEqual(imu[-1], 0.1)
        self.assertEqual(row["force"][2:4], [900, 1500])

    def test_m132c_decision_can_precede_the_diagnostic_payload(self):
        slot, decision = 823642193598671, 823642195804198
        pose, scene, force = 823642187998442, 823642077825731, 823642158035858
        data = dict(pose=dict(stamp=[1, WALL_CLOCK, 5028, pose]),
                    scene=dict(stamp=[1, WALL_CLOCK, 5017, scene], times=[0, scene+200_000_000]),
                    force=[1, force, force, 823642226780917])
        ref = [1, 5028, pose, slot, slot+80_000_000, decision, 1341, 0, scene, scene+200_000_000, force] + [0.] * 7
        msg = dict(dispatch=True, release_ns=slot, prepared_ns=823642195800198,
                   scheduled_ns=slot+10_000_000, decision_ns=decision, active_reference=ref)
        validate_dispatch(msg, slot, data)
        audit = dict(msg, replay_selection=[1, 1, 0])
        verify_dispatch(msg, audit)
        learned = dict(msg, active_reference=ref[:7] + [4302] + ref[8:])
        validate_dispatch(learned, slot, data, learned=True)
        verify_dispatch(learned, dict(learned, replay_selection=[2, 0, 5]))
        with self.assertRaises(ValueError):
            verify_dispatch(learned, dict(learned, replay_selection=[1, 0, 0]))
        for index in (0, 1, 2, 3, 4, 5, 7, 8, 9, 10):
            with self.subTest(index=index), self.assertRaises(ValueError):
                edited = ref.copy()
                edited[index] += 1
                validate_dispatch(dict(msg, active_reference=edited), slot, data)
        for wrong in (dict(replay_selection=[3]), dict(active_reference=ref[:-1] + [1.]),
                      dict(prepared_ns=decision + 1)):
            with self.assertRaises(ValueError):
                verify_dispatch(msg, dict(audit, **wrong))

    def test_force_missing_stale_future_expired_and_wrong_epoch(self):
        for index, value in (
            (4, 0),
            (7, 0),
            (8, float("nan")),
            (9, -1),
            (10, 11),
            (1, 2),
            (5, 1001),
            (6, 1000),
            (5, -80_000_000),
            (6, 100_000_000),
        ):
            packet = list(self.packet)
            packet[index] = value
            with self.subTest(index=index, value=value):
                self.assertIsNone(force_input(packet, 1, 1000))

    def test_scene_event_reuses_original_force_without_renewing_it(self):
        row, _ = project(self.snapshot, self.frames, self.ack, self.packet, release=1050)
        self.assertEqual(row["release_ns"], 1050)
        self.assertEqual(row["force"][2:4], [900, 1500])
        self.assertEqual(row["scene"]["times"][:2], [900, 1100])

    def test_pose_retries_only_on_matching_original_receipt(self):
        self.assertIsNone(project_live_pose(self.snapshot, {}, 1, 915))
        self.assertIsNone(project_live_pose(self.snapshot, self.frames, 1, 919))
        self.assertIsNone(project_live_pose(self.snapshot, self.frames, 2, 930))
        pose = project_live_pose(self.snapshot, self.frames, 1, 930)
        self.assertEqual(pose["stamp"], [1, WALL_CLOCK, 12, 900])
        self.assertEqual(pose["sources"], [900, 900, 900])
        row, _ = project(self.snapshot, self.frames, self.ack, self.packet, release=1500)
        self.assertIsNone(row["force"])
        self.assertIsNone(row["scene"])

    def test_m135a_older_receipt_can_join_after_next_udp_without_retimestamping(self):
        pending = PendingPoses()
        for n, stamp in ((1539, 15408805130), (1540, 15418805130)):
            pose = dict(stamp=[1, 95, n, stamp], status=1, sources=[stamp] * 3)
            pending.remember((dict(pose=pose), {n: (stamp, None)}, self.owner))
        source, receipt, check = 866256491282126, 866256504289753, 866256505164955
        frames = {1539: (source, "session-run", 1, 1, 92, receipt)}
        self.assertIsNone(pending.ready(frames, 1, receipt - 1, 1538))
        self.assertIsNone(pending.ready(frames, 2, check, 1538))
        self.assertIsNone(pending.ready({1539: (source, "other", 1, 1, 92, receipt)}, 1, check, 1538))
        ready = pending.ready(frames, 1, check, 1538)
        self.assertEqual(ready["stamp"], [1, WALL_CLOCK, 1539, source])
        self.assertEqual(ready["sources"], [source] * 3)
        self.assertIsNone(pending.ready(frames, 1, check, 1539))
        self.assertIsNone(pending.ready(frames, 1, source + 20_000_001, 1538))
        frames[1540] = (source + 10_000_000, "session-run", 1, 1, 92, receipt + 4_000_000)
        self.assertEqual(pending.ready(frames, 1, check + 4_000_000, 1538)["stamp"][2], 1540)

    def test_m138c_fixed_slot_uses_prior_original_before_late_plant_receipt(self):
        pending = PendingPoses()
        samples = {}
        for n, stamp in ((544, 5140880468), (545, 5150880467)):
            pose = dict(stamp=[1, 95, n, stamp], status=1, sources=[stamp] * 3)
            samples[n] = (stamp, None)
            current = (dict(pose=pose, scene=None), samples.copy(), self.owner)
            pending.remember(current)
        slot = 887098304752943
        frames = {544: (887098290786830, "session-run", 1, 1, 92, 887098293099224),
                  545: (887098301305846, "session-run", 1, 1, 92, 887098305289482)}
        chosen = fixed_snapshot(current, pending, frames, 1, slot)
        self.assertEqual(chosen[0]["pose"]["stamp"], [1, 95, 544, 5140880468])
        self.assertEqual(project_live_pose(chosen, frames, 1, slot)["stamp"][3], 887098290786830)
        self.assertIs(fixed_snapshot(current, pending, frames, 1, frames[545][5]), current)
        self.assertIs(fixed_snapshot(current, pending, frames, 2, slot), current)
        invalid = (dict(pose=dict(pose, status=0)), samples, self.owner)
        self.assertIs(fixed_snapshot(invalid, pending, frames, 1, slot), invalid)

    def test_late_plant_receipt_can_only_order_the_next_release(self):
        slot = 1036146256145036
        missed = slot - 10_000_000
        ack = (34089, 340949746174, True, 1036146222963482)
        scene = dict(stamp=[1, 95, *ack[:2]], status=1, times=[340969746174, 341149746174])
        pending, frames, samples = PendingPoses(), {}, {}
        for n, source, rx in ((34099, 1036146244462346, missed + 168221),
                              (34100, 1036146254374424, slot - 221989)):
            stamp = 341049746172 + (n - 34099) * 10_000_000
            samples[n] = (stamp, (0.1, 0.2))
            frames[n] = (source, "session-run", 1, 1, 92, rx)
            pose = dict(stamp=[1, 95, n, stamp], status=1, sources=[stamp] * 3)
            current = dict(pose=pose, scene=scene, capture_pose=dict(stamp=scene["stamp"])), samples.copy(), self.owner
            pending.remember(current)
            if n == 34099:
                old = current
        sent = (34099, 1036146249994184)
        received = 1036146250004520
        self.assertIsNone(project_live_pose(old, frames, 1, missed))

        def remember(snap=old, evidence=frames, admission=ack, pub=sent, at=received):
            return late_grid_pose(snap, evidence, 1, missed, admission, pub, at)

        marker = remember()
        self.assertIsNotNone(marker)
        for bad in (remember(at=sent[1]-1), remember(pub=(34099, missed)), remember(snap=current),
                    remember(admission=(*ack[:3], missed+1)), remember(admission=(*ack[:2], False, missed)),
                    remember(evidence={34099: (*frames[34099][:5], missed)}),
                    remember(evidence={34099: (missed+1, *frames[34099][1:])})):
            self.assertIsNone(bad)

        def choose(prior=marker, release=slot, admission=ack, end=slot+1532039, now=slot+1653964):
            return ordered_grid_pose(current, pending, frames, 1, release, prior,
                                     (34100, slot-108384, sent), (34100, end), now, ack=admission)

        selected = choose()
        self.assertEqual(project_live_pose(selected, frames, 1, slot)["stamp"], [1, WALL_CLOCK, 34099, frames[34099][0]])
        self.assertIsNone(project_live_pose(selected, frames, 1, missed))
        for rejected in (choose(release=slot+10_000_000), choose(end=slot), choose(prior=None),
                         choose(prior=marker._replace(stamp=tuple(current[0]["pose"]["stamp"]))),
                         choose(prior=marker._replace(publication=(34099, sent[1]+1))),
                         choose(prior=marker._replace(scene_times=(340969746174, 341149746175))),
                         choose(admission=(*ack[:3], missed)), choose(now=frames[34099][0]+20_000_000)):
            self.assertIs(rejected, current)

    def test_m1322f_grid_keeps_the_intervening_localization_without_changing_scene(self):
        slot = 965880180296067
        arrival = (13442, 965880180645259, (13441, 965880173620198))
        previous = (1, slot - 10_000_000, 13440, 13428)
        frames, samples = {}, {}
        pending = PendingPoses()
        scene = dict(stamp=[1, 95, 13428, 134397855102], status=1)
        for n, stamp, source, rx in (
                (13441, 134527855099, 965880169191199, 965880171155755),
                (13442, 134537855099, 965880179177200, 965880180217435)):
            samples[n] = (stamp, (0.1, 0.2))
            frames[n] = (source, "session-run", 1, 1, 92, rx)
            pose = dict(stamp=[1, 95, n, stamp], status=1, sources=[stamp] * 3)
            current = (dict(pose=pose, scene=scene, capture_pose=None), samples.copy(), self.owner)
            pending.remember(current)

        publication = (13442, slot + 1_491_122)

        def choose(prior=previous, received=arrival, sent=publication, now=965880181808246, snap=current,
                   pair=None, ack=None):
            return ordered_grid_pose(snap, pending, frames, 1, slot, prior, received, sent, now,
                                     pair_frame=pair, ack=ack)

        first = choose()
        self.assertIs(first[0]["scene"], scene)
        self.assertIs(first[0]["pose"], pending.items[13441][0]["pose"])
        self.assertEqual(project_live_pose(first, frames, 1, slot)["stamp"][3], 965880169191199)
        self.assertEqual(current[0]["pose"]["stamp"][2], 13442)
        self.assertEqual(choose(pair=13442), first)
        self.assertIs(choose(pair=13441), current)
        # Metric finishes a new exposure while the reader handles this slot.
        # Raw evidence stays on the newer scene. Ordering follows the slot's ACK.
        old = (dict(current[0], capture_pose={"stamp": scene["stamp"]}), *current[1:])
        newer = dict(stamp=[1, 95, 13435, 134467855100], status=1)
        advanced = (dict(current[0], scene=newer), *current[1:])
        ack = (13428, 134397855102, True, slot - 1)
        self.assertIs(choose(snap=advanced), advanced)
        ordered = choose(snap=admitted_snapshot(advanced, old, ack))
        self.assertEqual(ordered[0]["pose"]["stamp"][2], 13441)
        self.assertIs(ordered[0]["scene"], scene)
        self.assertIs(ordered[0]["capture_pose"], old[0]["capture_pose"])
        self.assertIs(advanced[0]["scene"], newer)
        stale = (*old[:2], ("other",))
        self.assertIs(choose(snap=admitted_snapshot(advanced, stale, ack)), advanced)
        # m1324g. A different exposure was already admitted at release.
        accepted = (13435, 134467855100, True, slot - 1_476_056)
        exposed = dict(newer, times=[134477855100, 134667855100])
        fresh = (dict(advanced[0], scene=exposed, capture_pose=dict(stamp=exposed["stamp"])), *advanced[1:])
        selected = choose(snap=fresh, ack=accepted)
        self.assertEqual(selected[0]["pose"]["stamp"][2], 13441)
        self.assertIs(selected[0]["scene"], exposed)
        self.assertIs(selected[0]["capture_pose"], fresh[0]["capture_pose"])
        for invalid in (ack, (*accepted[:3], slot + 1), (*accepted[:2], False, slot)):
            self.assertIs(choose(snap=fresh, ack=invalid), fresh)
        for fields in (dict(capture_pose=old[0]["capture_pose"]),
                       dict(scene=dict(exposed, times=[134527855100, 134667855100])),
                       dict(scene=dict(exposed, times=[134477855100, 134527855099]))):
            invalid = (dict(fresh[0], **fields), *fresh[1:])
            self.assertIs(choose(snap=invalid, ack=accepted), invalid)
        self.assertIs(ordered_grid_pose(current, pending, frames, 1, slot + 10_000_000,
                      (1, slot, 13441, 13428), arrival, publication, slot + 11_000_000), current)
        for p in (None, (1, slot, 13440, 13428), (1, slot - 10_000_000, 13441, 13428),
                  (1, slot - 10_000_000, 13440, 13421), (2, slot - 10_000_000, 13440, 13428)):
            self.assertIs(choose(prior=p), current)
        # m1323a received UDP 95 us before the slot but published 928 us after it.
        earlier = (13442, slot - 95_136, arrival[2])
        self.assertIs(choose(received=earlier, sent=(13442, slot + 927_559))[0]["pose"],
                      pending.items[13441][0]["pose"])
        for sent in (None, (13441, slot+1), (13442, slot), (13442, slot + 1_808_247)):
            self.assertIs(choose(received=earlier, sent=sent), current)
        # m1324p. The last slot left an intervening pose pending, and the
        # next publication completed 20,873 ns before this release.
        carry = (*previous, 13441)
        early = (13442, slot - 20_873)
        self.assertEqual(choose(prior=carry, received=earlier, sent=early), first)
        self.assertIs(choose(prior=(*previous, 13440), received=earlier, sent=early), current)
        self.assertIs(choose(prior=carry, received=earlier, sent=early, now=965880189191199), current)
        self.assertIs(choose(prior=carry, received=(*earlier[:2], (13441, previous[1])),
                             sent=early), current)
        for rec in (None, (13442, slot - 7_000_000, arrival[2]), (13442, publication[1]+1, arrival[2]),
                    (13442, slot + 1, (13441, slot + 1))):
            self.assertIs(choose(received=rec), current)
        self.assertIs(choose(now=965880189191199), current)
        for edit in (dict(pose=dict(pose, status=0)), dict(scene=dict(scene, status=2))):
            invalid = (dict(current[0], **edit), *current[1:])
            self.assertIs(choose(snap=invalid), invalid)
        frames[13441] = (*frames[13441][:5], slot + 1)
        self.assertIs(choose(), current)

    def test_pose_window_is_bounded_and_does_not_bridge_invalid_localization(self):
        pending = PendingPoses()
        for n in range(10, 18):
            pose = dict(stamp=[1, 95, n, n], status=1, sources=[n] * 3)
            pending.remember((dict(pose=pose), {n: (n, None)}, self.owner))
        self.assertEqual(list(pending.items), [14, 15, 16, 17])
        pending.remember((dict(pose=None), {18: (18, None)}, self.owner))
        self.assertFalse(pending.items)

    def test_c131a_old_imu_cannot_consume_a_planning_attempt(self):
        origin = 815202241649090
        pose = dict(stamp=[1, WALL_CLOCK, 1361, origin], sources=[origin] * 3)
        self.assertFalse(pose_covers_decision(pose, 815202257974227))
        self.assertTrue(pose_covers_decision(pose, origin + 10_000_000))
        self.assertFalse(pose_covers_decision(pose, origin + 10_000_001))
        pose["sources"][1] -= 130_000_000
        self.assertFalse(pose_covers_decision(pose, origin + 10_000_000))

    def test_c132b_2168_expires_during_native_work_before_2169_arrives(self):
        slot = 818155631527373
        imu = 818155617699706
        decision = 818155638190592
        self.assertLess(slot + 6_000_000, imu + 20_000_000)
        self.assertGreater(decision, imu + 20_000_000)
        data = dict(release_ns=slot, pose=dict(stamp=[1, WALL_CLOCK, 2168, imu],
                    sources=[imu, imu - 20_000_000, imu], status=1),
                    scene=dict(times=[0, 818155727641087], status=1),
                    capture_pose=True, force=[1, 0, 0, 818155676490430])
        self.assertFalse(covers_classical_slot(data))
        fresh = 818155627888788
        data.update(release_ns=slot + 2_000_000, pose=dict(stamp=[1, WALL_CLOCK, 2169, fresh],
                    sources=[fresh, imu - 20_000_000, fresh], status=1))
        self.assertTrue(covers_classical_slot(data))
        end = data["release_ns"] + 10_000_000
        data["force"][3] = end
        self.assertFalse(covers_classical_slot(data))
        data["force"][3] += 1
        data["scene"]["times"][1] = end + 9_999_999
        self.assertFalse(covers_classical_slot(data))
        data["scene"]["times"][1] += 1
        self.assertTrue(covers_classical_slot(data))
        data["force"] = None
        self.assertFalse(covers_classical_slot(data))
        data["scene"]["status"] = 2
        self.assertTrue(covers_classical_slot(data))

    def test_m132b_recheck_at_actual_eligibility_preserves_deadlines(self):
        # Plan 2874 and the following 5 ms force grid. This is an eligibility
        # test, not an assertion that the UDP pose was delivered by the grid.
        last = 822782420805654
        grid = 822782450704055
        due = last + CLASSICAL_INTERVAL_NS
        self.assertEqual(due - grid, 101599)
        self.assertAlmostEqual(retry_timeout(due, grid), .000101599)
        self.assertEqual(retry_timeout(due, due + 100), 0)
        self.assertEqual(retry_timeout(due, last), .02)
        self.assertEqual(retry_timeout(0, due), .02)
        source = 822782441745528
        data = dict(release_ns=due, pose=dict(stamp=[1, WALL_CLOCK, 10354, source],
                    sources=[source, 822782401508480, source], status=1),
                    scene=dict(times=[822782331491905, 822782531491905], status=1),
                    capture_pose=True, force=[1, 0, 822782391520239, 822782460812269])
        self.assertTrue(covers_classical_slot(data))
        data["release_ns"] += 6615
        self.assertFalse(covers_classical_slot(data))
        data["force"][3] += 10_000_000
        data["release_ns"] = grid + 5_000_000
        self.assertFalse(covers_classical_slot(data))

    def test_reject_unknown_sources_and_host_denial(self):
        for key, value in ((1, "other-run"), (2, 2), (3, 2), (4, 101), (5, 1001)):
            frame = list(self.frames[12])
            frame[key] = value
            row, _ = project(self.snapshot, {12: tuple(frame)}, self.ack, self.packet)
            self.assertIsNone(row["scene"])
            self.assertIsNone(row["pose"])
        for ack in (
            None,
            (12, 201, True, 950),
            (12, 200, False, 950),
            (12, 200, True, 1001),
        ):
            row, _ = project(self.snapshot, self.frames, ack, self.packet)
            self.assertIsNone(row["scene"])

    def test_pending_scene_preserves_only_exact_previously_admitted_capture(self):
        old, samples, owner = self.snapshot
        next_scene = dict(old["scene"], stamp=[1, 95, 13, 210])
        new = dict(old, scene=next_scene), samples, owner
        joined = admitted_snapshot(new, self.snapshot, self.ack)
        self.assertIs(joined[0]["scene"], old["scene"])
        self.assertIs(joined[0]["pose"], new[0]["pose"])
        for ack in (None, (12, 200, False, 990), (12, 201, True, 990)):
            self.assertIs(admitted_snapshot(new, self.snapshot, ack), new)
        expired = dict(new[0], release_ns=400), samples, owner
        row, _ = project(admitted_snapshot(expired, self.snapshot, self.ack),
                         self.frames, self.ack, self.packet)
        self.assertIsNone(row["scene"])

    def test_original_scene_lifetime_survives_projection(self):
        self.snapshot[0]["release_ns"] = 400
        row, _ = project(self.snapshot, self.frames, self.ack, self.packet)
        self.assertIsNone(row["scene"])

    def test_native_admission_preserves_capture_and_receipt(self):
        live = LivePlanning.__new__(LivePlanning)
        live.dispatch_lock = threading.Lock()
        live.native_ack = None
        live.metric_wake = None
        scene = dict(accepted=True, frame=12, source_ns=200, admitted_ns=260, expires_ns=400)
        live.admit_metric(12, 200, scene, 990)
        self.assertEqual(live.native_ack, self.ack)
        live.admit_metric(13, 210, {"accepted": False}, 1001)
        self.assertEqual(live.native_ack, self.ack)
        for replacement in (dict(frame=13), dict(source_ns=201), dict(admitted_ns=400),
                            dict(expires_ns=200_000_201)):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                live.admit_metric(12, 200, dict(scene, **replacement), 990)
        self.snapshot[0]["release_ns"] = 200
        self.frames[12] = (800, *self.frames[12][1:])
        row, _ = project(self.snapshot, self.frames, self.ack, self.packet)
        self.assertIsNone(row["scene"])

    def test_superseding_ack_and_expiry_are_rechecked_after_pose_send(self):
        live = LivePlanning.__new__(LivePlanning)
        live.dispatch_lock = threading.Lock()
        live.native_ack = self.ack
        sent = []

        def offer(data):
            self.assertTrue(live.dispatch_lock.locked())
            sent.append(data)
            return True

        future = 2**63
        ok, (at, ack), end = live.send_reference(self.ack, future, b"first", offer)
        self.assertTrue(ok)
        self.assertEqual(ack, self.ack)
        self.assertLessEqual(at, end)
        self.assertFalse(live.send_reference(self.ack, at, b"expired", offer)[0])
        live.native_ack = (13, 210, True, 1001)
        ok, (_, ack), end = live.send_reference(self.ack, future, b"old", offer)
        self.assertFalse(ok)
        self.assertEqual(ack, live.native_ack)
        self.assertIsNone(end)
        self.assertEqual(sent, [b"first"])


if __name__ == "__main__":
    unittest.main()
