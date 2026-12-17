#!/usr/bin/env bash
# Dedicated low-speed SIL tree, separate from both the standard build and S01.
set -euo pipefail
usage() {
    echo 'Usage: prepare_m13_recovery.sh NEW_SOURCE_DIRECTORY [--native-tap|--ordered-tap|--split-watch] [--queued-pose] [--image-link] [--live-cohort] [--paired-export]' >&2
    exit 2
}
(( $# >= 1 )) || usage
tap=
link=
queued=
cohort=
paired=
for option in "${@:2}"; do
    case $option in
        --native-tap|--ordered-tap|--split-watch)
            [[ -z $tap && -z $link ]] || usage
            tap=$option ;;
        --queued-pose)
            [[ ( $tap = --ordered-tap || $tap = --split-watch ) && -z $queued && -z $link ]] || usage
            queued=$option ;;
        --image-link)
            [[ -z $link ]] || usage
            link=$option ;;
        --live-cohort)
            [[ -z $cohort ]] || usage
            cohort=$option ;;
        --paired-export)
            [[ -z $paired ]] || usage
            paired=$option ;;
        *) usage ;;
    esac
done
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
if [[ -n $tap ]]; then
    (cd "$dest" && git apply --no-index "$here/m13-tap.patch")
    cp -- "$here/m13_tap_reader.cpp" "$dest/deploy/m12_2r/"
fi
if [[ $tap = --ordered-tap || $tap = --split-watch ]]; then
    (
        cd "$dest"
        git apply --no-index "$here/m13-ordered-tap.patch" "$here/m13-gnss-phase.patch"
        git apply --no-index "$here/m13-late-successor.patch"
        if [[ -n $queued ]]; then
            git apply --no-index "$here/m13-queued-pose.patch"
        fi
    )
fi
if [[ $tap = --split-watch ]]; then
    (cd "$dest" && git apply --no-index "$here/m13-split-watch.patch")
fi
if [[ -n $link ]]; then
    (cd "$dest" && git apply --no-index "$here/s01-probe.patch")
fi
if [[ -n $cohort ]]; then
    (cd "$dest" && git apply --no-index "$here/m13-live-cohort.patch")
fi
if [[ -n $paired ]]; then
    (cd "$dest" && git apply --no-index "$here/m13-paired-export.patch")
fi
printf '%s\n' "$dest"
