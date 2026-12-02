#!/usr/bin/env python3
"""Verify the sealed M12 reference assets without editing the source bundle."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path, expected):
    actual = sha256(path)
    if actual != expected:
        raise ValueError(f"{path}: SHA-256 {actual}, expected {expected}")


def read(path):
    return json.loads(path.read_text())


def verify(args):
    lock = read(ROOT / "deploy/reference-assets.json")
    for directory, names in (("perception", lock["perception"]), ("planner", lock["planner"]),
                             ("training", lock["training"])):
        base = getattr(args, directory)
        for name, digest in names.items():
            verify_file(base / name, digest)
    for name, digest in lock["configuration"].items():
        verify_file(ROOT / name, digest)

    runtime = lock["runtime"]
    checked = []
    if args.native_infer:
        with tempfile.TemporaryDirectory(prefix="stratadrive-preflight-") as folder:
            source = Path(folder) / "empty.f32"
            source.touch()
            # The existing binary loads the model, validates the tensor
            # contract and checks the ORT runtime version before reading input.
            subprocess.run([str(args.native_infer.absolute()), str(args.planner / "native.manifest"),
                            str(source), str(Path(folder) / "output")], check=True)
        checked.append("native planner load")
    if args.perception_python:
        code = ("import json, numpy, onnxruntime, PIL; "
                "print(json.dumps([onnxruntime.__version__, numpy.__version__, "
                "PIL.__version__, onnxruntime.get_available_providers()]))")
        ort, numpy, pillow, providers = json.loads(subprocess.check_output(
            [str(args.perception_python.absolute()), "-c", code], text=True))
        if [ort, numpy, pillow] != [runtime["ort"], runtime["numpy"], runtime["pillow"]]:
            raise ValueError(f"perception runtime versions differ: {ort}, {numpy}, {pillow}")
        if "CUDAExecutionProvider" not in providers:
            raise ValueError("perception CUDAExecutionProvider missing")
        checked.append("Python versions and CUDA provider registration")
    print(json.dumps(dict(status="ASSET_HASHES_MATCH", planner_revision=lock["planner_revision"],
                          optional_runtime_checks=checked)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("perception", "planner", "training"):
        variable = f"STRATADRIVE_{name.upper()}_DIR"
        default = os.environ.get(variable)
        parser.add_argument(f"--{name}", type=Path, default=default, required=not default,
                            help=f"bundle directory, defaults to {variable}")
    parser.add_argument("--native-infer", type=Path, help="existing m11_learned_infer for this machine")
    parser.add_argument("--perception-python", type=Path, help="Python used by the perception process")
    try:
        verify(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
