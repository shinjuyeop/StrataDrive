from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
from multiprocessing import Pipe
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from audit_rgb_restore import planning_ipc
from m12_1b_transport import Codec
from m12_2r.isolated_planning import (DEPTH_BYTES, SIZE, STAMP, PlanningClient, check_ack,
                                     receive, send, serve)


class IsolatedPlanningTest(unittest.TestCase):
    def setUp(self):
        self.key = [1, 12, 120]
        self.barrier = dict(frame=12, source_ns=120)
        self.result = dict(self.barrier, seq=1, model_sha256="test", detections=[])
        self.slot = bytearray(SIZE)
        self.metric = Mock()
        self.live = SimpleNamespace(host_ack=None, admit_metric=Mock())
        stack = ExitStack()
        self.addCleanup(stack.close)
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        a, b = Pipe()
        stack.callback(b.close)
        stack.callback(a.close)
        self.channel = a
        self.job = pool.submit(serve, b, self.slot, self.metric, self.live)
        ready, pid = receive(a)
        self.assertEqual(ready, "ready")
        self.client = PlanningClient(a, self.slot, pid)
        self.codec = Codec.__new__(Codec)
        self.codec.size, self.codec.output = DEPTH_BYTES, None

    def test_timing_covers_copy_and_ingest_and_uses_original_end(self):
        wire = dict(nx_result_ns=90, nx_metric_ns=20, nx_metric_end_ns=120)
        ipc = [17, 18, 100, 106, 120, 123]
        values = {}
        self.assertEqual(planning_ipc(dict(wire, planning_ipc=ipc), values), [17, 18])
        self.assertEqual(values, dict(depth_handoff=6, native_ingest=14, admission_and_reply=3))
        for index, value in enumerate((18, 17, 99, 121, 119, 119)):
            bad = ipc.copy()
            bad[index] = value
            with self.assertRaises(ValueError):
                planning_ipc(dict(wire, planning_ipc=bad), {})

    def test_no_depth_reuse_before_matching_reply_or_implicit_host_admission(self):
        def ingest(meta, result, pixels, *, overlapping):
            self.assertTrue(overlapping)
            self.assertEqual(meta["frame"], result["frame"])
            self.assertEqual(bytes(pixels), bytes([result["seq"]])*DEPTH_BYTES)
            return dict(meta, accepted=True)

        self.metric.ingest.side_effect = ingest
        for i in (1, 2):
            frame, source = 11+i, 110+10*i
            meta = dict(frame=frame, source_ns=source)
            msg = dict(self.result, **meta, seq=i)
            pixels = bytes([i])*DEPTH_BYTES
            with self.client.depth_output(self.codec):
                self.client.restore_depth((i, frame, source), self.codec, 3, pixels,
                                          len(pixels), hashlib.sha256(pixels).digest())
                res = self.client.ingest(meta, msg)
                with self.assertRaisesRegex(ValueError, "unverified"):
                    self.client.ingest(meta, msg)
            self.assertIsNone(self.codec.output)
            self.assertEqual(res["scene"], dict(meta, accepted=True))
            self.live.admit_metric.assert_called_with(frame, source, res["scene"], res["nx_end_ns"])
            self.assertEqual(res["planning_ipc"][4], res["nx_end_ns"])
            self.client.acknowledge([i, frame, source], [i, frame, source, False])
        self.channel.close()
        self.job.result(2)
        self.assertEqual(self.live.host_ack[:3], (13, 130, False))
        self.assertEqual(self.live.admit_metric.call_count, 2)

    def test_bad_depth_cannot_publish_a_prior_valid_stamp(self):
        pixels = bytes(DEPTH_BYTES)
        STAMP.pack_into(self.slot, 0, *self.key)
        with self.client.depth_output(self.codec):
            with self.assertRaisesRegex(ValueError, "restoration"):
                self.client.restore_depth(self.key, self.codec, 3, pixels, len(pixels), bytes(32))
            with self.assertRaisesRegex(ValueError, "unverified"):
                self.client.ingest(self.barrier, self.result)
        self.metric.ingest.assert_not_called()

    def test_stale_shared_slot_is_rejected_before_metric(self):
        STAMP.pack_into(self.slot, 0, 1, 11, 110)
        send(self.channel, [self.barrier, self.result])
        with self.assertRaisesRegex(ValueError, "planning slot"):
            self.job.result(2)
        self.metric.ingest.assert_not_called()
        self.live.admit_metric.assert_not_called()

    def test_wrong_barrier_or_host_identity(self):
        STAMP.pack_into(self.slot, 0, *self.key)
        send(self.channel, [dict(self.barrier, source_ns=121), self.result])
        with self.assertRaisesRegex(ValueError, "planning slot"):
            self.job.result(2)
        self.metric.ingest.assert_not_called()
        for ack in ([True, 12, 120, True], [1, 12, 120, 1], [1, 11, 120, True], None):
            with self.assertRaises(ValueError):
                check_ack(self.key, ack)
