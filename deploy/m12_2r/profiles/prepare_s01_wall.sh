#!/usr/bin/env bash
# The M14 S01 experiment uses the original M13 deployment workflow in its own tree.
set -euo pipefail
if [[ $# != 1 && $# != 2 ]]; then
    echo "Usage: prepare_s01_wall.sh NEW_SOURCE_DIRECTORY [normal|fault|imu-tail|obstacle|focus|crossing|braking|braking-capture|braking-reserve|braking-preview|braking-focus|braking-adaptive|braking-closure|braking-wall]" >&2
    exit 2
fi
patches=(s01-wall20)
case "${2:-normal}" in
    normal) ;;
    obstacle) patches+=(s01-obstacle) ;;
    focus) patches+=(s01-obstacle s01-focus) ;;
    crossing|braking) patches+=(s01-obstacle s01-focus s01-actors "s01-$2") ;;
    braking-capture|braking-reserve|braking-preview|braking-focus|braking-adaptive|braking-closure|braking-wall)
        patches+=(s01-obstacle)
        if [[ $2 == braking-focus || $2 == braking-adaptive || $2 == braking-closure || $2 == braking-wall ]]; then patches+=(s01-focus); fi
        patches+=(s01-actors s01-braking s01-loss)
        if [[ $2 != braking-capture ]]; then patches+=(s01-reserve); fi
        if [[ $2 == braking-preview || $2 == braking-focus || $2 == braking-adaptive || $2 == braking-closure || $2 == braking-wall ]]; then patches+=(s01-preview); fi
        if [[ $2 == braking-adaptive || $2 == braking-closure || $2 == braking-wall ]]; then patches+=(s01-adaptive); fi
        if [[ $2 == braking-closure || $2 == braking-wall ]]; then patches+=(s01-closure); fi
        if [[ $2 == braking-wall ]]; then patches+=(s01-braking-wall); fi
        ;;
    fault) patches+=(s01-fault) ;;
    imu-tail) patches+=(s01-fault s01-imu-tail) ;;
    *) exit 2 ;;
esac
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
[[ ! -e $dest && ! -L $dest ]]
bash "$here/prepare_operating.sh" "$dest" >/dev/null
# The frozen movement predates the M14 lead solver called by the newer
# port. Use its matching implementation when rebuilding the actor module.
if [[ ${2:-} == crossing || ${2:-} == braking* ]]; then
    for source in tools/carla/m7_nodrive/M7NoDriveMovement.{cpp,h}; do
        git -C "$repo" show "e961fbdad29faa0fa077de8fc22032b10ca893fe:$source" >"$dest/$source"
    done
fi
# Freeze the same low-speed comparison sources for both devices. Subsequent
# functional-only 40/60 changes are outside this 100 Hz wall fixture.
base=8472345102953561c8bd0f6bfbdcfdee143c9d2a
for source in central/lateral/pure_pursuit.{cpp,hpp} tests/integration/carla/m11_localization.py; do
    git -C "$repo" show "$base:$source" >"$dest/$source"
done
(
    cd "$dest"
    for patch in "${patches[@]}"; do
        git apply --no-index --check "$here/$patch.patch"
        git apply --no-index "$here/$patch.patch"
    done
    bash -n deploy/m12_2r/run_integrated.sh
    bash -n deploy/m12_2r/run_ecus.sh
)
printf '%s\n' "$dest"
