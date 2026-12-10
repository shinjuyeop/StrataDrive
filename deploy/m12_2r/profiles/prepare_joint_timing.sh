#!/usr/bin/env bash
# Materialize the exact low-speed qualification sources without touching the working tree.
set -euo pipefail

profiles='joint50|joint50-hv70|joint50-hv70-ordered|joint50-hv70-ordered-bms100|joint50-hv70-ordered-ack|joint50-hv70-ordered-bms100-ack|joint50-hv70-ordered-bms100-ack-held-wheel|joint50-hv70-ordered-bms100-ack-held-wheel-early-power'
if [[ $# != 2 || ! $1 =~ ^($profiles)$ ]]; then
    echo "Usage: prepare_joint_timing.sh {$profiles} NEW_DIRECTORY" >&2
    exit 2
fi
profile=$1
dest=$(realpath -m -- "$2")
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
revision=30ec2e3f07be3f951f49b1dddd9398689b249f41
mkdir -- "$dest"
git -C "$repo" archive "$revision" -- CMakeLists.txt CMakePresets.json benchmark central cmake deploy interfaces \
    models physical_ai profiles simulation tests third_party tools vecu zone | tar -x -C "$dest"
patches=("$here/joint50.patch")
if [[ $profile != joint50 ]]; then patches+=("$here/joint50-hv70.patch"); fi
if [[ $profile == joint50-hv70-ordered* ]]; then
    patches+=("$here/ordered-feedback.patch")
    cp -- "$repo/tools/carla/m7_nodrive/ordered_feedback.hpp" "$dest/tools/carla/m7_nodrive/"
    cp -- "$here/../ordered_feedback_audit.py" "$dest/deploy/m12_2r/"
    cp -- "$here/../renewal_boundary_audit.py" "$dest/deploy/m12_2r/"
fi
if [[ $profile == joint50-hv70-ordered-bms100* ]]; then patches+=("$here/ordered-bms100.patch"); fi
if [[ $profile == *-ack* ]]; then patches+=("$here/ordered-accepted.patch"); fi
if [[ $profile == *-held-wheel* ]]; then patches+=("$here/held-wheel-allocation.patch"); fi
if [[ $profile == *-early-power ]]; then patches+=("$here/early-power-release.patch"); fi
export GIT_CEILING_DIRECTORIES="$(dirname -- "$dest")"
for patch in "${patches[@]}"; do
    (cd -- "$dest" && git apply --no-index --check "$patch" && git apply --no-index "$patch")
done
if [[ $profile == *-early-power ]]; then
    cp -- "$repo/tools/carla/m7_nodrive/"{build_endurance.py,build_m12_launch.py,build_m12_slate.py,build_m12_vulkan_timing.py,m12_vulkan_timing.hpp,frame_sync_timing.cpp,wall_render_lead.hpp} \
        "$dest/tools/carla/m7_nodrive/"
    cp -- "$here/../"{audit_host_supply.py,audit_render_release.py} "$dest/deploy/m12_2r/"
    cp -- "$repo/simulation/runtime/"{native_execution_watch.hpp,execution_continuity.hpp} "$dest/simulation/runtime/"
    cp -- "$here/../"{audit_runtime_profile.py,applied_source_age.py,command_supply.py,test_runtime_profile.py} "$dest/deploy/m12_2r/"
    (cd -- "$dest" && git apply --no-index --check "$here/bounded-runtime.patch" && git apply --no-index "$here/bounded-runtime.patch")
fi
# The CARLA builder checks the original recipe, linker response and object digests.
evidence=docs/test-plan/evidence/m10_readback_v1/build
mkdir -p -- "$dest/$(dirname "$evidence")"
cp -a -- "$repo/$evidence" "$dest/$evidence"
printf '%s\n' "$dest"
