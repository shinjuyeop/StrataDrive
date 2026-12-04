"""Run the sealed M10 batch-six ONNX on a recorded fixed input tensor."""

import argparse
from pathlib import Path
import time

import numpy as np
import onnxruntime as ort

from m12_image_probe import distribution, digest


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("tensor", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--runs", type=int, default=8)
    args = cli.parse_args()
    if args.runs < 2:
        raise ValueError("one cold and at least one warmed execution required")
    if digest(args.model.read_bytes()) != "0ffea3b6d260b8f8e9f43bf06bebe7bcda1ad3ae631624b1d4714499b1dbf20b":
        raise ValueError("M10 registered six-view model hash mismatch")
    ort.preload_dlls(directory="")
    settings = ort.SessionOptions()
    settings.intra_op_num_threads = 4
    settings.inter_op_num_threads = 1
    settings.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    settings.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
    providers = [("CUDAExecutionProvider", dict(use_tf32="0", cudnn_conv_algo_search="HEURISTIC",
                                               gpu_mem_limit=str(7 << 30)))]
    session = ort.InferenceSession(str(args.model), sess_options=settings, providers=providers)
    session.disable_fallback()
    if session.get_providers()[0] != "CUDAExecutionProvider":
        raise RuntimeError("CUDA execution required")
    tensor = np.fromfile(args.tensor, dtype="<f4").reshape(6, 3, 960, 960)
    times = []
    values = None
    for _ in range(args.runs):
        start = time.monotonic_ns()
        result = session.run(None, {"images": tensor})
        times.append(time.monotonic_ns() - start)
        if len(result) != 9 or any(x.shape[0] != 6 or not np.isfinite(x).all() for x in result):
            raise ValueError("invalid batch-six output")
        if values is not None and any(not np.array_equal(a, b) for a, b in zip(values, result)):
            raise ValueError("non-repeatable batch output")
        values = result
    np.savez_compressed(args.output, **dict(zip([x.name for x in session.get_outputs()], values)))
    print("cold_ms", times[0]/1e6, "warm_ms", distribution(times[1:]))


if __name__ == "__main__":
    main()
