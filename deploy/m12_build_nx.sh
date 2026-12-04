#!/usr/bin/env bash
# Run from a staged NX root. Ubuntu packages are extracted into the project.
set -euo pipefail
jobs=${1:-3}
[[ $(uname -m) == aarch64 ]]
[[ "$jobs" =~ ^[1-4]$ ]]
[[ -d src && -d reference && -d deps/googletest && -d deps/ort-cpu/include ]]
root=$PWD
export PIP_DISABLE_PIP_VERSION_CHECK=1
mkdir -p deps/downloads deps/openssl deps/ort-cpu/lib results
cpu=onnxruntime-1.23.2-cp312-cp312-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl
gpu=onnxruntime_gpu-1.32.0-cp312-cp312-manylinux_2_34_aarch64.whl
fetch() {
    local file=$1 url=$2 sha=$3
    if [[ ! -f "$file" ]]; then
        curl --fail --silent --show-error --location --retry 2 --connect-timeout 10 -o "$file.part" "$url/$file"
        printf '%s  %s\n' "$sha" "$file.part" | sha256sum -c -
        mv "$file.part" "$file"
    fi
    printf '%s  %s\n' "$sha" "$file" | sha256sum -c -
}
(
    cd deps/downloads
    fetch "$cpu" 'https://files.pythonhosted.org/packages/3c/35/4e40f2fba272a6698d62be2cd21ddc3675edfc1a4b9ddefcc4648f115315' \
        76ff670550dc23e58ea9bc53b5149b99a44e63b34b524f7b8547469aaa0dcb8c
    fetch "$gpu" 'https://files.pythonhosted.org/packages/23/ae/49cf240c83e71385e482b37bfdf592d3c5da5d4736d8d27b4b551f3ca9d9' \
        44c135429a1a24a5b7fa417dc0164164c34aadc1c6c03273a5b918a1339530f2
    if [[ ! -f libssl-dev_3.0.13-0ubuntu3.18_arm64.deb ]]; then
        apt-get download libssl-dev=3.0.13-0ubuntu3.18
    fi
    if [[ ! -f libssl3t64_3.0.13-0ubuntu3.18_arm64.deb ]]; then
        apt-get download libssl3t64=3.0.13-0ubuntu3.18
    fi
    sha256sum -c <<'SHA256'
41afe6daff79a70fc920829f5eff00e8e116c43905c7511d8649138a41c5433b  libssl-dev_3.0.13-0ubuntu3.18_arm64.deb
c32cf1b23fd72bce119ddd73f742cbc988fab9cb72d183b6838f53e022eb0e61  libssl3t64_3.0.13-0ubuntu3.18_arm64.deb
SHA256
    for package in libssl-dev_3.0.13-0ubuntu3.18_arm64.deb libssl3t64_3.0.13-0ubuntu3.18_arm64.deb; do
        dpkg-deb -x "$package" ../openssl
    done
)
(
    cd deps/ort-cpu/include
    sha256sum -c <<'SHA256'
71125e66180a991d65c9bdbad4aa20daaa1f7a48c7a5c0fa5f18f250ac839a02  onnxruntime_c_api.h
08ae3698d11d90590a0a777ad97e58172b8735fcbe27edcc8a7b94aa018e5de9  onnxruntime_cxx_api.h
226f883503ade7299f9474018a070dc94091c1541bcc6d419599eea0c2ee578e  onnxruntime_cxx_inline.h
b92778f50c36ecdf53d0344e0129a78b306afed653f81bba8a9597e3e6e9546f  onnxruntime_ep_c_api.h
6c4db3d1954b266c4febe413351af86cac922e3448538e7e452e51d646e56a4a  onnxruntime_float16.h
SHA256
)
python3 - "$cpu" <<'PY'
from pathlib import Path
import sys
from zipfile import ZipFile

root = Path("deps/ort-cpu/lib")
with ZipFile(Path("deps/downloads") / sys.argv[1]) as wheel:
    for name in ("libonnxruntime.so.1.23.2", "libonnxruntime_providers_shared.so"):
        (root / name).write_bytes(wheel.read(f"onnxruntime/capi/{name}"))
for name in ("libonnxruntime.so", "libonnxruntime.so.1"):
    link = root / name
    if not link.exists():
        link.symlink_to("libonnxruntime.so.1.23.2")
PY
python3 -m venv deps/perception
deps/perception/bin/python -m pip install "deps/downloads/$gpu" \
    numpy==1.26.4 pillow==11.3.0 opencv-python-headless==4.11.0.86 flatbuffers==25.2.10 packaging==25.0 protobuf==6.33.5
deps/perception/bin/python -m pip check
cmake -S deps/googletest -B build/gtest -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$root/deps/gtest"
cmake --build build/gtest --parallel "$jobs"
cmake --install build/gtest
cmake -S src -B build/core -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build build/core --parallel "$jobs" --target stratadrive_runtime actuator_demo
build/core/actuator_demo ev-power normal >results/actuator-demo.log
openssl="$root/deps/openssl/usr"
cmake -S src -B build/native -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON \
    -DCMAKE_PREFIX_PATH="$root/deps/gtest" \
    -DSTRATADRIVE_M7_FUNCTIONAL_TESTS=ON -DSTRATADRIVE_M7_CONTRACT_TESTS=ON \
    -DSTRATADRIVE_LEARNED_PLANNER_ORT=ON -DSTRATADRIVE_ORT_ROOT="$root/deps/ort-cpu" \
    -DOPENSSL_INCLUDE_DIR="$openssl/include" \
    -DOPENSSL_CRYPTO_LIBRARY="$openssl/lib/aarch64-linux-gnu/libcrypto.so" \
    -DCMAKE_CXX_FLAGS="-isystem $openssl/include/aarch64-linux-gnu" \
    -DCMAKE_BUILD_RPATH="$openssl/lib/aarch64-linux-gnu"
suite=(
    localization_test metric_world_model_test speed_pi_test control_allocation_test command_gateway_test
    rear_power_gateway_test vehicle_coordinator_test remote_leaf_test e2e_profile5_test
    drive_controller_test bms_controller_test brake_codec_test steering_frame_codec_test
)
cmake --build build/native --parallel "$jobs" --target m11_learned_infer m11_classical_replay \
    m7_functional_test m7_wheel_test "${suite[@]}"
build/native/tests/integration/carla/m7_1f/m7_functional_test >results/m7_functional_test.log
build/native/tests/integration/carla/m7_1g/m7_wheel_test >results/m7_wheel_test.log
for test in "${suite[@]}"; do
    "build/native/$test" >"results/$test.log"
done
python3 src/deploy/check_assets.py --perception reference/perception --planner reference/planner --training reference/training \
    --native-infer build/native/tests/integration/carla/m7_1f/m11_learned_infer
