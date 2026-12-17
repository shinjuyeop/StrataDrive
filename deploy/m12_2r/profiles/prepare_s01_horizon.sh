#!/usr/bin/env bash
# Isolated M14-2 experiment. A generated tree grants no driving qualification.
set -euo pipefail
if [[ $# != 1 && ! ( $# == 2 && ( $2 == --early || $2 == --refresh || $2 == --reuse || $2 == --closing ) ) ]]; then
    echo "Usage: prepare_s01_horizon.sh NEW_SOURCE_DIRECTORY [--reuse|--refresh|--early|--closing]" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
bash "$here/prepare_s01_wall.sh" "$dest" normal >/dev/null
scenario=tests/integration/carla/scenarios/m14_straight40_v1.json
cp -- "$repo/$scenario" "$dest/$scenario"
# Pin the scalar projection used by the measured profile.
git -C "$repo" show b9fe6f3b562ae6776a061c1fe2ee7524df93109c:deploy/m14_sampling.py >"$dest/deploy/m14_sampling.py"
(
    cd "$dest"
    echo "ff06a324be10301872bde4a53d8d2bdc3cb1433987aba11e897bd2310d8ce58d  $scenario" | sha256sum --check --quiet -
    git apply --no-index --check "$here/s01-horizon40.patch"
    git apply --no-index "$here/s01-horizon40.patch"
    case "${2:-}" in
        --reuse|--refresh|--early)
            git apply --no-index "$here/horizon-lookup.patch"
            if [[ $2 != --reuse ]]; then
                git apply --no-index "$here/horizon-refresh.patch"
            fi
            if [[ $2 == --early ]]; then
                git apply --no-index "$here/horizon-early.patch"
            fi
            ;;
        --closing) git apply --no-index "$here/horizon-closing.patch" ;;
    esac
    bash -n deploy/m12_2r/run_integrated.sh
    bash -n deploy/m12_2r/run_ecus.sh
)
printf '%s\n' "$dest"
