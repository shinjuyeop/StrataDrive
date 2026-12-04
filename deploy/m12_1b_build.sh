#!/usr/bin/env bash
# Run on NX from the experiment directory after measuring the MAXN baseline.
set -euo pipefail
if (( $# != 2 )); then
    echo "Usage: $0 SOURCE_ROOT SEALED_DFINE_ONNX" >&2
    exit 2
fi
source_root=$(realpath "$1")
model=$(realpath "$2")
printf '%s  %s\n' b865ac0f2597afd6fcb9e887ed7738e98e7690ecb4d5cebf42724a3e6b384884 "$model" | sha256sum -c -
mkdir -p deps engines results
g++ -O3 -std=c++17 -fopenmp -fPIC -shared "$source_root/physical_ai/perception/native_resize_2k_v1.cpp" -o deps/native_resize.so
/usr/local/cuda/bin/nvcc -O3 -arch=sm_87 -Xcompiler=-fPIC -shared "$source_root/physical_ai/perception/cuda_resize_2k_v1.cu" -o deps/cuda_resize.so
python=${STRATADRIVE_TRT_PYTHON:-python3}
expected=b865ac0f2597afd6fcb9e887ed7738e98e7690ecb4d5cebf42724a3e6b384884
failed=0
for precision in fp32 fp16 mixed; do
    out="engines/$precision.plan"
    log="results/$precision-build.log"
    if [[ -e "$out" || -e "$log" ]]; then
        echo "Existing build output for $precision. Use a new experiment directory." >&2
        exit 2
    fi
    if ! timeout 155 "$python" "$source_root/deploy/m12_1b_trt_build.py" "$model" "$expected" "$out" \
        --precision "$precision" --level 0 >"$log" 2>&1; then
        echo "TensorRT $precision candidate failed. See $log." >&2
        failed=1
        continue
    fi
    sha256sum "$out"
done
sha256sum deps/*.so
exit "$failed"
