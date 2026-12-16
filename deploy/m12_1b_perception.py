"""Measure selectable 2K D-FINE stages and an original-age bounded 10Hz replay."""

import argparse
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import resource
import threading
import time

import numpy as np

from m12_image_probe import cuda_resources, digest, distribution, read_sample
from physical_ai.perception.async_native_2k_v1 import BgraPacket, MODEL_SHA256, NativeDetection, NativeResult
from physical_ai.perception.camera_resolution_v1 import decode
from physical_ai.perception.contract import FrameIdentity, sha256_file
from physical_ai.perception.nx_dfine import ResizeFeed, TensorRtDfine, pillow_feed


PERIOD_NS = 100_000_000


def _detect(prepare, detector, packet):
    start = time.monotonic_ns()
    feed = prepare(packet)
    prepared = time.monotonic_ns()
    raw = detector.raw(feed)
    inferred = time.monotonic_ns()
    detections = tuple(NativeDetection(d.class_id, d.score, tuple(v * 4 for v in d.box))
                       for d in decode(raw, 4))
    result = NativeResult(packet.identity, detections, 0, prepared - start,
                          inferred - prepared, time.monotonic_ns() - inferred)
    result.validate()
    timing = [result.preprocess_ns, result.inference_ns, result.postprocess_ns,
              time.monotonic_ns() - start]
    return timing, detections, feed, raw


def _boxes(detections):
    return [(d.class_id, d.score, list(d.box)) for d in detections]


def infer_detections(prepare, detector, packet):
    """The live channel sends only validated boxes and stage durations."""
    timing, detections, _, _ = _detect(prepare, detector, packet)
    return timing, _boxes(detections)


def infer(prepare, detector, packet, capture_outputs=False):
    timing, detections, feed, raw = _detect(prepare, detector, packet)
    if not capture_outputs:
        return timing
    rgb = np.frombuffer(packet.bgra, np.uint8).reshape(1536, 2560, 4)[:, :, 2::-1]
    return timing, dict(
        rgb=digest(rgb.tobytes()), tensor=digest(feed["images"].tobytes()),
        target_sizes=feed["orig_target_sizes"].tolist(),
        raw={key: value.tolist() for key, value in raw.items()},
        detections=_boxes(detections),
    )


def pace(infer_payload, fixed, count):
    """Test-only source clock. One active and one latest pending capture."""
    condition = threading.Condition()
    pending = None
    closed = False
    counters = Counter()
    rows = []
    begin = time.monotonic_ns() + PERIOD_NS

    def supply():
        nonlocal pending, closed
        for idx in range(count):
            deadline = begin + idx * PERIOD_NS
            slack = deadline - time.monotonic_ns()
            if slack > 0:
                time.sleep(slack / 1e9)
            with condition:
                if pending is not None:
                    counters["overwritten"] += 1
                pending = (idx, deadline)
                condition.notify()
        with condition:
            closed = True
            condition.notify()

    thread = threading.Thread(target=supply, daemon=True)
    thread.start()
    while True:
        with condition:
            condition.wait_for(lambda: closed or pending is not None)
            if pending is None:
                break
            idx, capture = pending
            pending = None
        acquired = time.monotonic_ns()
        if acquired >= capture + PERIOD_NS:
            counters["stale_before_inference"] += 1
            continue
        timing = infer_payload(idx, capture, acquired, fixed[idx % len(fixed)])
        end = time.monotonic_ns()
        outcome = "in_time" if end < capture + PERIOD_NS else "late"
        counters[outcome] += 1
        rows.append(dict(frame=idx + 1, capture_ns=capture, complete_ns=end,
                         queue_ns=acquired-capture, stages_ns=timing, outcome=outcome))
    thread.join()
    elapsed = time.monotonic_ns() - begin
    if sum(counters.values()) != count:
        raise RuntimeError("paced replay does not balance")
    results = dict(offered=count, completed=len(rows), outcomes=dict(counters),
                   accomplished_hz=len(rows)/(elapsed/1e9), delivered_hz=counters["in_time"]/(elapsed/1e9),
                   deadline_misses=count-counters["in_time"], results=rows)
    if rows:
        results["output_age_ms"] = distribution([r["complete_ns"]-r["capture_ns"] for r in rows])
        results["queue_wait_ms"] = distribution([r["queue_ns"] for r in rows])
    return results


