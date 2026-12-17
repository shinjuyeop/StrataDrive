#!/usr/bin/env bash
# The M14 S01 experiment uses the original M13 deployment workflow in its own tree.
set -euo pipefail
if [[ $# != 1 && $# != 2 ]]; then
    echo "Usage: prepare_s01_wall.sh NEW_SOURCE_DIRECTORY [normal|fault|imu-tail|obstacle|focus|crossing|braking|braking-capture|braking-reserve|braking-preview|braking-focus|braking-adaptive|braking-closure|braking-wall|braking-trend|braking-zones|braking-return|braking-mid|braking-probe|braking-scale]" >&2
    exit 2
fi
patches=(s01-wall20)
case "${2:-normal}" in
    normal) ;;
    obstacle) patches+=(s01-obstacle) ;;
    focus) patches+=(s01-obstacle s01-focus) ;;
    crossing|braking) patches+=(s01-obstacle s01-focus s01-actors "s01-$2") ;;
    braking-*)
        # Each successive experiment adds one change to its predecessor.
        steps=(capture reserve preview focus adaptive closure wall trend zones return mid probe scale)
        patches+=(s01-obstacle)
        case "$2" in
            braking-capture|braking-reserve|braking-preview) ;;
            *) patches+=(s01-focus) ;;
        esac
        patches+=(s01-actors s01-braking s01-loss)
        for step in "${steps[@]}"; do
            case "$step" in
                capture|focus) ;;
                wall) patches+=(s01-braking-wall) ;;
                *) patches+=("s01-$step") ;;
            esac
            if [[ $2 == "braking-$step" ]]; then break; fi
        done
        [[ $2 == "braking-$step" ]] || exit 2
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
# prepare_operating copies the current camera geometry and planner. Keep
# the pre-review profiles stable. The post profile explicitly adds the
# matching camera-width change to both the planner and the metric model.
for source in central/world_model/metric_world_model.{cpp,hpp} central/planning/classical_planner.cpp \
    tests/integration/carla/m7_1f/classical_planner_test.cpp; do
    git -C "$repo" show "4d3e80d2680efea940ae9d76917154022559a3b4:$source" >"$dest/$source"
done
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
