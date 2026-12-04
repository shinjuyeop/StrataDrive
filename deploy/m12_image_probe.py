"""Stage sealed CARLA RGB samples and compare native D-FINE CUDA runs."""
import argparse
from collections import Counter
import ctypes
import gzip
import hashlib
import json
from pathlib import Path
import resource
import shutil
import time
import zlib

from physical_ai.perception.async_native_2k_v1 import (
    BgraPacket, HEIGHT, PinnedNativeBackend, WIDTH,
)
from physical_ai.perception.camera_resolution_v1 import NativeFrame, decode
from physical_ai.perception.contract import FrameIdentity
from physical_ai.perception.yolox import iou
import numpy as np
import onnxruntime as ort
from PIL import __version__ as pillow_version


def digest(data):
    return hashlib.sha256(data).hexdigest()


def distribution(values):
    values = np.asarray(values, dtype=float) / 1e6
    return dict(samples=len(values), mean=float(values.mean()),
                p50=float(np.percentile(values, 50)), p95=float(np.percentile(values, 95)),
                p99=float(np.percentile(values, 99)), max=float(values.max()))


def stage(args):
    args.output.mkdir()
    samples = []
    for trial in args.trials:
        rows = [row for line in (trial / "metric-pairs.jsonl").open()
                if "rgb" in (row := json.loads(line))]
        if len(rows) < args.frames:
            raise ValueError(f"too few RGB rows in {trial}")
        for i in np.linspace(0, len(rows) - 1, args.frames, dtype=int):
            row = rows[i]
            rgb = row["rgb"]
            name = f"{len(samples):04d}.bgra.gz"
            path = trial / rgb["path"]
            with gzip.open(path, "rb") as source:
                raw = source.read()
            if len(raw) != HEIGHT * WIDTH * 4 or digest(raw) != rgb["sha256"]:
                raise ValueError(f"wrong original RGB bytes in {path}")
            shutil.copyfile(path, args.output / name)
            samples.append(dict(file=name, sha256=rgb["sha256"], trial=trial.parent.name,
                                frame=rgb["frame"], source_ns=rgb["source_ns"],
                                recorded=row["detections"]))
    (args.output / "samples.json").write_text(json.dumps(samples, indent=2) + "\n")


def read_sample(folder, sample):
    path = folder / sample["file"]
    if sample.get("encoding") == "zlib-1":
        packed = path.read_bytes()
        if digest(packed) != sample["stored_sha256"]:
            raise ValueError("stored sample integrity")
        stream = zlib.decompressobj()
        raw = stream.decompress(packed, HEIGHT * WIDTH * 4 + 1)
        if not stream.eof or stream.unused_data or stream.unconsumed_tail:
            raise ValueError("invalid zlib camera payload")
    else:
        with gzip.open(path, "rb") as file:
            raw = file.read()
    if len(raw) != HEIGHT * WIDTH * 4 or digest(raw) != sample["sha256"]:
        raise ValueError("RGB sample integrity")
    return raw


def inference(detector, sample, raw):
    t0 = time.perf_counter_ns()
    pixels = np.frombuffer(raw, np.uint8).reshape(HEIGHT, WIDTH, 4)
    rgb = pixels[:, :, 2::-1].copy().tobytes()
    identity = FrameIdentity(42, 1, sample["frame"], sample["source_ns"])
    t1 = time.perf_counter_ns()
    feed = detector.prepare(NativeFrame(identity, WIDTH, HEIGHT, rgb))
    t2 = time.perf_counter_ns()
    output = detector.raw(feed)
    t3 = time.perf_counter_ns()
    detections = [(d.class_id, d.score, [v * 4 for v in d.box]) for d in decode(output, 4)]
    t4 = time.perf_counter_ns()
    return rgb, feed, output, detections, (t1 - t0, t2 - t1, t3 - t2, t4 - t3, t4 - t0)


def cuda_profile(detector):
    path = Path(detector.session.end_profiling())
    events = json.loads(path.read_text())
    providers = Counter((event.get("args") or {}).get("provider", "")
                        for event in events if event.get("cat") == "Node")
    providers.pop("", None)
    if not providers["CUDAExecutionProvider"] or providers["CPUExecutionProvider"]:
        raise RuntimeError(f"unexpected node placement {providers}")
    return dict(providers)


