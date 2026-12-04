#!/usr/bin/env bash
# Copy tracked source and sealed assets to a new project-owned NX directory.
set -euo pipefail
if (( $# != 6 )); then
    echo "Usage: $0 SSH_TARGET RUN_ID GIT_REV REFERENCE_ROOT ORT_HEADERS GTEST_SOURCE" >&2
    exit 2
fi
ssh_target=$1
run_id=$2
revision=$3
reference=$(realpath "$4")
headers=$(realpath "$5")
gtest=$(realpath "$6")
[[ "$run_id" =~ ^m12-[a-zA-Z0-9._-]+$ ]]
[[ "$ssh_target" != -* ]]
commit=$(git rev-parse --verify "$revision^{commit}")
ssh_command=(ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5 "$ssh_target")
destination="\$HOME/stratadrive/$run_id"
git diff --quiet "$commit" -- deploy/reference-assets.json profiles tests/integration/carla/scenarios tools/carla/m7_nodrive/virtual_ev_v1.json
python3 deploy/check_assets.py --perception "$reference/perception" --planner "$reference/planner" --training "$reference/training"
(cd "$reference" && sha256sum -c SHA256SUMS)
"${ssh_command[@]}" "umask 077; mkdir -p \$HOME/stratadrive && mkdir \"$destination\" && cd \"$destination\" &&
    mkdir -p src reference inputs results deps/ort-cpu/include deps/googletest && printf '%s\n' '$commit' >source.commit"
git archive "$commit" CMakeLists.txt CMakePresets.json cmake central deploy interfaces models physical_ai profiles simulation tests tools vecu zone |
    "${ssh_command[@]}" "tar -xf - -C \"$destination/src\""
tar -C "$reference" -cf - configuration perception planner training SHA256SUMS |
    "${ssh_command[@]}" "tar -xf - -C \"$destination/reference\""
tar -C "$headers" -cf - onnxruntime_c_api.h onnxruntime_cxx_api.h onnxruntime_cxx_inline.h onnxruntime_ep_c_api.h onnxruntime_float16.h |
    "${ssh_command[@]}" "tar -xf - -C \"$destination/deps/ort-cpu/include\""
tar -C "$gtest" -cf - . |
    "${ssh_command[@]}" "tar -xf - -C \"$destination/deps/googletest\""
"${ssh_command[@]}" "cd \"$destination\" && (cd reference && sha256sum -c SHA256SUMS) &&
    python3 src/deploy/check_assets.py --perception reference/perception --planner reference/planner --training reference/training"
