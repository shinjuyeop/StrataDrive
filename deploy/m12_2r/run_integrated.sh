#!/usr/bin/env bash
# Dedicated non-rendered single-vehicle trial. Both result directories are new.
set -euo pipefail
if (( $# != 4 )); then echo 'Usage: run_integrated.sh SSH_ALIAS NX_PROJECT NEW_HOST_OUTPUT NX_RUN_NAME' >&2; exit 2; fi
peer=$1 nx=$2 label=$4
fast=${STRATADRIVE_CARLA_ACTUATOR_2MS:-0}
[[ $fast = 0 || $fast = 1 ]]
[[ $peer =~ ^[a-zA-Z0-9_.-]+$ && $peer != -* && $nx =~ ^stratadrive/[a-zA-Z0-9_-]+$ && $label =~ ^[a-zA-Z0-9_-]+$ ]]
: "${CARLA_ENGINE:?}" "${CARLA_SOURCE:?}" "${CARLA_PY:?}" "${CARLA_FIXTURE:?}" "${M12_REMOTE_PLANT:?}"
repo=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -m700 -- "$3"
out=$(realpath "$3")
sha256sum "$M12_REMOTE_PLANT" > "$out/plant.sha256"
remote=$nx/results/$label
ssh_opts=(-o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=yes)
absolute=$(ssh "${ssh_opts[@]}" "$peer" "cd $nx && test ! -e results/$label && pwd")
socket_dir=$(mktemp -d)
export STRATADRIVE_REMOTE_PLANT_SOCKET=$socket_dir/plant
export STRATADRIVE_CARLA_PLANT=1
printf '%s\n' "$absolute/results/$label" >"$out/nx-path"
ssh "${ssh_opts[@]}" -o ExitOnForwardFailure=yes -N -L "$STRATADRIVE_REMOTE_PLANT_SOCKET:$absolute/results/$label/plant.sock" "$peer" >"$out/tunnel.log" 2>&1 &
tunnel=$!
cleanup(){ kill "$tunnel" 2>/dev/null || true; wait "$tunnel" 2>/dev/null || true; rm -f "$STRATADRIVE_REMOTE_PLANT_SOCKET"; rmdir "$socket_dir"; }
trap cleanup EXIT
python3 "$repo/tests/integration/carla/m7_1o_run.py" --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" \
    --python "$CARLA_PY" --fixture "$CARLA_FIXTURE" --runtime "$out/runtime" --output "$out/trial" \
    --vehicle-substeps 320 --solver-work --compact-work --wall-native --m12-absolute-grid --held-steer-sleep \
    --startup-seconds 600 --scenario "$repo/tests/integration/carla/scenarios/m7_integrated_v1.txt" \
    --native-actual "$M12_REMOTE_PLANT" --wall-nullrhi --wall-inline-render --ticks 400 >"$out/carla.log" 2>&1 &
carla=$!
while [[ ! -f $out/trial/plant-request ]]; do kill -0 "$carla" || { wait "$carla"; exit 1; };sleep .1;done
ssh "${ssh_opts[@]}" "$peer" "cd $nx && STRATADRIVE_CARLA_ACTUATOR_2MS=$fast STRATADRIVE_CARLA_PLANT=1 bash src/deploy/m12_2r/run_ecus.sh build ../m12-2-60eeddcc/deps/install/lib results/$label normal" >"$out/nx.log" 2>&1 &
ecus=$!
for _ in {1..80}; do
    if ssh "${ssh_opts[@]}" "$peer" "test -f $remote/central-1.ready && test -f $remote/front-1.ready && test -f $remote/rear-1.ready"; then
        touch "$out/trial/plant-ready"; break
    fi
    kill -0 "$ecus" || break
    sleep .1
done
host_status=0;nx_status=0
wait "$carla" || host_status=$?
wait "$ecus" || nx_status=$?
printf '{"carla":%d,"nx":%d}\n' "$host_status" "$nx_status" >"$out/exits.json"
rsync -a --exclude=sil-io --exclude=epochs --exclude=bootstrap-incidents --exclude=plant.sock "$peer:$remote/" "$out/nx/"
python3 "$repo/deploy/m12_2r/audit_wall.py" "$out/trial" >"$out/journal-audit.json"
python3 "$repo/deploy/m12_2r/audit_integrated.py" "$out" >"$out/integrated-audit.json"
(( host_status == 0 && nx_status == 0 ))
