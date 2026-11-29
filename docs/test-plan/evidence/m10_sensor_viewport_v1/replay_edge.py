"""Compare the frozen border candidate with the registered detector on labelled and live images."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import time
from statistics import median

from edge_consensus import apply
from endurance_recording_v1 import RawReader
from m10_screen_view_schedules import prior, sites
from quality_latency import score_run, tiles, unpack
from quality_shadow_v1 import detector, predict


def run(live, output):
    trace = Path(
        "docs/test-plan/evidence/m10_quality_pipeline_v4/batch-quality-frames.json.gz"
    )
    reference = json.loads(gzip.decompress(trace.read_bytes()))
    summary = {
        "policy_sha256": hashlib.sha256(
            Path(__file__).with_name("edge_consensus.py").read_bytes()
        ).hexdigest(),
        "sites": {},
    }
    times = []
    with detector([0, 1, 3, 5, 7, 9], True, True, True, True) as (model, spec):
        prepare = model.views.prepare
        observations = []

        def capture(image):
            base, new, obs = prepare(image)
            observations[:] = obs
            return base, new, obs

        model.views.prepare = capture

        def adjust(ds):
            start = time.perf_counter_ns()
            boxes = apply(ds, observations)
            times.append((time.perf_counter_ns() - start) / 1e6)
            return boxes

        r = json.loads((live / "result.json").read_bytes())
        if spec != r["quality_binding"]:
            raise ValueError("different detector")
        images = {im["frame"]: im for im in r["raw"]}
        reader = RawReader(live)
        counts = Counter()
        changed_frames = []
        try:
            for row in r["inference"]:
                f = row["renderer_frame"]
                ds = predict(model, reader.read(images[f]))["detections"]
                if ds != row["detections"]:
                    raise ValueError(f"live replay mismatch at {f}")
                boxes = adjust(ds)
                counts[str(len(ds)) + "->" + str(len(boxes))] += 1
                if ds != boxes:
                    changed_frames.append(dict(frame=f, before=ds, after=boxes))
        finally:
            reader.close()
        summary["live_counts"] = dict(counts)
        summary["live_changes"] = changed_frames
        output.write_text(json.dumps(summary, indent=2) + "\n")
        print("live", dict(counts), flush=True)
        runs = sites()
        for name in [*prior.DEV, *(k for k in runs if k not in prior.DEV)]:
            folder = runs[name]
            rows = []
            changed = []
            for img, ref in zip(
                json.loads((folder / "images.json").read_bytes())["frames"],
                reference[name],
                strict=True,
            ):
                pixels = unpack(folder / "dataset", img["rgb_raw"], 2560, 1536)
                rgb = model.decode(pixels)
                key = hashlib.sha256(rgb.tobytes()).hexdigest()
                ds, _ = model.predict(rgb)
                if ds != ref["base"] or key != img["rgb_sha256"] or key != ref["rgb"]:
                    raise ValueError(f"registered baseline mismatch at {name} {key}")
                boxes = adjust(ds)
                rows.append(dict(rgb=key, base=boxes, new={}))
                if boxes != ds:
                    changed.append(dict(rgb=key, before=ds, after=boxes))
            score = score_run(folder, rows, tiles.cycle.OFF)[0]
            summary["sites"][name] = dict(
                development=name in prior.DEV,
                images=len(rows),
                changed=changed,
                passed=score["passed"],
                card=score["card"],
            )
            summary["postprocess_median_ms"] = median(times)
            output.write_text(json.dumps(summary, indent=2) + "\n")
            print(
                name, len(changed), score["passed"], score["card"]["micro"], flush=True
            )
            if name in prior.DEV and not score["passed"]:
                break


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("live", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    run(args.live, args.output)
