#!/usr/bin/env bash
# Layer the reviewed control fixes onto the frozen S01 wall scenario.
# Keep the legacy profiles reproducible, including the old width predictor.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 || ! ${2:-steady} =~ ^(steady|pair|field|post|poll|far|observer)$ ]]; then
    echo "Usage: prepare_s01_control.sh NEW_SOURCE_DIRECTORY [steady|pair|field|post|poll|far|observer]" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
scenario=braking-scale
if [[ ${2:-steady} = observer ]]; then scenario=fault; fi
bash "$here/prepare_s01_wall.sh" "$dest" "$scenario" >/dev/null
source "$here/reviewed_control.sh"
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
merge_reviewed_control "$repo" "$dest" "$scratch"

if [[ ${2:-steady} = observer ]]; then
    # The legacy fault profile stages the new Port but predates its lead solver.
    for file in tools/carla/m7_nodrive/M7NoDriveMovement.{cpp,h}; do
        git -C "$repo" show "$reviewed:$file" >"$dest/$file"
    done
    (cd "$dest" && git apply --no-index "$here/s01-observer.patch")
    printf '%s\n' "$dest"
    exit 0
fi
for step in steady pair field post poll far; do
    if [[ $step = post ]]; then
        # Use the same camera-width correction as the base build.
        bearing=b2f54343bb43290f12dc80ad12d2dac4ddd503e1
        git -C "$repo" diff "$bearing^" "$bearing" -- central/world_model/metric_world_model.{cpp,hpp} \
            central/planning/classical_planner.cpp tests/integration/carla/m7_1f/classical_planner_test.cpp \
            >"$scratch/bearing.patch"
        (cd "$dest" && git apply --no-index "$scratch/bearing.patch")
    fi
    (cd "$dest" && git apply --no-index --check "$here/s01-$step.patch" &&
        git apply --no-index "$here/s01-$step.patch")
    [[ $step == ${2:-steady} ]] && break
done
printf '%s\n' "$dest"
