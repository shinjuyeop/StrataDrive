#!/usr/bin/env bash
set -euo pipefail
series_dir=$(cd "${1:?usage: run_normal_repeats.sh frozen-directory}" && pwd)
repo=$(git rev-parse --show-toplevel)
cd "$repo"
source build/m12-2-host/local.env
source "$series_dir/runtime.env"
test "$(git rev-parse HEAD)" = "$(cat "$series_dir/source.commit")"
module=(python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" --output "$series_dir/module")
for profile in short long; do
    for index in 01 02 03; do
        test ! -e "$series_dir/raw/$SERIES_ID-${profile}$index"
    done
done
for profile in short long; do
    export STRATADRIVE_WALL_TICKS=800 STRATADRIVE_PLATEAU_MS=500
    if [[ $profile == long ]]; then export STRATADRIVE_WALL_TICKS=4900 STRATADRIVE_PLATEAU_MS=30000; fi
    runs=()
    for index in 01 02 03; do
        label="$SERIES_ID-${profile}$index"
        out="$series_dir/raw/$label"
        (cd "$series_dir" && sha256sum --quiet -c host.sha256)
        ssh -o BatchMode=yes orin 'cd stratadrive/m12-2r-164048f5 && sha256sum --quiet -c -' <"$series_dir/nx.sha256"
        df -B1 "$series_dir/raw" "$STRATADRIVE_M12_WAL_ROOT" >"$series_dir/$label-space.txt"
        ssh -o BatchMode=yes orin 'df -B1 .' >>"$series_dir/$label-space.txt"
        (
            "${module[@]}" --install >"$series_dir/$label-install.json"
            trap '"${module[@]}" --restore >"$series_dir/$label-restore.json"' EXIT
            bash deploy/m12_2r/run_integrated.sh orin stratadrive/m12-2r-164048f5 "$out" "$label"
        ) >"$series_dir/$label.log" 2>&1
        runs+=("$out")
    done
    python3 deploy/m12_2r/audit_repeats.py "${runs[@]}" --ticks "$STRATADRIVE_WALL_TICKS" --plateau-ms "$STRATADRIVE_PLATEAU_MS" >"$series_dir/$profile-repeats.json"
done