def cuda_resources():
    loaded = set()
    for line in Path("/proc/self/maps").read_text().splitlines():
        path = line.split(maxsplit=5)[-1]
        if path.startswith("/") and Path(path).name.startswith(
            ("libcuda", "libcudnn", "libcublas", "libonnxruntime")
        ):
            loaded.add(Path(path).name)
    memory = None
    for library in ("libcudart.so.13", "libcudart.so.12"):
        try:
            runtime = ctypes.CDLL(library)
        except OSError:
            continue
        free, total = ctypes.c_size_t(), ctypes.c_size_t()
        if runtime.cudaMemGetInfo(ctypes.byref(free), ctypes.byref(total)) == 0:
            memory = dict(free_bytes=free.value, total_bytes=total.value)
        break
    return dict(loaded=sorted(loaded), device_memory=memory)


def run(args):
    samples = json.loads((args.samples / "samples.json").read_text())
    if args.limit:
        samples = samples[:args.limit]
    if not samples:
        raise ValueError("no input frames")
    init = time.perf_counter_ns()
    backend = PinnedNativeBackend(
        args.model, args.manifest, ort_version=args.ort,
        profile_prefix=args.output.parent / "ort-profile" if args.profile else None,
    )
    detector = backend.detector
    init_ms = (time.perf_counter_ns() - init) / 1e6
    records = []
    cold = None
    for sample in samples:
        rgb, feed, output, detections, stages = inference(detector, sample, read_sample(args.samples, sample))
        if cold is None:
            cold = [x / 1e6 for x in stages]
        records.append(dict(
            source=sample["sha256"], trial=sample["trial"], frame=sample["frame"],
            rgb=digest(rgb), tensor=digest(feed["images"].tobytes()),
            target_sizes=feed["orig_target_sizes"].tolist(),
            raw={key: value.tolist() for key, value in output.items()}, detections=detections,
            recorded=sample["recorded"],
        ))
    first = samples[0]
    original = FrameIdentity(42, 1, first["frame"], first["source_ns"])
    packet = BgraPacket(original, read_sample(args.samples, first), time.monotonic_ns())
    production = backend.infer(packet)
    if ([(d.class_id, d.score, list(d.box)) for d in production.detections] !=
            records[0]["detections"]):
        raise ValueError("runtime backend output differs from staged measurement")
    placement = cuda_profile(detector) if args.profile else None
    timings = []
    warm_begin = warm_end = None
    if args.repeat:
        fixed = [(s, read_sample(args.samples, s)) for s in samples[:3]]
        for i in range(args.warmup):
            inference(detector, *fixed[i % len(fixed)])
        warm_begin = time.perf_counter_ns()
        for i in range(args.repeat):
            timings.append(inference(detector, *fixed[i % len(fixed)])[-1])
        warm_end = time.perf_counter_ns()
    options = detector.session.get_provider_options()["CUDAExecutionProvider"]
    fact = dict(ort=ort.__version__, numpy=np.__version__, pillow=pillow_version,
                provider_registration=ort.get_available_providers(),
                primary_provider=detector.session.get_providers()[0], tf32=options.get("use_tf32"),
                cuda_nodes=placement, runtime_backend_result=True,
                init_ms=init_ms, cold_ms=cold, cuda=cuda_resources(),
                rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                cpu_seconds=resource.getrusage(resource.RUSAGE_SELF).ru_utime +
                resource.getrusage(resource.RUSAGE_SELF).ru_stime)
    if timings:
        names = ("bgra", "preprocess", "inference", "postprocess", "total")
        fact["warmup"] = args.warmup
        fact["warm_window_ns"] = [warm_begin, warm_end]
        fact["timing_ms"] = {name: distribution(values) for name, values in zip(names, zip(*timings))}
        fact["sample_timing_ns"] = timings
    args.output.write_text(json.dumps(dict(runtime=fact, frames=records), allow_nan=False) + "\n")


