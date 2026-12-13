"""Compare all raw outputs of the warmed 960x576 FP32 bindings on the NX."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
from time import monotonic_ns

import numpy as np

from m12_1c_perception import ProfileDetector, resize_archived
from m12_image_probe import distribution, read_sample


def compare(args):
    samples = json.loads((args.samples / "samples.json").read_text())
    if len(samples) < 2:
        raise ValueError("multiple independent exposures required")
    profile = dict(model=args.model, sha256=args.model_sha256, size=640, width=960, height=576,
                   mode="binding", library=args.resize, library_sha256=args.resize_sha256,
                   profile=False, preload=False, image_health=True, engine=None)
    durations = {"binding": [], "graph": []}
    with ExitStack() as stack:
        detectors = {name: ProfileDetector(argparse.Namespace(**profile, cuda_graph=name == "graph"), stack)
                     for name in durations}
        first = resize_archived(read_sample(args.samples, samples[0]), (960, 576))
        for detector in detectors.values():
            for _ in range(12):
                detector.infer(first)
        for index, sample in enumerate(samples):
            image = resize_archived(read_sample(args.samples, sample), (960, 576))
            result = {}
            for name, detector in detectors.items():
                feed = detector.feed(image)
                start = monotonic_ns()
                result[name] = detector.raw(feed)
                durations[name].append(monotonic_ns() - start)
            for key, value in result["binding"].items():
                replay = result["graph"][key]
                if (replay.shape != value.shape or replay.dtype != value.dtype or
                        not np.isfinite(value).all() or replay.tobytes() != value.tobytes()):
                    raise ValueError(f"raw output mismatch at sample {index}, tensor {key}")
        return dict(model_sha256=args.model_sha256, resize_sha256=args.resize_sha256,
                    ort=detectors["graph"].version, frames=len(samples), tensors=sorted(result["binding"]),
                    bit_exact=True, inference_ms={name: distribution(t) for name, t in durations.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("model_sha256")
    parser.add_argument("resize", type=Path)
    parser.add_argument("resize_sha256")
    print(json.dumps(compare(parser.parse_args()), indent=2))
