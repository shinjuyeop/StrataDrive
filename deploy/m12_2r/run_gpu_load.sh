#!/usr/bin/env bash
# Run the sealed offline NX M960 workload with a one-pending-frame queue.
set -euo pipefail
if (( $# != 3 )); then
    echo "Usage: run_gpu_load.sh M12_1_ROOT M12_1B_ROOT NEW_OUTPUT" >&2
    exit 2
fi
base=$(realpath "$1")
runtime=$(realpath "$2")
mkdir -m 700 -- "$3"
out=$(realpath "$3")
repo=$(cd "$(dirname "$0")/../.." && pwd)
cd "$runtime"
model="$base/reference/perception/models/dfine-960.onnx"
[[ $(sha256sum "$model" | cut -d' ' -f1) = b865ac0f2597afd6fcb9e887ed7738e98e7690ecb4d5cebf42724a3e6b384884 ]]
export PYTHONPATH="$runtime/src" OMP_WAIT_POLICY=PASSIVE OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
lib="$runtime/deps/cuda_resize.so"
digest=$(sha256sum "$lib" | cut -d' ' -f1)
bash "$repo/deploy/m12_measure.sh" "$out/m960" "$runtime/deps/perception/bin/python" \
    "$repo/deploy/m12_1b_perception.py" "$model" "$base/reference/perception/models.json" \
    "$base/inputs/smoke-images" "$out/m960.json" --resize cuda --library "$lib" --library-sha256 "$digest" --paced 650
