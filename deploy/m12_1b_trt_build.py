"""Build an isolated TensorRT candidate without editing the source ONNX."""

import argparse
import hashlib
import json
from pathlib import Path
import time

import tensorrt as trt


def build(args):
    actual = hashlib.sha256(args.model.read_bytes()).hexdigest()
    if actual != args.sha256:
        raise ValueError("registered ONNX identity mismatch")
    if args.output.exists():
        raise FileExistsError(args.output)
    logger = trt.Logger(trt.Logger.INFO)
    builder = trt.Builder(logger)
    network = builder.create_network(0)
    parser = trt.OnnxParser(network, logger)
    if not parser.parse_from_file(str(args.model)):
        raise RuntimeError("ONNX parsing failed: " + "; ".join(
            str(parser.get_error(i)) for i in range(parser.num_errors)
        ))
    cfg = builder.create_builder_config()
    cfg.clear_flag(trt.BuilderFlag.TF32)
    cfg.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, args.workspace_mib << 20)
    cfg.builder_optimization_level = args.level
    cfg.avg_timing_iterations = args.avg_timing
    cfg.max_num_tactics = args.max_tactics
    cfg.profiling_verbosity = trt.ProfilingVerbosity.DETAILED
    forced = []
    if args.precision != "fp32":
        cfg.set_flag(trt.BuilderFlag.FP16)
    if args.precision == "mixed":
        cfg.set_flag(trt.BuilderFlag.OBEY_PRECISION_CONSTRAINTS)
        for i in range(network.num_layers):
            layer = network.get_layer(i)
            if (layer.type in (trt.LayerType.CONVOLUTION, trt.LayerType.REDUCE, trt.LayerType.SOFTMAX)
                    or (layer.type == trt.LayerType.ELEMENTWISE and "/Pow" in layer.name)):
                layer.precision = trt.float32
                forced.append(layer.name)
    print(json.dumps(dict(onnx=actual, version=trt.__version__, precision=args.precision,
                          workspace_mib=args.workspace_mib, level=args.level, avg_timing=args.avg_timing,
                          max_tactics=args.max_tactics, forced_fp32=forced,
                          inputs=[(network.get_input(i).name, list(network.get_input(i).shape))
                                  for i in range(network.num_inputs)])), flush=True)
    start = time.monotonic()
    engine = builder.build_serialized_network(network, cfg)
    if engine is None:
        raise RuntimeError(f"TensorRT builder did not serialize {args.precision}")
    with args.output.open("xb") as output:
        output.write(engine)
    print(json.dumps(dict(seconds=time.monotonic()-start,
                          engine_sha256=hashlib.sha256(args.output.read_bytes()).hexdigest())), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("output", type=Path)
    parser.add_argument("--precision", choices=("fp32", "fp16", "mixed"), required=True)
    parser.add_argument("--level", type=int, choices=range(6), default=1)
    parser.add_argument("--workspace-mib", type=int, default=4096)
    parser.add_argument("--avg-timing", type=int, default=1)
    parser.add_argument("--max-tactics", type=int, default=1)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
