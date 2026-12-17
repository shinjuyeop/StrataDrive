#!/usr/bin/env bash
# Dedicated low-speed SIL tree, separate from both the standard build and S01.
set -euo pipefail
if [[ $# != 1 && ( $# != 2 || $2 != --native-tap && $2 != --ordered-tap && $2 != --split-watch ) ]]; then
    echo 'Usage: prepare_m13_recovery.sh NEW_SOURCE_DIRECTORY [--native-tap|--ordered-tap|--split-watch]' >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
[[ ! -e $dest && ! -L $dest ]]
source "$here/reviewed_control.sh"
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
prepare_frozen_profile "$repo" "$dest" "$scratch" prepare_operating.sh
for file in central/lateral/pure_pursuit.{cpp,hpp} tests/integration/carla/m11_localization.py; do
    git -C "$repo" show "8472345102953561c8bd0f6bfbdcfdee143c9d2a:$file" >"$dest/$file"
done
for file in tools/carla/m7_nodrive/M7NoDriveMovement.{cpp,h}; do
    git -C "$repo" show "$reviewed:$file" >"$dest/$file"
done
merge_reviewed_control "$repo" "$dest" "$scratch"
apply_reviewed_bearing "$repo" "$dest" "$scratch"
(cd "$dest" && git apply --no-index "$here/s01-zones.patch" "$here/s01-poll.patch" "$here/m13-divider.patch")
if [[ $# == 2 ]]; then
    (cd "$dest" && git apply --no-index "$here/m13-tap.patch")
    cp -- "$here/m13_tap_reader.cpp" "$dest/deploy/m12_2r/"
fi
if [[ ${2:-} = --ordered-tap || ${2:-} = --split-watch ]]; then
    (
        cd "$dest"
        git apply --no-index "$here/m13-ordered-tap.patch" "$here/m13-gnss-phase.patch"
        git apply --no-index "$here/m13-late-successor.patch"
    )
fi
if [[ ${2:-} = --split-watch ]]; then
    (cd "$dest" && git apply --no-index "$here/m13-split-watch.patch")
fi
printf '%s\n' "$dest"