def run(args):
    if min(args.repeat, args.paced, args.warmup) < 0:
        raise ValueError("sample and warmup counts must be nonnegative")
    if (args.engine is None) != (args.engine_sha256 is None):
        raise ValueError("engine and pinned SHA-256 must be supplied together")
    if args.engine and sha256_file(args.model) != MODEL_SHA256:
        raise ValueError("TensorRT comparison requires the sealed D-FINE ONNX")
    if args.resize != "pillow" and (args.library is None or args.library_sha256 is None):
        raise ValueError("opt-in resize requires a pinned library")
    samples = json.loads((args.samples / "samples.json").read_text())
    if not samples:
        raise ValueError("sample set empty")
    with ExitStack() as stack:
        before = time.monotonic_ns()
        if args.engine:
            detector = stack.enter_context(TensorRtDfine(args.engine, args.engine_sha256))
            version = detector.version
        else:
            from physical_ai.perception.async_native_2k_v1 import PinnedNativeBackend

            detector = PinnedNativeBackend(args.model, args.manifest, ort_version=args.ort).detector
            version = args.ort
        prepare = pillow_feed
        if args.resize != "pillow":
            prepare = ResizeFeed(args.resize, args.library, args.library_sha256)
            stack.callback(prepare.close)
        runtime = dict(backend="tensorrt" if args.engine else "ort", resize=args.resize,
                       version=version, init_ms=(time.monotonic_ns()-before)/1e6)
        results = dict(runtime=runtime, frames=[])
        fixed = []
        for i, sample in enumerate(samples):
            bgra = read_sample(args.samples, sample)
            packet = BgraPacket(FrameIdentity(42, 1, sample["frame"], sample["source_ns"]),
                                bgra, time.monotonic_ns())
            timing, outputs = infer(prepare, detector, packet, capture_outputs=True)
            if i == 0:
                runtime["cold_ms"] = [v/1e6 for v in timing]
            if args.compact:
                outputs.pop("raw")
            results["frames"].append(dict(source=sample["sha256"], trial=sample["trial"],
                                          frame=sample["frame"], recorded=sample["recorded"], **outputs))
            if len(fixed) < 3:
                fixed.append(packet)
        if args.repeat or args.paced:
            for idx in range(args.warmup):
                infer(prepare, detector, fixed[idx % len(fixed)])
        if args.repeat:
            start = time.monotonic_ns()
            stages = [infer(prepare, detector, fixed[i % len(fixed)]) for i in range(args.repeat)]
            names = ("preprocess", "inference", "postprocess", "total")
            runtime["timing_ms"] = {name: distribution(values) for name, values in zip(names, zip(*stages))}
            runtime["deadline_misses"] = sum(stage[-1] >= PERIOD_NS for stage in stages)
            runtime["throughput_hz"] = args.repeat / ((time.monotonic_ns() - start) / 1e9)
        if args.paced:
            def infer_payload(idx, capture, acquired, bgra):
                packet = BgraPacket(FrameIdentity(42, 1, idx + 1, capture), bgra, acquired)
                return infer(prepare, detector, packet)

            results["paced"] = pace(infer_payload, [packet.bgra for packet in fixed], args.paced)
        runtime["cuda"] = cuda_resources()
        runtime["rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    args.output.write_text(json.dumps(results, allow_nan=False) + "\n")


def main():
    argp = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "manifest", "samples", "output"):
        argp.add_argument(name, type=Path)
    argp.add_argument("--engine", type=Path)
    argp.add_argument("--engine-sha256")
    argp.add_argument("--ort", default="1.32.0")
    argp.add_argument("--resize", choices=("pillow", "native", "cuda"), default="pillow")
    argp.add_argument("--library", type=Path)
    argp.add_argument("--library-sha256")
    argp.add_argument("--compact", action="store_true", help="omit raw model tensors from the report")
    argp.add_argument("--repeat", type=int, default=0)
    argp.add_argument("--warmup", type=int, default=12)
    argp.add_argument("--paced", type=int, default=0, help="number of 10Hz capture attempts")
    run(argp.parse_args())


if __name__ == "__main__":
    main()
