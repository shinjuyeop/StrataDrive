import csv
import ctypes
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

from central.world_model import shadow_camera_input
from audit_camera_transition import audit, handover_window
from audit_rgb_restore import (audit as audit_rgb, hash_overlap, host_scheduler_stages, owners, scheduler_stages,
                               stages, summarize_scheduler)
from m12_1b_transport import (ACTIVE_RGB_HALVES, FIRST_LENGTH, HEADER, CameraScheduler, InferenceTiming,
                              PendingCameraPair, RGBHalves, ThreadTiming, send_pairs)
from runtime_sample import cpu_samples


class CameraTimingTest(unittest.TestCase):
    def test_health_on_rgb_worker_joins_before_model_and_preserves_cuda_owner(self):
        from m12_1c_perception import ProfileDetector

        detector = object.__new__(ProfileDetector)
        detector.width = detector.height = 1
        detector.image_health, detector.mode = True, "binding"
        image = bytes(4)
        owner = threading.get_native_id()
        ready = threading.Barrier(2, timeout=2)
        checked = threading.Event()

        def check(raw):
            self.assertIs(raw, image)
            self.assertNotEqual(threading.get_native_id(), owner)
            ready.wait()
            checked.set()

        def prepare(raw):
            self.assertIs(raw, image)
            self.assertEqual(threading.get_native_id(), owner)
            ready.wait()
            return 5

        def model(feed):
            self.assertTrue(checked.is_set())
            self.assertEqual(threading.get_native_id(), owner)
            return feed + 1

        detector._health, detector._prepare = check, prepare
        detector.raw, detector._decode = model, lambda result: [result]
        with ExitStack() as stack:
            probe = InferenceTiming(CameraScheduler(stack))
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=2))
            result, times = detector.infer(image, measure=probe.measure, health_pool=pool)
            self.assertEqual((result, sum(times[:3])), ([6], times[3]))
            for name in ("health", "prepare"):
                self.assertLessEqual(probe.trace[name]["end_ns"], probe.trace["model"]["begin_ns"])

    def test_failed_health_or_resize_never_runs_inference(self):
        from m12_1c_perception import ProfileDetector

        detector = object.__new__(ProfileDetector)
        detector.width = detector.height = 16
        detector.image_health, detector.mode = True, "binding"
        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(detector, "raw") as model:
            with patch.object(detector, "_prepare", return_value=None):
                with self.assertRaisesRegex(ValueError, "image information unavailable"):
                    detector.infer(bytes(1024), health_pool=pool)
                with self.assertRaisesRegex(ValueError, "immutable"):
                    detector.infer(bytearray(1024), health_pool=pool)
            with patch.object(detector, "_health") as health, \
                    patch.object(detector, "_prepare", side_effect=ValueError("resize")):
                with self.assertRaisesRegex(ValueError, "resize"):
                    detector.infer(bytes(1024), health_pool=pool)
                health.assert_called_once()
            model.assert_not_called()

    def test_scheduler_samples_follow_the_executing_thread(self):
        with ExitStack() as stack:
            scheduler = CameraScheduler(stack)
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
            with patch("m12_1b_transport.os.pread", return_value=b"broken"):
                with self.assertRaises(ValueError):
                    scheduler.sample()
            owner = ThreadTiming(scheduler)
            with self.assertRaises(ValueError):
                pool.submit(owner.finish).result()
            timer = InferenceTiming(scheduler)
            for name in ("health", "prepare", "model", "decode"):
                self.assertEqual(timer.measure(name, len, "abc"), 3)
            self.assertEqual(list(timer.trace), ["health", "prepare", "model", "decode"])
            for part in timer.trace.values():
                self.assertEqual(part["tid"], threading.get_native_id())
                self.assertGreaterEqual(part["runqueue_ns"], 0)
            with patch.object(scheduler, "sample", side_effect=[(30, 1, 0), (29, 1, 0)]):
                with self.assertRaises(ValueError):
                    ThreadTiming(scheduler).finish()

    def test_scheduler_audit_retains_signed_residual_and_rejects_missing_evidence(self):
        def span(tid, start):
            return dict(tid=tid, begin_ns=start, end_ns=start+10, cpu_ns=7,
                        runqueue_ns=4, voluntary=0, involuntary=1)
        inference = {key: span(1, i*10+50) for i, key in enumerate(("health", "prepare", "model", "decode"))}
        trace = dict(halves=[dict(decode=span(2, 20)), dict(decode=span(3, 25))], verify=span(1, 40))
        wire = dict(nx_begin_ns=10, rx_to_rgb_ready_ns=40, nx_inference_end_ns=90,
                    inference_stages_ns=[20, 10, 10, 40], rgb_restore_timing=trace, inference_timing=inference)
        sample = scheduler_stages(wire)
        self.assertEqual(sample["top"]["residual_ns"], -1)
        report = summarize_scheduler({"top": {77: sample["top"]}})["top"]
        self.assertEqual((report["slowest"]["frame"], report["negative_residuals"]), (77, 1))
        for bad in (dict(tid=2), dict(begin_ns=49), dict(runqueue_ns=None), dict(runqueue_ns=11),
                    dict(involuntary=-1), dict(voluntary=True)):
            with patch.dict(inference["health"], bad), self.assertRaises(ValueError):
                scheduler_stages(wire)
        with patch.dict(wire, parallel_health=True):
            with self.assertRaises(ValueError):
                scheduler_stages(wire)
            with patch.dict(inference["health"], tid=2, end_ns=70):
                self.assertEqual(scheduler_stages(wire)["health"]["elapsed_ns"], 20)
            with patch.dict(inference["health"], tid=2, end_ns=71), self.assertRaises(ValueError):
                scheduler_stages(wire)

    def test_handover_uses_nx_completion_and_preserves_both_sides_of_the_slot(self):
        prior = dict(slot=100, history_only=True, scene=[1, 2, 70, 0], scene_expiry=129)
        slot = dict(slot=110, scene=[1, 2, 77, 0], prior_offer_expiry_ns=129)
        image = dict(frame=77, source_ns=80, nx_metric=dict(accepted=True), inference_stages_ns=[2, 3, 1, 6])
        for end in (99, 100, 101, 110):
            image["nx_metric_end_ns"] = end
            slot["native_metric_ack"] = [77, 80, True, end]
            window = handover_window(prior, slot, image)
            self.assertEqual(window["metric_after_prior_slot_ns"], end - 100)
            self.assertEqual(window["metric_before_slot_ns"], 110 - end)
            self.assertEqual(window["prior_remaining_ns"], 19)
            self.assertTrue(window["prior_scene_bound"])
        with patch.dict(prior, scene_expiry=130):
            self.assertFalse(handover_window(prior, slot, image)["prior_scene_bound"])
        for bad in (dict(source_ns=81), dict(frame=78), dict(nx_metric=dict(accepted=False)),
                    dict(nx_metric_end_ns=109), dict(inference_stages_ns=[2, 3, 1, 7])):
            with self.assertRaises(ValueError):
                handover_window(prior, slot, {**image, **bad})
        with self.assertRaises(ValueError):
            handover_window(prior, dict(slot, slot=109), image)

    def test_archived_affinity_experiment_requires_dedicated_threads(self):
        top = dict(allowed=[5], decode=dict(tid=22))
        bottom = dict(allowed=[6], decode=dict(tid=33))
        trace = dict(allowed=[1], verify=dict(tid=11), halves=[top, bottom])
        self.assertEqual(owners(trace, [1, 5, 6]), [11, 22, 33])
        for wrong in (None, [1, 6, 5], [1, 5, 5]):
            with self.assertRaises(ValueError):
                owners(trace, wrong)
        with patch.dict(top["decode"], tid=33), self.assertRaises(ValueError):
            owners(trace, [1, 5, 6])
        with patch.dict(bottom, allowed=[5, 6]), self.assertRaises(ValueError):
            owners(trace, [1, 5, 6])

    def test_split_worker_ownership_bounds_and_slowest_pair_identity(self):
        def span(tid, start, end):
            return dict(tid=tid, begin_ns=start, end_ns=end, cpu_ns=2)

        top = dict(received_ns=12, size=10, decode=span(2, 13, 18), prefix=span(2, 19, 23))
        bottom = dict(received_ns=15, size=20, decode=span(3, 16, 20))
        verify = span(1, 24, 28)
        timing = dict(halves=[top, bottom], verify=verify)
        wire = dict(nx_begin_ns=10, rx_ns=[6, 2], rx_to_rgb_ready_ns=19, rgb_bytes=34,
                    rgb_half_restore_ns=[4, 3], restore_ns=[4, 3], rgb_restore_timing=timing,
                    nx_inference_end_ns=30, nx_result_ns=31, nx_metric_end_ns=35)
        measured = stages(wire, True)
        self.assertEqual((measured["top_non_cpu"], measured["bottom_start_delay"], measured["join_delay"]),
                         (3, 1, 1))
        self.assertEqual((measured["prefix_overlap"], measured["prefix_exposed"]), (1, 3))
        with patch.dict(bottom["decode"], end_ns=24):
            self.assertEqual(stages(wire, True)["prefix_exposed"], 0)
        with patch.dict(bottom["decode"], end_ns=19):
            self.assertEqual(stages(wire, True)["prefix_overlap"], 0)
        with self.assertRaises(ValueError):
            stages(wire, False)
        for part, change in ((verify, dict(begin_ns=22)), (top["prefix"], dict(tid=3)),
                             (bottom, dict(received_ns=17)), (bottom["decode"], dict(tid=1)),
                             (wire, dict(rgb_bytes=36)), (wire, dict(rgb_half_restore_ns=[6, 3]))):
            with patch.dict(part, change), self.assertRaises(ValueError):
                stages(wire, True)
        with TemporaryDirectory() as base:
            trial = Path(base)
            raw = bytes(960*576*4)
            sha = hashlib.sha256(raw).hexdigest()
            pairs, obs, replies = [], [], []
            for i, elapsed in enumerate((50, 70), 1):
                row = dict(frame=i, source_ns=100*i, run="r")
                pairs.append(dict(row, width=960, height=576, rgb_sha256=sha, depth_sha256=sha))
                obs.append(dict(row, physics_acquired_end_ns=100*i, ack_ns=100*i+elapsed))
                replies.append(dict(wire, **pairs[-1], seq=i, host_send_start_ns=100*i+20, start_to_ack_ns=elapsed-20))
            for kind, data in (("pairs", pairs), ("observations", obs)):
                (trial / f"shadow-{kind}.jsonl").write_text("\n".join(map(json.dumps, data)))
            (trial / "shadow-transport.json").write_text(json.dumps(replies))
            folder = trial / "slowest-pairs"
            folder.mkdir()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                audit_rgb(trial, True, 1)
            for kind in ("rgb", "depth"):
                (folder / f"2-{kind}.bgra").write_bytes(raw)
            self.assertEqual(audit_rgb(trial, True, 1)["retained"], [2])
            (folder / "2-depth.bgra").write_bytes(b"x"+raw[1:])
            with self.assertRaisesRegex(ValueError, "changed"):
                audit_rgb(trial, True, 1)

    def test_split_worker_pins_correct_span_until_decode(self):
        decoder = object.__new__(RGBHalves)
        decoder.top = SimpleNamespace(packed=bytearray(32))
        decoder.bottom = SimpleNamespace(packed=bytearray(32))
        decoder.timing = False
        # Keep the submitted arguments alive after read() returns.
        decoder.pool = SimpleNamespace(submit=lambda fn, codec, ptr, n, at: (ptr, n))
        buffer = bytearray(64)
        for top, bottom in ((b"abc", b"\0d"), (b"\0", b"efghijk")):
            packet = FIRST_LENGTH.pack(len(top)) + top + bottom
            jobs = decoder.read(io.BytesIO(packet), buffer, len(packet))
            with self.assertRaises(BufferError):
                buffer.extend(b"x")
            self.assertEqual([ctypes.string_at(ptr, n) for ptr, n in jobs], [top, bottom])
            del jobs
            buffer.extend(b"x")

    def test_split_wire_with_or_without_timing_uses_one_full_exposure_digest(self):
        class FakeCodec:
            def __init__(self, path, size):
                self.packed = bytearray(size+128)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def compress(self, mode, data):
                return zlib.compress(data)

            def _decode(self, mode, ptr, size):
                self.output = zlib.decompress(ctypes.string_at(ptr, size))
                return size

        class Connection(io.BytesIO):
            def setsockopt(self, *args):
                pass

            def shutdown(self, *args):
                pass

            def sendall(self, data):
                wire.append(data)

            def makefile(self, mode):
                return self

        raw = (b"abcd"*(960*288)) + (b"xyz!"*(960*288))
        pair = [(data, hashlib.sha256(data).digest()) for data in (raw, raw[::-1])]
        ack = dict(seq=1, frame=7, source_ns=10)
        reply = (json.dumps(ack)+"\n"+json.dumps(dict(ack, scene={}, duration_ns=1, nx_end_ns=2))+"\n").encode()
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch("m12_1b_transport.Codec", FakeCodec))
            stack.enter_context(patch.dict(os.environ, STRATADRIVE_M13_RGB_HALF_LIBRARY="half.so"))
            decoder = RGBHalves(stack, "half.so", 960, 576)
            args = SimpleNamespace(width=960, height=576, mode=2, bind="", target="", port=1,
                                   live_planner=True, active_metric=True, parallel_compression=True,
                                   library=None, output=root / "trace")
            for args.camera_timing in (False, True):
                wire = []
                with patch("socket.create_connection", return_value=Connection(reply)):
                    send_pairs(args, [("live", 7, 10, pair, None)], lambda *_: True, metric_barrier=lambda: {})
                mode, _, _, _, size, _, digest, depth = HEADER.unpack(wire[0])
                self.assertEqual((mode, size, digest, depth), (ACTIVE_RGB_HALVES, len(wire[1]), pair[0][1], pair[1][1]))
                self.assertEqual(zlib.decompress(wire[2]), pair[1][0])
                jobs = decoder.read(io.BytesIO(wire[1]), bytearray(size), size)
                self.assertEqual(decoder.restored(jobs, digest)[0], raw)
                with self.assertRaisesRegex(ValueError, "restoration"):
                    decoder.restored(jobs, depth)
                for prefix in (False, True):
                    timed = RGBHalves(stack, "half.so", 960, 576, prefix_hash=prefix, timing=True)
                    trace = {}
                    jobs = timed.read(io.BytesIO(wire[1]), bytearray(size), size)
                    image, costs, done = timed.restored(jobs, digest, trace)
                    self.assertIs(type(image), bytes)
                    self.assertEqual(image, raw)
                    self.assertEqual(sum(costs) + FIRST_LENGTH.size, size)
                    top, bottom = trace["halves"]
                    self.assertEqual("prefix" in top, prefix)
                    self.assertNotIn("prefix", bottom)
                    for part in (top, bottom):
                        self.assertLessEqual(part["received_ns"], part["decode"]["begin_ns"])
                        self.assertLessEqual(part["decode"]["end_ns"], trace["verify"]["begin_ns"])
                    self.assertLessEqual(trace["verify"]["end_ns"], done)
                    for changed in (raw[::-1], raw[:len(raw)//2]*2):
                        with self.assertRaisesRegex(ValueError, "restoration"):
                            timed.restored(jobs, hashlib.sha256(changed).digest())
                for bad in (0, size, size-4):
                    with self.assertRaises(ValueError):
                        decoder.read(io.BytesIO(FIRST_LENGTH.pack(bad)), bytearray(size), size)
                with self.assertRaises(EOFError):
                    decoder.read(io.BytesIO(wire[1][:-1]), bytearray(size), size)

    def test_slowest_pairs_are_bounded_and_keep_first_on_ties(self):
        with patch.dict(sys.modules, shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import SlowPairEvidence
        for bad in (-1, True, 5):
            with self.assertRaises(ValueError):
                SlowPairEvidence(bad)
        with TemporaryDirectory() as base:
            slow = SlowPairEvidence(2)
            for n, delay in enumerate((30, 20, 40, 30, 10)):
                pixels = bytes([n])
                slow.observe(dict(frame=n, physics_acquired_end_ns=100), [(pixels, hashlib.sha256(pixels).digest())]*2,
                             100+delay)
            slow.observe(dict(frame=8), [], 999)
            slow.save(Path(base))
            folder = Path(base) / "slowest-pairs"
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()},
                             {f"{n}-{kind}.bgra": bytes([n]) for n in (0, 2) for kind in ("rgb", "depth")})

    def test_parallel_hash_uses_the_same_bytes_in_rgb_depth_order(self):
        with patch.dict(sys.modules, shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import camera_pair
        rgb = SimpleNamespace(raw_data=bytearray(b"abcd" * (960*576)))
        depth = SimpleNamespace(raw_data=b"1234" * (960*576))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pair = camera_pair(rgb, depth, pool)
            self.assertEqual(pair, camera_pair(rgb, depth))
            rgb.raw_data[0] = 0
            self.assertEqual(pair[0][0][0], ord("a"))
            self.assertEqual(pair[1][0], depth.raw_data)
            for raw, digest in pair:
                self.assertEqual(hashlib.sha256(raw).digest(), digest)
            with self.assertRaisesRegex(ValueError, "layout"):
                camera_pair(rgb, SimpleNamespace(raw_data=b""), pool)

    def test_host_trigger_does_not_determine_nx_gap(self):
        with TemporaryDirectory() as root:
            run = Path(root)
            trial = run / "trial"
            trial.mkdir()
            (run / "nx").mkdir()
            observations, packets = [], []
            for n, capture, ack, end in [(7, 100, 190, 1090), (14, 170, 301, 1199)]:
                observations.append(dict(run="r", frame=n, source_ns=n, physics_acquired_end_ns=capture*10**6,
                                         pair_callback_ns=(capture+20)*10**6, ack_ns=ack*10**6,
                                         planner_scene_available=True))
                packets.append(dict(frame=n, seq=n//7, source_ns=n, rgb_bytes=1, depth_bytes=1,
                                    host_send_start_ns=(capture+23)*10**6, start_to_ack_ns=(ack-capture-23)*10**6,
                                    compress_ns=[40, 30], send_ns=100, nx_begin_ns=10, nx_result_ns=200,
                                    nx_inference_end_ns=190, rx_to_rgb_ready_ns=40, inference_stages_ns=[100],
                                    nx_metric=dict(frame=n, source_ns=n, accepted=True), nx_metric_ns=100,
                                    nx_metric_end_ns=end*10**6))
            (trial / "shadow-observations.jsonl").write_text("".join(json.dumps(o)+"\n" for o in observations))
            ref = [1, 7, 0, 1100*10**6, 1180*10**6, 0, 1, 0, 1000*10**6, 1200*10**6]
            plan = dict(run="r", active_offered=True, active_reference=ref, scene=[1, 2, 7, ref[8]],
                        native_metric_ack=[7, 7, True, 1090*10**6])
            (run / "nx/live-plan.jsonl").write_text(json.dumps(plan))
            for end in (1199, 1205):
                packets[-1]["nx_metric_end_ns"] = end*10**6
                (trial / "shadow-transport.json").write_text(json.dumps(packets))
                self.assertEqual(audit(run)["replacement_margin_ns"], (1200-end)*10**6)
            with self.assertRaisesRegex(ValueError, "missing or extra"):
                audit(run, retained=True)
            packets[-1]["nx_metric"]["accepted"] = False
            (trial / "shadow-transport.json").write_text(json.dumps(packets))
            self.assertIsNone(audit(run)["replacement_margin_ns"])

    def test_only_first_ack_crossing_is_retained_even_after_long_protection(self):
        with patch.dict(sys.modules, shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import ReplacementEvidence
        saved = ReplacementEvidence()
        for n, (available, latency) in enumerate([(False, 1), (True, 400), (True, 129),
                                                   (True, 130), (True, 300), (True, 500)], start=1):
            raw = bytes([n])
            capture = n * 70_000_000
            saved.observe(dict(frame=n, physics_acquired_end_ns=capture, planner_scene_available=available),
                          [(raw, hashlib.sha256(raw).digest())] * 2, capture + latency * 1_000_000)
        self.assertEqual([n for n, _ in saved.pairs], [3, 4])
        with TemporaryDirectory() as root:
            saved.save(Path(root))
            files = list((Path(root) / "replacement-pairs").glob("*.bgra"))
            self.assertEqual(len(files), 4)
            for path in files:
                self.assertEqual(path.read_bytes(), bytes([int(path.name.split("-")[0])]))

    def test_sender_keeps_the_same_wire_and_measures_each_worker(self):
        class Codec:
            def __init__(self, *args):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def compress(self, mode, data):
                return bytes([mode]) + data

        class Connection(io.BytesIO):
            def shutdown(self, how):
                pass

            def sendall(self, raw):
                wire.extend(raw)

            def makefile(self, mode):
                return io.BytesIO(b'{"seq":1,"frame":7,"source_ns":10}\n')

        with TemporaryDirectory() as root, patch("m12_1b_transport.Codec", Codec):
            args = SimpleNamespace(width=1, height=1, mode=2, bind="", target="", port=1,
                                   library=None, output=Path(root) / "trace")
            pair = [(s, hashlib.sha256(s).digest()) for s in (b"1234", b"5678")]
            original = None
            for parallel in (False, True):
                for enabled, measure in ((False, False), (True, False), (True, True)):
                    args.parallel_compression, args.camera_timing = parallel, enabled
                    wire = bytearray()
                    with ExitStack() as stack, patch("socket.create_connection", return_value=Connection()):
                        args.host_scheduler = CameraScheduler(stack) if measure else None
                        send_pairs(args, [("live", 7, 10, pair, None)])
                    original = original or wire
                    self.assertEqual(wire, original)
                    row, = json.loads(args.output.read_text())
                    self.assertEqual("host_compression" in row, enabled)
                    if enabled:
                        cost = row["host_compression"]
                        self.assertEqual(cost["rgb"]["tid"], threading.get_native_id())
                        self.assertEqual(cost["depth"]["tid"] != cost["rgb"]["tid"], parallel)
                        for part in cost.values():
                            self.assertEqual("runqueue_ns" in part, measure)
                            self.assertLessEqual(row["host_send_start_ns"], part["begin_ns"])
                            self.assertLessEqual(part["end_ns"], row["host_send_start_ns"] + sum(row["compress_ns"]))
                            self.assertGreaterEqual(part["cpu_ns"], 0)

    def test_original_callback_precedes_preparation(self):
        with patch.dict(sys.modules, shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import WallShadow

        image = SimpleNamespace(frame=7, timestamp=.07, width=960, height=576, fov=90.,
                                transform=SimpleNamespace(get_inverse_matrix=lambda: []), raw_data=bytes(960*576*4))
        for flag in ("0", "1"):
            with TemporaryDirectory() as root, patch.dict(os.environ, STRATADRIVE_M13_CAMERA_TIMING=flag,
                                                         STRATADRIVE_M13_HOST_CAMERA_SCHEDSTAT=flag):
                shadow = WallShadow(Path(root), dict(mode="capture", frames=1))
                shadow.identity = dict(run="test")
                callback = time.monotonic_ns()
                shadow.queue.put(dict(rgb=(image, callback), depth=(image, callback)))
                shadow.collect()
                self.assertFalse(shadow.errors)
                row = json.loads((Path(root) / "shadow-pairs.jsonl").read_text())
                self.assertEqual(row["pair_callback_ns"], callback)
                self.assertEqual("host_preparation" in row, flag == "1")
                if flag == "1":
                    self.assertLessEqual(callback, row["host_preparation"]["begin_ns"])
                    self.assertGreaterEqual(row["host_preparation"]["runqueue_ns"], 0)

    def test_host_scheduler_checks_sender_and_original_interval(self):
        part = dict(begin_ns=10, end_ns=15, tid=7, cpu_ns=1, runqueue_ns=3, voluntary=1, involuntary=0)
        raw = dict(host_preparation=part, pair_callback_ns=9)
        rgb = dict(part, begin_ns=21, end_ns=26)
        depth = dict(part, begin_ns=22, end_ns=30, tid=8)
        wire = dict(host_send_start_ns=20, compress_ns=[7, 4], host_compression=dict(rgb=rgb, depth=depth))
        self.assertEqual(host_scheduler_stages(raw, wire)["rgb"]["residual_ns"], 1)
        for key, value in (("tid", 8), ("end_ns", 28), ("runqueue_ns", 7)):
            with self.assertRaises(ValueError):
                host_scheduler_stages(raw, dict(wire, host_compression=dict(rgb=dict(rgb, **{key:value}), depth=depth)))

    def test_missing_cpu_counter_is_not_a_zero(self):
        with TemporaryDirectory() as root:
            folder = Path(root) / "cpu3/thermal_throttle"
            folder.mkdir(parents=True)
            (folder / "core_throttle_count").write_text("0\n")
            (folder / "package_throttle_count").write_text("unavailable")
            stream = io.StringIO()
            cpu_samples(csv.writer(stream), Path(root))
            row, = csv.reader(stream.getvalue().splitlines())
            self.assertEqual(row[2:], ["3", "", "0", "", "", ""])

    def test_hash_jobs_require_immutable_pixels_and_complete_before_recording(self):
        recorded = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            with self.assertRaises(ValueError):
                PendingCameraPair((b"RGB", bytearray(b"Depth")), pool, recorded.append)
            def failing_hash(data):
                raise ValueError("hash failed")
            with patch("m12_1b_transport.hashlib.sha256", failing_hash):
                job = PendingCameraPair((b"RGB", b"Depth"), pool, recorded.append)
                with self.assertRaisesRegex(ValueError, "hash failed"):
                    job.finish()
            self.assertFalse(recorded)

    def test_hash_overlap_is_bounded_by_compression_and_send(self):
        prep = dict(tid=1, begin_ns=10, end_ns=15)
        rgb = dict(tid=2, begin_ns=16, end_ns=27, cpu_ns=9)
        depth = dict(tid=3, begin_ns=23, end_ns=32, cpu_ns=4)
        raw = dict(pair_callback_ns=9, host_preparation=prep)
        wire = dict(host_send_start_ns=20, compress_ns=[8, 2], host_ready_wait_ns=3,
                    host_hash=dict(rgb=rgb, depth=depth))
        self.assertEqual(hash_overlap(raw, wire), dict(hash_overlap=10, hash_after_compression=2,
                                                      callback_to_ready=21, callback_to_send=24))
        for key, value in (("tid", 1), ("end_ns", 34), ("begin_ns", 14)):
            with self.assertRaises(ValueError):
                hash_overlap(raw, dict(wire, host_hash=dict(rgb=rgb, depth=dict(depth, **{key: value}))))

    def test_one_pair_ahead_never_sends_before_the_previous_metric_ack(self):
        class FakeCodec:
            def __init__(self, *args):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def compress(self, mode, data):
                if data == b'2222' and mode == 2:
                    compressed.set()
                return data

        class Connection(io.BytesIO):
            def setsockopt(self, *args):
                pass

            def shutdown(self, *args):
                pass

            def sendall(self, raw):
                wire.append(raw)

            def makefile(self, mode):
                return self

            def readline(self):
                if len(wire) == 4 and ahead:
                    self_test.assertTrue(compressed.wait(timeout=2))
                    self_test.assertEqual(prepared, [1, 2])
                    self_test.assertEqual(len(wire), 4)
                return super().readline()

        def pairs():
            for n in (1, 2, 3):
                raw = bytes([48+n])*4
                prepared.append(n)
                depth = b"x" + raw[1:]
                pixels = (raw, depth)
                if overlap:
                    pair = PendingCameraPair(pixels, workers, recorded.append, timing=True)
                else:
                    pair = [(p, hashlib.sha256(p).digest()) for p in pixels]
                yield "live", n, n*10, pair, None

        def barrier():
            barriers.append(prepared[-1])
            return dict(frame=barriers[-1])

        def consume(reply, pair, ack):
            accepted.append((reply["frame"], pair[0][0], reply["nx_metric"]["frame"]))
            return True

        self_test = self
        messages = []
        for n in (1, 2, 3):
            identity = dict(seq=n, frame=n, source_ns=n*10)
            messages.extend([identity, dict(identity, scene=dict(frame=n), duration_ns=1, nx_end_ns=n)])
        response = "".join(json.dumps(m)+"\n" for m in messages).encode()
        with TemporaryDirectory() as root, patch("m12_1b_transport.Codec", FakeCodec):
            args = SimpleNamespace(width=1, height=1, mode=2, bind="", target="", port=1,
                                   live_planner=True, active_metric=True, parallel_compression=True,
                                   camera_timing=True, library=None, output=Path(root) / "trace")
            expected = None
            for ahead, overlap in ((False, False), (True, False), (True, True)):
                stop, compressed = threading.Event(), threading.Event()
                prepared, accepted, barriers, wire, recorded = [], [], [], [], []
                with ThreadPoolExecutor(max_workers=2) as workers, patch(
                        "socket.create_connection", return_value=Connection(response)):
                    send_pairs(args, pairs(), consume, metric_barrier=barrier,
                               prefetch_stop=stop if ahead else None)
                self.assertEqual([p[0][0] for p in recorded], [b"1111", b"2222", b"3333"] if overlap else [])
                self.assertEqual(barriers, [1, 2, 3])
                self.assertEqual(accepted, [(1, b'1111', 1), (2, b'2222', 2), (3, b'3333', 3)])
                expected = expected or wire
                self.assertEqual(expected, wire)
                self.assertEqual(stop.is_set(), ahead)
                for row in json.loads(args.output.read_text()):
                    self.assertEqual("host_hash" in row, overlap)
                    self.assertEqual("host_ready_wait_ns" in row, ahead)
                    self.assertEqual(row["start_to_ack_ns"], sum(row["compress_ns"]) +
                                     row.get("host_ready_wait_ns", 0) + row["send_to_verified_ack_ns"])
