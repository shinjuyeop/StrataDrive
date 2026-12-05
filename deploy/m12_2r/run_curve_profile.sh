#!/usr/bin/env bash
set -euo pipefail
series_dir=$(cd "$(dirname "$0")" && pwd)
repo=$(git rev-parse --show-toplevel)
cd "$repo"
source build/m12-2-host/local.env
source "$series_dir/runtime.env"
profile=$1
index=$2
[[ $index =~ ^[0-9][0-9]$ ]]
case "$profile" in
  short) export STRATADRIVE_WALL_TICKS=800 STRATADRIVE_PLATEAU_MS=500 ;;
  long|curve|straight1|curve1|straight2|curve2)
    export STRATADRIVE_WALL_TICKS=4900 STRATADRIVE_PLATEAU_MS=30000
    case "$profile" in
      curve) export STRATADRIVE_M12_ROUTE=curve ;;
      *1|*2) export STRATADRIVE_M12_ROUTE=${profile%?} STRATADRIVE_TARGET_MPS=${profile: -1}.0 ;;
    esac ;;
  endurance) export STRATADRIVE_WALL_TICKS=32200 STRATADRIVE_PLATEAU_MS=300000 ;;
  *) exit 2 ;;
esac
label=$SERIES_ID-$profile$index
out=$series_dir/raw/$label
test ! -e "$out"
test "$(git rev-parse HEAD)" = "$(cat "$series_dir/source.commit")"
(cd "$series_dir" && sha256sum --quiet -c host.sha256)
ssh -o BatchMode=yes orin 'cd stratadrive/m12-2r-164048f5 && sha256sum --quiet -c -' <"$series_dir/nx.sha256"
df -B1 "$series_dir/raw" "$STRATADRIVE_M12_WAL_ROOT" >"$series_dir/$label-space.txt"
ssh -o BatchMode=yes orin 'df -B1 .' >>"$series_dir/$label-space.txt"
module=(python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" --output "$series_dir/module")
"${module[@]}" --install >"$series_dir/$label-install.json"
trap '"${module[@]}" --restore >"$series_dir/$label-restore.json"' EXIT
bash deploy/m12_2r/run_integrated.sh orin stratadrive/m12-2r-164048f5 "$out" "$label"
