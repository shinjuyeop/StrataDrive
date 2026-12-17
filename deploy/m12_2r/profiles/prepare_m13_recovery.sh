#!/usr/bin/env bash
# Dedicated low-speed SIL tree, separate from both the standard build and S01.
set -euo pipefail
if [[ $# != 1 && ( $# != 2 || $2 != --native-tap ) ]]; then
    echo 'Usage: prepare_m13_recovery.sh NEW_SOURCE_DIRECTORY [--native-tap]' >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
[[ ! -e $dest && ! -L $dest ]]
source "$here/reviewed_control.sh"
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
# The operating builder reads some files from its work tree. Pin those
# inputs too, including the tests and deployment scripts.
p=deploy/m12_2r/profiles
mkdir "$scratch/base"
git -C "$repo" archive "$reviewed" -- central interfaces zone simulation tests deploy tools physical_ai docs/test-plan/evidence/m10_readback_v1/build \
    | tar -xf - -C "$scratch/base"
GIT_DIR=$(git -C "$repo" rev-parse --absolute-git-dir) GIT_WORK_TREE="$scratch/base" \
    bash "$scratch/base/$p/prepare_operating.sh" "$dest" >/dev/null
for file in central/lateral/pure_pursuit.{cpp,hpp} tests/integration/carla/m11_localization.py; do
    git -C "$repo" show "8472345102953561c8bd0f6bfbdcfdee143c9d2a:$file" >"$dest/$file"
done
for file in tools/carla/m7_nodrive/M7NoDriveMovement.{cpp,h}; do
    git -C "$repo" show "$reviewed:$file" >"$dest/$file"
done
merge_reviewed_control "$repo" "$dest" "$scratch"
bearing=b2f54343bb43290f12dc80ad12d2dac4ddd503e1
git -C "$repo" diff "$bearing^" "$bearing" -- central/world_model/metric_world_model.{cpp,hpp} \
    central/planning/classical_planner.cpp tests/integration/carla/m7_1f/classical_planner_test.cpp \
    >"$scratch/bearing.patch"
(cd "$dest" && git apply --no-index "$scratch/bearing.patch" "$here/s01-zones.patch" \
    "$here/s01-poll.patch" "$here/m13-divider.patch")
if [[ ${2:-} = --native-tap ]]; then
    (cd "$dest" && git apply --no-index "$here/m13-tap.patch")
    cp -- "$here/m13_tap_reader.cpp" "$dest/deploy/m12_2r/"
fi
printf '%s\n' "$dest"
