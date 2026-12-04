#!/usr/bin/env bash
# Use previously pinned M12-1 SDKs and keep all new dependencies in NX_ROOT.
set -euo pipefail
if (( $# != 3 )); then
    echo "Usage: $0 NX_ROOT M12_1_ROOT BOOST_1_85_ARCHIVE" >&2
    exit 2
fi
root=$(realpath "$1")
base=$(realpath "$2")
archive=$(realpath "$3")
deps="$root/deps"
mkdir -p "$deps"
pin=4187431d2815bd351845a09d01aa85b2a3163cab
sha=7009fe1faa1697476bdc7027703a2badb84e849b7b0baad5086b087b971f8617
printf '%s  %s\n' "$sha" "$archive" | sha256sum -c
if [[ ! -e "$deps/boost_1_85_0" ]]; then tar -xf "$archive" -C "$deps"; fi
sdk="$deps/vsomeip-source-$pin"
sdk_build="$deps/vsomeip-build-$pin"
if [[ ! -d "$sdk" ]]; then
    git clone --depth 1 --branch 3.7.6 https://github.com/COVESA/vsomeip.git "$sdk"
fi
[[ $(git -C "$sdk" rev-parse HEAD) = "$pin" ]]
git -C "$sdk" diff --quiet HEAD
prefix="$deps/install"
(
    cd "$deps/boost_1_85_0"
    ./bootstrap.sh --with-libraries=filesystem --prefix="$prefix"
    ./b2 --with-filesystem -j4 variant=release link=shared threading=multi install
)
cmake -S "$sdk" -B "$sdk_build" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_PREFIX_PATH="$prefix" -DCMAKE_INSTALL_RPATH="$prefix/lib" \
  -DBoost_NO_SYSTEM_PATHS=ON -DENABLE_SIGNAL_HANDLING=ON
cmake --build "$sdk_build" --parallel 4
cmake --install "$sdk_build"
openssl="$base/deps/openssl/usr"
cmake -S "$root/src" -B "$root/build/native" -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON \
  -DSTRATADRIVE_M7_FUNCTIONAL_TESTS=ON -DSTRATADRIVE_M7_CONTRACT_TESTS=ON \
  -DSTRATADRIVE_LEARNED_PLANNER_ORT=ON -DSTRATADRIVE_SOMEIP_PILOT=ON \
  -DSTRATADRIVE_ORT_ROOT="$base/deps/ort-cpu" -DCMAKE_PREFIX_PATH="$base/deps/gtest;$prefix" \
  -DOPENSSL_INCLUDE_DIR="$openssl/include" -DOPENSSL_CRYPTO_LIBRARY="$openssl/lib/aarch64-linux-gnu/libcrypto.so" \
  -DCMAKE_CXX_FLAGS="-isystem $openssl/include/aarch64-linux-gnu" \
  -DCMAKE_BUILD_RPATH="$openssl/lib/aarch64-linux-gnu;$prefix/lib"
cmake --build "$root/build/native" --parallel 5 --target m7_wheel_shadow someip_front_adapter \
  someip_pilot zone_gateway_vcan_test actuator_demo actuator_socketcan_tx actuator_socketcan_rx
