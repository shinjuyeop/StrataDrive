#!/usr/bin/env bash
# Build the optional camera profile libraries in a project-owned directory.
set -euo pipefail
if (( $# != 1 )); then
    echo "Usage: $0 OUTPUT_DIRECTORY" >&2
    exit 2
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p -- "$1"
out=$(cd -- "$1" && pwd)
: "${CXX:=g++}"
if [[ $(uname -m) == aarch64 ]]; then
    : "${NVCC:=/usr/local/cuda/bin/nvcc}"
fi
for camera in 2560:1536:960,640 1600:960:640 1280:768:960,640 960:576:640; do
    IFS=: read -r width height models <<< "$camera"
    dimensions=(-DSTRATA_CAMERA_WIDTH="$width" -DSTRATA_CAMERA_HEIGHT="$height")
    "$CXX" -std=c++17 -O3 -fPIC -shared "${dimensions[@]}" "$root/deploy/m12_zstd.cpp" -lzstd \
        -o "$out/zstd-$width.so"
    if [[ -n ${NVCC:-} ]]; then
        IFS=, read -ra sizes <<< "$models"
        for size in "${sizes[@]}"; do
            "$NVCC" -O3 -arch=sm_87 -Xcompiler=-fPIC -shared "${dimensions[@]}" -DSTRATA_MODEL_SIZE="$size" \
                "$root/physical_ai/perception/cuda_resize_2k_v1.cu" -o "$out/resize-$width-$size.so"
        done
    fi
done
(cd -- "$out" && sha256sum -- ./*.so)
