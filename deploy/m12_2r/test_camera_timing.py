import csv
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
from audit_camera_transition import audit
from m12_1b_transport import ACTIVE_RGB_HALVES, FIRST_LENGTH, HEADER, RGBHalves, send_pairs
from runtime_sample import cpu_samples


class CameraTimingTest(unittest.TestCase):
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
                self.output = zlib.decompress(bytes(ptr))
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
                for bad in (0, size, size-4):
                    with self.assertRaises(ValueError):
                        decoder.read(io.BytesIO(FIRST_LENGTH.pack(bad)), bytearray(size), size)
                with self.assertRaises(EOFError):
                    decoder.read(io.BytesIO(wire[1][:-1]), bytearray(size), size)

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
                for enabled in (False, True):
                    args.parallel_compression, args.camera_timing = parallel, enabled
                    wire = bytearray()
                    with patch("socket.create_connection", return_value=Connection()):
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
                            self.assertLessEqual(row["host_send_start_ns"], part["begin_ns"])
                            self.assertLessEqual(part["end_ns"], row["host_send_start_ns"] + sum(row["compress_ns"]))
                            self.assertGreaterEqual(part["cpu_ns"], 0)

    def test_original_callback_precedes_preparation(self):
        with patch.dict(sys.modules, shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import WallShadow

        image = SimpleNamespace(frame=7, timestamp=.07, width=960, height=576, fov=90.,
                                transform=SimpleNamespace(get_inverse_matrix=lambda: []), raw_data=bytes(960*576*4))
        for flag in ("0", "1"):
            with TemporaryDirectory() as root, patch.dict(os.environ, STRATADRIVE_M13_CAMERA_TIMING=flag):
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
                yield "live", n, n*10, [(raw, hashlib.sha256(raw).digest())]*2, None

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
            for ahead in (False, True):
                stop, compressed = threading.Event(), threading.Event()
                prepared, accepted, barriers, wire = [], [], [], []
                with patch("socket.create_connection", return_value=Connection(response)):
                    send_pairs(args, pairs(), consume, metric_barrier=barrier,
                               prefetch_stop=stop if ahead else None)
                self.assertEqual(barriers, [1, 2, 3])
                self.assertEqual(accepted, [(1, b'1111', 1), (2, b'2222', 2), (3, b'3333', 3)])
                expected = expected or wire
                self.assertEqual(expected, wire)
                self.assertEqual(stop.is_set(), ahead)
                for row in json.loads(args.output.read_text()):
                    self.assertEqual("host_ready_wait_ns" in row, ahead)
                    self.assertEqual(row["start_to_ack_ns"], sum(row["compress_ns"]) +
                                     row.get("host_ready_wait_ns", 0) + row["send_to_verified_ack_ns"])
