"""Paired 2K transport timing, with byte-exact ARM64 restoration and optional perception."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes as c
import gzip
import hashlib
import json
import os
from pathlib import Path
import resource
import socket
import struct
import threading
import time

BYTES = 2560 * 1536 * 4
HEADER = struct.Struct("!IQQQII32s32s")
METRIC_BARRIER_BYTES = 262144
ACTIVE_METRIC = 6
ACTIVE_RGB_HALVES = 7
FIRST_LENGTH = struct.Struct("!I")


def now():
    return time.monotonic_ns()


class CameraScheduler:
    """One Linux counter file per executing thread, closed after both pools join."""
    def __init__(self, stack):
        self.files = stack.enter_context(ExitStack())
        self.local = threading.local()
        self.lock = threading.Lock()

    def sample(self):
        if not hasattr(self.local, "stream"):
            with self.lock:
                self.local.stream = self.files.enter_context(open("/proc/thread-self/schedstat", "rb", buffering=0))
        fields = os.pread(self.local.stream.fileno(), 96, 0).split()
        if len(fields) != 3 or not fields[1].isdigit():
            raise ValueError("invalid camera scheduler counter")
        usage = resource.getrusage(resource.RUSAGE_THREAD)
        return int(fields[1]), usage.ru_nvcsw, usage.ru_nivcsw


class ThreadTiming:
    """Measure one stage on its executing thread, including a pool worker."""
    def __init__(self, scheduler=None):
        self.tid = threading.get_native_id()
        self.scheduler = scheduler
        self.start = now()
        self.cpu = time.thread_time_ns()
        if scheduler:
            self.before = scheduler.sample()

    def finish(self):
        if self.scheduler:
            after = self.scheduler.sample()
        cpu_ns = time.thread_time_ns() - self.cpu
        end_ns = now()
        if threading.get_native_id() != self.tid:
            raise ValueError("timing crossed camera threads")
        result = dict(tid=self.tid, begin_ns=self.start, end_ns=end_ns, cpu_ns=cpu_ns)
        if self.scheduler:
            changes = [b-a for a, b in zip(self.before, after, strict=True)]
            if min(changes) < 0:
                raise ValueError("camera scheduler counter reversed")
            result.update(runqueue_ns=changes[0], voluntary=changes[1], involuntary=changes[2])
        return result


class InferenceTiming:
    """Observe existing detector boundaries without re-running any detector stage."""
    def __init__(self, scheduler):
        self.scheduler = scheduler
        self.trace = {}

    def measure(self, name, function, value):
        timer = ThreadTiming(self.scheduler)
        result = function(value)
        self.trace[name] = timer.finish()
        return result


def timed_compress(codec, mode, data, scheduler=None):
    timer = ThreadTiming(scheduler)
    packed = codec.compress(mode, data)
    return packed, timer.finish()


class PendingCameraPair:
    """Hash immutable originals concurrently with compression of the same bytes."""
    def __init__(self, pixels, pool, record, *, timing=False, scheduler=None):
        if len(pixels) != 2 or any(type(raw) is not bytes for raw in pixels):
            raise ValueError("expected two immutable camera originals")
        self.pixels = tuple(pixels)
        self.record = record

        def digest(raw):
            timer = ThreadTiming(scheduler) if timing else None
            result = hashlib.sha256(raw).digest()
            return result, timer.finish() if timer else None

        self.jobs = [pool.submit(digest, raw) for raw in self.pixels]

    def finish(self):
        hashes = [job.result() for job in self.jobs]
        pair = [(raw, result[0]) for raw, result in zip(self.pixels, hashes, strict=True)]
        self.record(pair)
        return pair, dict(rgb=hashes[0][1], depth=hashes[1][1])


def send_metric_barrier(conn, barrier):
    meta = json.dumps(barrier(), allow_nan=False).encode()
    if len(meta) > METRIC_BARRIER_BYTES:
        raise ValueError("metric barrier size")
    conn.sendall(meta + b"\n")


def read_metric_barrier(stream):
    message = stream.readline(METRIC_BARRIER_BYTES + 2)
    if not message.endswith(b"\n") or len(message) > METRIC_BARRIER_BYTES + 1:
        raise ValueError("invalid metric barrier length")
    return json.loads(message)


class Codec:
    def __init__(self, library, size=BYTES, *, output=None):
        self.lib = c.CDLL(str(library.resolve()))
        if size != BYTES or hasattr(self.lib, "strata_zstd_frame_bytes"):
            self.lib.strata_zstd_frame_bytes.restype = c.c_size_t
            if self.lib.strata_zstd_frame_bytes() != size:
                raise ValueError("codec frame size mismatch")
        self.size = size
        self.lib.strata_zstd_create.restype = c.c_void_p
        self.lib.strata_zstd_destroy.argtypes = [c.c_void_p]
        self.lib.strata_zstd_bound.restype = c.c_size_t
        self.lib.strata_zstd_compress.argtypes = [
            c.c_void_p, c.c_int, c.c_int, c.c_void_p, c.c_size_t, c.c_void_p, c.c_size_t,
        ]
        self.lib.strata_zstd_compress.restype = c.c_size_t
        self.lib.strata_zstd_decompress.argtypes = [
            c.c_void_p, c.c_int, c.c_void_p, c.c_size_t, c.c_void_p, c.c_size_t,
        ]
        self.external_output = output is not None
        if self.external_output:
            if memoryview(output).nbytes != size:
                raise ValueError("codec output size mismatch")
            self.output = (c.c_char * size).from_buffer(output)
        else:
            self.output = c.create_string_buffer(size)
        self.context = self.lib.strata_zstd_create()
        if not self.context:
            raise RuntimeError("codec context allocation")
        self.packed = c.create_string_buffer(self.lib.strata_zstd_bound())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.lib.strata_zstd_destroy(self.context)
        if self.external_output:
            self.output = None  # Drop the exported view before its mapping closes.

    def compress(self, mode, data):
        if mode == 3:
            return data
        used = self.lib.strata_zstd_compress(self.context, mode, 1, data, len(data),
                                             self.packed, len(self.packed))
        if not used:
            raise ValueError("compression failed")
        return self.packed[:used]

    def _decode(self, mode, source, length):
        a = now()
        if mode == 3:
            if length != self.size:
                raise ValueError("raw wire size mismatch")
            c.memmove(self.output, source, length)
            code = 0
        else:
            code = self.lib.strata_zstd_decompress(self.context, mode, source, length, self.output, self.size)
        b = now()
        if code:
            raise ValueError("lossless restoration failed")
        return b - a

    def decompress(self, mode, source, length, sha):
        duration = self._decode(mode, source, length)
        if hashlib.sha256(memoryview(self.output)).digest() != sha:
            raise ValueError("lossless restoration failed")
        return duration


class RGBHalves:
    """Two independent row-aligned Zstd frames, one original exposure digest."""
    def __init__(self, stack, library, width, height, *, prefix_hash=False, timing=False, scheduler=None):
        if (width, height) != (960, 576):
            raise ValueError("split RGB requires 960x576")
        self.half = width*height*2
        self.prefix_hash = prefix_hash
        self.timing = timing
        self.scheduler = scheduler
        self.top, self.bottom = [stack.enter_context(Codec(Path(library), self.half)) for _ in range(2)]
        self.pool = stack.enter_context(ThreadPoolExecutor(max_workers=2))

    def compress(self, mode, data):
        if mode != 2 or len(data) != 2*self.half:
            raise ValueError("split RGB format")
        future = self.pool.submit(self.bottom.compress, mode, data[self.half:])
        first = self.top.compress(mode, data[:self.half])
        return b"".join((FIRST_LENGTH.pack(len(first)), first, future.result()))

    def _restore(self, codec, ptr, size, received):
        timer = ThreadTiming(self.scheduler) if self.timing else None
        cost = codec._decode(2, ptr, size)
        trace = dict(received_ns=received, size=size, decode=timer.finish()) if timer else None
        prefix = None
        if self.prefix_hash and codec is self.top:
            # Freeze the exact bytes that are hashed. Do not export a view
            # of the codec's reusable workspace to the inference owner.
            timer = ThreadTiming(self.scheduler) if self.timing else None
            top = bytes(codec.output)
            prefix = top, hashlib.sha256(top)
            if timer:
                trace["prefix"] = timer.finish()
        return cost, prefix, trace

    def read(self, stream, buffer, total):
        # Start the first half as soon as its last byte has arrived.
        if total <= FIRST_LENGTH.size or total > len(buffer):
            raise ValueError("split RGB size")
        header = stream.read(FIRST_LENGTH.size)
        if len(header) != FIRST_LENGTH.size:
            raise EOFError("partial split RGB header")
        first, = FIRST_LENGTH.unpack(header)
        second = total - FIRST_LENGTH.size - first
        if not (0 < first <= len(self.top.packed) and 0 < second <= len(self.bottom.packed)):
            raise ValueError("split RGB boundaries")
        jobs = []
        for codec, start, size in ((self.top, 0, first), (self.bottom, first, second)):
            if stream.readinto(memoryview(buffer)[start:start+size]) != size:
                raise EOFError("partial split RGB payload")
            # The codec takes a void pointer and an explicit length. Keep the
            # buffer pinned for the worker without creating a ctypes array
            # type for each distinct compressed length.
            ptr = c.byref(c.c_ubyte.from_buffer(buffer, start))
            jobs.append(self.pool.submit(self._restore, codec, ptr, size, now() if self.timing else None))
        return jobs

    def restored(self, jobs, digest, timing=None):
        (first, prefix, top_trace), (second, _, bottom_trace) = [job.result() for job in jobs]
        timer = ThreadTiming(self.scheduler) if self.timing else None
        if prefix is None:
            raw = b"".join((self.top.output, self.bottom.output))
            checksum = hashlib.sha256(raw)
        else:
            top, state = prefix
            raw = b"".join((top, self.bottom.output))
            checksum = state.copy()
            checksum.update(memoryview(raw)[self.half:])
        if checksum.digest() != digest:
            raise ValueError("lossless split RGB restoration failed")
        if timer and timing is not None:
            timing.update(halves=[top_trace, bottom_trace], verify=timer.finish())
        return raw, [first, second], now()


def archive(trials, count, width=2560, height=1536):
    for path in trials:
        with (path / "metric-pairs.jsonl").open() as stream:
            valid = [row for line in stream if "rgb" in (row := json.loads(line)) and "depth" in row]
        if len(valid) < count:
            raise ValueError(f"not enough archived pairs: {path}")
        for i in range(count):
            row = valid[i * (len(valid)-1) // (count-1)] if count > 1 else valid[len(valid)//2]
            pair = []
            for kind in ("rgb", "depth"):
                entry = row[kind]
                path_to_raw = path / entry["path"]
                raw = gzip.decompress(path_to_raw.read_bytes())
                sha = bytes.fromhex(entry["sha256"])
                if ((entry.get("width", 2560), entry.get("height", 1536)) != (width, height)
                        or len(raw) != width * height * 4 or hashlib.sha256(raw).digest() != sha):
                    raise ValueError(f"bad archived {kind}: {path_to_raw}")
                pair.append((raw, sha))
            yield path.parent.name, row["rgb"]["frame"], row["rgb"]["source_ns"], pair, None


def send(args):
    if args.frames <= 0:
        raise ValueError("at least one archived pair per trial is required")
    send_pairs(args, archive(args.trials, args.frames, args.width, args.height))


def send_pairs(args, pairs, on_reply=None, *, metric_barrier=None, prefetch_stop=None):
    rows = []
    with ExitStack() as stack, socket.create_connection(
            (args.target, args.port), source_address=(args.bind, 0), timeout=15) as conn, conn.makefile("rb") as reply:
        size = args.width * args.height * 4
        codec = stack.enter_context(Codec(args.library,size))
        pool = None
        if getattr(args,"parallel_compression",False):
            second = stack.enter_context(Codec(args.library,size))
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        live = getattr(args,"live_planner",False)
        active = bool(getattr(args, "active_metric", False))
        if active and not (live and metric_barrier and on_reply):
            raise ValueError("Active transport requires live planning and metric evidence")
        if active:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        wire_mode = ACTIVE_METRIC if active else 5 if live else 4 if metric_barrier else args.mode
        split = os.environ.get("STRATADRIVE_M13_RGB_HALF_LIBRARY")
        if active and split:
            if not pool:
                raise ValueError("split RGB requires independent Depth compression")
            codec = RGBHalves(stack, split, args.width, args.height)
            wire_mode = ACTIVE_RGB_HALVES
        timing = getattr(args, "camera_timing", False)
        scheduler = getattr(args, "host_scheduler", None)

        def compress(encoder, mode, data):
            return timed_compress(encoder, mode, data, scheduler) if timing else encoder.compress(mode, data)

        # At most one future exposure is prepared while NX owns the current
        # request. Only the sender accesses the socket and the metric barrier.
        ahead = None
        if prefetch_stop is not None:
            if not active:
                raise ValueError("camera read-ahead requires the Active barrier")
            ahead = stack.enter_context(ThreadPoolExecutor(max_workers=1))
            stack.callback(prefetch_stop.set)  # unblock the camera before joining
        source = iter(pairs)

        def prepare():
            item = next(source, None)
            if item is None:
                return None
            pair = item[3]
            overlap = isinstance(pair, PendingCameraPair)
            if overlap and not (active and ahead and pool):
                raise ValueError("parallel camera hashing requires Active read-ahead")
            color, distance = pair.pixels if overlap else (pair[0][0], pair[1][0])
            start = now()
            pending = pool.submit(compress, second, depth_mode(args.mode), distance) if pool else None
            rgb = compress(codec, args.mode, color)
            rgb_done = now()
            depth = pending.result() if pending else compress(codec, depth_mode(args.mode), distance)
            ready = now()
            hashes = None
            if overlap:
                # Neither the header nor the barrier can leave before both
                # digests and the matching original evidence have succeeded.
                completed, hashes = pair.finish()
                item = (*item[:3], completed, item[4])
            return item, start, rgb, rgb_done, depth, ready, hashes

        batch = prepare()
        seq = 0
        while batch is not None:
            seq += 1
            (trial, frame, source_ns, pair, local_capture), start, rgb, rgb_done, depth, ready, hashes = batch
            send_begin = now() if ahead else ready
            if timing:
                rgb, rgb_cost = rgb
                depth, depth_cost = depth
            conn.sendall(HEADER.pack(wire_mode, seq, frame, source_ns, len(rgb), len(depth), pair[0][1], pair[1][1]))
            conn.sendall(rgb)
            conn.sendall(depth)
            barrier_ns = None
            if active:
                barrier_start = now()
                send_metric_barrier(conn, metric_barrier)
                barrier_ns = now() - barrier_start
            sent = now()
            # Both codecs are idle and the barrier for this frame is immutable.
            following = ahead.submit(prepare) if ahead else None
            msg = json.loads(reply.readline())
            ack = now()
            if (msg["seq"], msg["frame"], msg["source_ns"]) != (seq, frame, source_ns):
                raise ValueError("ack identity")
            if metric_barrier:
                if not active:
                    send_metric_barrier(conn, metric_barrier)
                metric = json.loads(reply.readline())
                if (metric["seq"], metric["frame"], metric["source_ns"]) != (seq, frame, source_ns):
                    raise ValueError("native metric ACK identity")
                msg.update(nx_metric=metric["scene"], nx_metric_ns=metric["duration_ns"],
                           nx_metric_end_ns=metric["nx_end_ns"])
                if "planning_ipc" in metric:
                    msg["planning_ipc"] = metric["planning_ipc"]
                ack = now()
            if on_reply is not None:
                admitted = on_reply(msg, pair, ack)
                if live:
                    conn.sendall((json.dumps([seq,frame,source_ns,admitted])+"\n").encode())
            capture = {} if local_capture is None else {
                "host_tick_ns": local_capture[0],
                "host_callback_ns": local_capture[1],
                "tick_to_verified_ack_ns": ack - local_capture[0],
                "callback_to_verified_ack_ns": ack - local_capture[1],
                "capture_tick_to_callback_ns": local_capture[1] - local_capture[0],
            }
            if timing:
                capture["host_compression"] = dict(rgb=rgb_cost, depth=depth_cost)
                if hashes:
                    capture["host_hash"] = hashes
            if ahead:
                capture["host_ready_wait_ns"] = send_begin - ready
            rows.append(dict(trial=trial, mode=args.mode, rgb_bytes=len(rgb),
                             depth_bytes=len(depth), compress_ns=[rgb_done-start, ready-rgb_done],
                             host_send_start_ns=start, host_metric_barrier_ns=barrier_ns,
                             send_ns=sent-send_begin, send_to_verified_ack_ns=ack-send_begin,
                             start_to_ack_ns=ack-start, **capture, **msg))
            batch = following.result() if following else prepare()
        conn.shutdown(socket.SHUT_WR)
    args.output.write_text(json.dumps(rows, indent=2) + "\n")


def depth_mode(mode):
    return 1 if mode == 2 else mode


def restore_frame(codec, mode, source, size, digest):
    duration = codec.decompress(mode, source, size, digest)
    return duration, now()


def zoom_detections(detector, raw, width, height, full):
    """Supplement a full-view shadow prediction using the center half of the same exposure."""
    from PIL import Image
    from physical_ai.perception.model_diagnostics_v1 import overlaps
    if width % 4 or height % 4:
        raise ValueError("center zoom needs dimensions divisible by four")
    left, top = width//4, height//4
    crop = Image.frombytes('RGBX',(width,height),raw).crop((left,top,3*left,3*top))
    zoom = crop.resize((width,height),Image.Resampling.BILINEAR)
    additional, _ = detector.infer(zoom.tobytes())
    combined = list(full)
    for label, score, box in sorted(additional,key=lambda d: -d[1]):
        x1,y1,x2,y2 = box
        if x1<=1 or y1<=1 or x2>=width-1 or y2>=height-1:
            continue
        mapped = [left+x1/2,top+y1/2,left+x2/2,top+y2/2]
        same_class = [dict(box=b) for k,_,b in combined if k==label]
        if not same_class or max(overlaps(mapped,same_class))<.5:
            combined.append((label,score,mapped))
    return combined


def receive(args):
    candidate = args.candidate_size is not None
    graph = getattr(args, 'cuda_graph', False)
    if graph and not (candidate and args.warmup_samples and args.live_planner and
                      os.environ.get("STRATADRIVE_M13_WALL_ACTIVE") in ("classical", "learned")):
        raise ValueError("CUDA graph requires a warmed Active perception candidate")
    if args.shadow_zoom and not (candidate and args.shadow_detections):
        raise ValueError("center zoom requires shadow candidate detections")
    if candidate and (not args.model or not args.resize or not args.model_sha256 or not args.resize_sha256):
        raise ValueError("candidate requires pinned model and CUDA library")
    if args.model and not candidate and (args.manifest is None or args.resize is None):
        raise ValueError("paired inference requires the manifest and pinned resize library")
    if args.model and not candidate and (args.width, args.height) != (2560, 1536):
        raise ValueError("the legacy inference receiver requires 2K")
    detector = prepare = None
    size = args.width * args.height * 4
    limit = size + 100_000
    with ExitStack() as stack:
        rgb = stack.enter_context(Codec(args.library, size))
        depth = stack.enter_context(Codec(args.library, size))
        if candidate:
            from m12_1c_perception import ProfileDetector, resize_archived
            from m12_image_probe import read_sample

            args.size = args.candidate_size
            args.library, args.library_sha256 = args.resize, args.resize_sha256
            args.mode, args.sha256 = "binding", args.model_sha256
            args.profile, args.preload, args.image_health = False, False, True
            args.engine_sha256 = None
            if args.engine:
                raise ValueError("the candidate receiver uses CUDA ORT")
            detector = ProfileDetector(args, stack)
            if args.warmup_samples:
                samples = json.loads((args.warmup_samples / "samples.json").read_text())
                if not samples:
                    raise ValueError("warmup sample required")
                raw = read_sample(args.warmup_samples, samples[0])
                image = resize_archived(raw, (args.width, args.height))
                for _ in range(12):
                    detector.infer(image)
        elif args.model:
            from m12_1b_perception import infer
            from physical_ai.perception.async_native_2k_v1 import BgraPacket, PinnedNativeBackend
            from physical_ai.perception.contract import FrameIdentity, sha256_file
            from physical_ai.perception.nx_dfine import ResizeFeed, TensorRtDfine

            prepare = ResizeFeed("cuda", args.resize, sha256_file(args.resize))
            stack.callback(prepare.close)
            if args.engine:
                detector = stack.enter_context(TensorRtDfine(args.engine, sha256_file(args.engine)))
            else:
                detector = PinnedNativeBackend(args.model, args.manifest, ort_version="1.32.0").detector
        active = os.environ.get("STRATADRIVE_M13_WALL_ACTIVE", "") in ("classical", "learned")
        isolate = os.environ.get("STRATADRIVE_M13_ISOLATE_PLANNING") == "1"
        if isolate and (os.environ.get("STRATADRIVE_M13_WALL_ACTIVE") != "learned"
                        or not args.live_planner or not args.metric_executable):
            raise ValueError("isolated planning requires Learned Active with native Metric")
        metric = live = remote = None
        if args.metric_executable:
            if not (candidate and args.shadow_detections and (args.width,args.height)==(960,576)):
                raise ValueError("NX metric requires the 960 shadow candidate")
            if isolate:
                from m12_2r.isolated_planning import isolated_planning
                remote = stack.enter_context(isolated_planning(args))
                stack.enter_context(remote.depth_output(depth))
            else:
                from m12_2r.nx_metric_shadow import NativeMetricShadow
                learned = os.environ.get("STRATADRIVE_M13_WALL_ACTIVE") == "learned"
                metric = NativeMetricShadow(args.metric_executable, prefetch_plan=learned, shared_depth=learned)
                stack.callback(metric.close)
        if active and not args.live_planner:
            raise ValueError("Active transport requires live planning")
        split = os.environ.get("STRATADRIVE_M13_RGB_HALF_LIBRARY")
        measure_rgb = os.environ.get("STRATADRIVE_M13_CAMERA_TIMING") == "1"
        scheduler = None
        if os.environ.get("STRATADRIVE_M13_CAMERA_SCHEDSTAT") == "1":
            if not (active and candidate and split and measure_rgb):
                raise ValueError("camera scheduler probe requires timed split Active RGB")
            scheduler = CameraScheduler(stack)
        prefix_hash = os.environ.get("STRATADRIVE_M13_RGB_PREFIX_HASH") == "1"
        halves = RGBHalves(stack, split, args.width, args.height, prefix_hash=prefix_hash,
                           timing=measure_rgb, scheduler=scheduler) if active and split else None
        health_pool = None
        if os.environ.get("STRATADRIVE_M13_PARALLEL_HEALTH") == "1":
            if not (halves and candidate and measure_rgb):
                raise ValueError("concurrent health requires timed split Active RGB")
            health_pool = halves.pool
        if args.live_planner and not remote:
            if not metric:
                raise ValueError("live planning requires native metric input")
            from m12_2r.live_planning import LivePlanning
            live = LivePlanning(args,metric)
            stack.callback(live.close)
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=2))
        rgb_wire = bytearray(limit)
        depth_wire = bytearray(limit)
        rgb_ptr = (c.c_ubyte * limit).from_buffer(rgb_wire)
        depth_ptr = (c.c_ubyte * limit).from_buffer(depth_wire)
        server = stack.enter_context(socket.create_server((args.bind, args.port), backlog=1))
        server.settimeout(args.accept_timeout)
        print("ready", flush=True)
        conn, peer = server.accept()
        with conn, conn.makefile("rb") as stream:
            if peer[0] != args.target:
                raise ValueError("unexpected test peer")
            conn.settimeout(15)
            if active:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            expected = 1
            while header := stream.read(HEADER.size):
                mode, seq, frame, source_ns, rgb_size, depth_size, rgb_sha, depth_sha = HEADER.unpack(header)
                if ((mode in (5, ACTIVE_METRIC, ACTIVE_RGB_HALVES)) != bool(live or remote)
                        or (mode in (ACTIVE_METRIC, ACTIVE_RGB_HALVES)) != active
                        or (mode == ACTIVE_RGB_HALVES) != bool(halves)):
                    raise ValueError("live planning transport profile mismatch")
                wants_metric = mode in (4, 5, ACTIVE_METRIC, ACTIVE_RGB_HALVES)
                if wants_metric != bool(metric or remote):
                    raise ValueError("metric transport profile mismatch")
                if wants_metric:
                    mode = 2
                if not (seq == expected and mode in (0, 1, 2, 3) and
                        0 < rgb_size <= limit and 0 < depth_size <= limit):
                    raise ValueError("invalid transport frame")
                expected += 1
                start = now()
                if halves:
                    jobs = halves.read(stream, rgb_wire, rgb_size)
                elif stream.readinto(memoryview(rgb_wire)[:rgb_size]) != rgb_size:
                    raise EOFError("partial RGB")
                rgb_received = now()
                if not halves:
                    first = pool.submit(restore_frame, rgb, mode, rgb_ptr, rgb_size, rgb_sha)
                if stream.readinto(memoryview(depth_wire)[:depth_size]) != depth_size:
                    raise EOFError("partial Depth")
                depth_received = now()
                if remote:
                    second = pool.submit(remote.restore_depth, (seq, frame, source_ns), depth,
                                         depth_mode(mode), depth_ptr, depth_size, depth_sha)
                else:
                    second = pool.submit(restore_frame, depth, depth_mode(mode), depth_ptr, depth_size, depth_sha)
                # RGB inference can overlap Depth restoration and arrival of
                # the original pose/physics barrier. Metric still requires both.
                if halves:
                    rgb_timing = {} if measure_rgb else None
                    raw, costs, rgb_restored = halves.restored(jobs, rgb_sha, rgb_timing)
                    rgb_restore_ns = max(costs)
                else:
                    rgb_restore_ns, rgb_restored = first.result()
                if not active:
                    depth_restore_ns, depth_restored = second.result()
                ready = now()
                result = dict(seq=seq, frame=frame, source_ns=source_ns, rx_ns=[rgb_received-start, depth_received-rgb_received],
                              rx_to_rgb_ready_ns=ready-start)
                if candidate:
                    if halves:
                        result["rgb_half_restore_ns"] = costs
                        if rgb_timing is not None:
                            result["rgb_restore_timing"] = rgb_timing
                    else:
                        raw = bytes(rgb.output)
                    probe = InferenceTiming(scheduler) if scheduler else None
                    detections, stages = detector.infer(raw, measure=probe.measure if probe else None,
                                                        health_pool=health_pool)
                    if probe:
                        result["inference_timing"] = probe.trace
                    if health_pool:
                        result["parallel_health"] = True
                    if args.shadow_zoom:
                        zoom_start = now()
                        detections = zoom_detections(detector,raw,args.width,args.height,detections)
                        result['shadow_zoom_ns'] = now()-zoom_start
                    result["inference_stages_ns"] = stages
                    if graph:
                        result["cuda_graph"] = True
                    if args.shadow_detections:
                        result.update(model_sha256=args.model_sha256, detections=detections,
                                      rgb_sha256=rgb_sha.hex(), depth_sha256=depth_sha.hex())
                elif detector is not None:
                    packet = BgraPacket(FrameIdentity(42, 1, frame, source_ns), bytes(rgb.output), ready)
                    result["inference_stages_ns"] = infer(prepare, detector, packet)
                if active:
                    result["nx_inference_end_ns"] = now()
                    depth_restore_ns, depth_restored = second.result()
                    barrier_start = now()
                    barrier = read_metric_barrier(stream)
                    result["nx_metric_barrier_wait_ns"] = now() - barrier_start
                result.update(restore_ns=[rgb_restore_ns, depth_restore_ns],
                              rx_to_pair_ns=max(rgb_restored, depth_restored)-start)
                result["nx_begin_ns"] = start
                result["nx_result_ns"] = now()
                conn.sendall((json.dumps(result)+"\n").encode())
                if remote:
                    verdict = remote.ingest(barrier, result)
                    conn.sendall((json.dumps(verdict)+"\n").encode())
                    admission = json.loads(stream.readline(256))
                    remote.acknowledge([seq, frame, source_ns], admission)
                    continue
                if metric:
                    if not active:
                        barrier = read_metric_barrier(stream)
                    start = now()
                    scene = metric.ingest(barrier, result, memoryview(depth.output).cast("B"), overlapping=bool(live))
                    end = now()
                    if active:
                        live.admit_metric(frame, source_ns, scene, end)
                    conn.sendall((json.dumps(dict(seq=seq,frame=frame,source_ns=source_ns,
                                                 duration_ns=end-start,nx_end_ns=end,scene=scene))+"\n").encode())
                    if live:
                        admission = json.loads(stream.readline(256))
                        if (not isinstance(admission, list) or len(admission) != 4 or
                                admission[:3] != [seq,frame,source_ns] or type(admission[3]) is not bool):
                            raise ValueError("Host metric admission identity")
                        live.host_ack = (frame,source_ns,admission[3],now())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(required=True)
    for name, action in (("send", send), ("receive", receive)):
        p = modes.add_parser(name)
        p.add_argument("library", type=Path)
        p.add_argument("bind")
        p.add_argument("target")
        p.add_argument("port", type=int)
        p.add_argument("--width", type=int, default=2560)
        p.add_argument("--height", type=int, default=1536)
        if name == "send":
            p.add_argument("output", type=Path)
            p.add_argument("trials", nargs="+", type=Path)
            p.add_argument("--mode", type=int, choices=(0, 1, 2, 3), default=1)
            p.add_argument("--frames", type=int, default=3)
        else:
            p.add_argument("--candidate-size", type=int)
            p.add_argument("--cuda-graph", action="store_true")
            p.add_argument("--accept-timeout", type=int, default=10)
            p.add_argument("--shadow-detections", action="store_true")
            p.add_argument("--live-planner",nargs=4,metavar=("RUN_DIRECTORY","NATIVE_PLANNER","MANIFEST","ROUTE"))
            p.add_argument("--metric-executable", type=Path)
            p.add_argument("--shadow-zoom", action="store_true")
            p.add_argument("--warmup-samples", type=Path)
            p.add_argument("--model-sha256")
            p.add_argument("--resize-sha256")
            for item in ("model", "manifest", "engine", "resize"):
                p.add_argument(f"--{item}", type=Path)
        p.set_defaults(action=action)
    args = cli.parse_args()
    if not (1 <= args.width <= 2560 and 1 <= args.height <= 1536):
        cli.error("invalid camera dimensions")
    args.action(args)


if __name__ == "__main__":
    main()