def compare(args):
    host = json.loads(args.host.read_text())["frames"]
    target = json.loads(args.target.read_text())["frames"]
    if not host or len(host) != len(target):
        raise ValueError("comparison frame counts")
    peak = Counter()
    differences = []
    classes = Counter()
    min_iou = 1.0
    for a, b in zip(host, target):
        keys = ("source", "trial", "frame", "rgb", "tensor", "target_sizes")
        if any(a[key] != b[key] for key in keys):
            raise ValueError(f"input mismatch at {a['trial']} frame {a['frame']}")
        boxes = np.asarray(a["raw"]["boxes"])
        target_boxes = np.asarray(b["raw"]["boxes"])
        scores = np.asarray(a["raw"]["scores"])
        target_scores = np.asarray(b["raw"]["scores"])
        peak["raw_rank_box_px"] = max(peak["raw_rank_box_px"], float(np.max(abs(boxes - target_boxes))))
        peak["raw_rank_score"] = max(peak["raw_rank_score"], float(np.max(abs(scores - target_scores))))
        ranks = np.asarray(a["raw"]["labels"]) != np.asarray(b["raw"]["labels"])
        peak["raw_rank_class_differences"] += int(np.count_nonzero(ranks))
        if ranks.any():
            peak["raw_different_class_max_score"] = max(
                peak["raw_different_class_max_score"],
                float(np.maximum(scores[ranks], target_scores[ranks]).max()),
            )
        archival = [(x["class_id"], x["score"], x["box"]) for x in a["recorded"]]
        if [x[0] for x in archival] != [x[0] for x in a["detections"]]:
            peak["host_recorded_class_or_count_differences"] += 1
        else:
            for original, fresh in zip(archival, a["detections"]):
                peak["host_recorded_box_px"] = max(
                    peak["host_recorded_box_px"], float(np.max(abs(np.asarray(original[2]) - fresh[2]))),
                )
                peak["host_recorded_score"] = max(peak["host_recorded_score"], abs(original[1] - fresh[1]))
        other = list(b["detections"])
        failed = len(a["detections"]) != len(other)
        if [x[0] for x in a["detections"]] != [x[0] for x in other]:
            peak["final_rank_class_frames"] += 1
        for label, score, box in a["detections"]:
            classes[label] += 1
            options = [
                (1 - float(iou(np.asarray(box), np.asarray([cand[2]]))[0]),
                 float(np.max(abs(np.asarray(box) - cand[2]))), abs(score - cand[1]), i)
                for i, cand in enumerate(other) if label == cand[0]
            ]
            if not options:
                failed = True
                continue
            if args.min_iou:
                iou_loss, box_error, score_error, match = min(options)
            else:
                iou_loss, box_error, score_error, match = min(options, key=lambda x: x[1:])
            min_iou = min(min_iou, 1 - iou_loss)
            other.pop(match)
            peak["detection_box_px"] = max(peak["detection_box_px"], box_error)
            peak["detection_score"] = max(peak["detection_score"], score_error)
            if (box_error > args.box_atol or score_error > args.score_atol
                    or 1 - iou_loss < args.min_iou):
                failed = True
        if failed:
            differences.append(dict(trial=a["trial"], frame=a["frame"],
                                    host_count=len(a["detections"]), target_count=len(b["detections"])))
    report = dict(frames=len(host), detections=sum(classes.values()), classes=dict(classes),
                  metrics={**peak, "matched_min_iou": min_iou},
                  differences=differences, passed=not differences)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
    if differences:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("stage")
    prep.add_argument("output", type=Path)
    prep.add_argument("trials", type=Path, nargs="+")
    prep.add_argument("--frames", type=int, default=3)
    prep.set_defaults(action=stage)
    probe = commands.add_parser("run")
    for name in ("model", "manifest", "samples", "output"):
        probe.add_argument(name, type=Path)
    probe.add_argument("--ort", required=True)
    probe.add_argument("--profile", action="store_true")
    probe.add_argument("--limit", type=int)
    probe.add_argument("--repeat", type=int, default=0)
    probe.add_argument("--warmup", type=int, default=10)
    probe.set_defaults(action=run)
    cmp = commands.add_parser("compare")
    for name in ("host", "target", "output"):
        cmp.add_argument(name, type=Path)
    cmp.add_argument("--box-atol", type=float, default=0.05)
    cmp.add_argument("--score-atol", type=float, default=1e-4)
    cmp.add_argument("--min-iou", type=float, default=0.0)
    cmp.set_defaults(action=compare)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
