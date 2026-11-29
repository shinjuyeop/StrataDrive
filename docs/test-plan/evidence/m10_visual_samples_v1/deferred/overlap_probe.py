"""Alternating same-image A/B. Start the unchanged full-frame YOLOX call after the batch completes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from endurance_recording_v1 import RawReader
from quality_shadow_v1 import detector, predict, LIBRARY
from quality_latency_cuda import CropInput
import quality_views


@contextmanager
def prefetch(model, spare, pool):
    view = model.views
    batch_infer = view.batch.infer
    original = quality_views.yolo_raw
    source = SimpleNamespace(crops=spare)
    full = (0, 0, 2560, 1536)
    result = None

    def batch(crops, windows):
        nonlocal result
        outputs = batch_infer(crops, windows)
        spare.pixels = crops.pixels
        result = pool.submit(original, source, model.yolo, full)
        return outputs

    def yolo(views, backend, rect):
        if tuple(rect) == full and backend is model.yolo:
            return result.result()
        return original(views, backend, rect)

    with (
        patch.object(view.batch, "infer", batch),
        patch.object(quality_views, "yolo_raw", yolo),
    ):
        try:
            yield
        finally:
            if result is not None:
                result.result()


def main(run, target, archive):
    renderer = run / "capture/paired/renderer"
    recorded = json.loads((renderer / "result.json").read_bytes())
    images = {r["frame"]: r for r in recorded["raw"]}
    choices = recorded["inference"]
    reader = RawReader(archive or renderer)
    rows = []
    try:
        with (
            detector([0, 1, 3, 5, 7, 9], True, True, True) as (model, _),
            CropInput(LIBRARY) as spare,
            ThreadPoolExecutor(1) as pool,
        ):
            for i in np.linspace(0, len(choices) - 1, min(len(choices), 64), dtype=int):
                entry = choices[i]
                image = images[entry["renderer_frame"]]
                if archive is not None:
                    image = dict(image, archive=image["archive"] + ".gz")
                raw = reader.read(image)
                row = dict(frame=entry["renderer_frame"])
                for name in (
                    ("serial", "early") if len(rows) % 2 == 0 else ("early", "serial")
                ):
                    if name == "early":
                        with prefetch(model, spare, pool):
                            begin = time.monotonic_ns()
                            value = predict(model, raw)
                            duration = time.monotonic_ns() - begin
                    else:
                        begin = time.monotonic_ns()
                        value = predict(model, raw)
                        duration = time.monotonic_ns() - begin
                    if value["detections"] != entry["detections"]:
                        raise ValueError(
                            (entry["renderer_frame"], name, "box mismatch")
                        )
                    row[name] = duration / 1e6
                rows.append(row)
    finally:
        reader.close()
    target.write_text(
        json.dumps(
            dict(
                frames=rows,
                warmed_median_ms={
                    key: float(np.median([r[key] for r in rows[4:]]))
                    for key in ("early", "serial")
                },
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--archive", type=Path, help="directory of sealed raw-camera tar.gz shards"
    )
    a = p.parse_args()
    main(a.run, a.output, a.archive)
