#!/usr/bin/env bash
# Explicit CARLA wall-runtime fixture. All windows and ports belong to this run.
set -euo pipefail
if (( $# != 5 )); then
    echo 'Usage: run_wall.sh SSH_ALIAS NX_ROOT NEW_OUTPUT FIRST_PORT wall10|wall10-view|wall5-study|wall5-cut' >&2
    exit 2
fi
host=$1 nx=$2 port=$4 mode=$5
[[ $host =~ ^[a-zA-Z0-9_.-]+$ && $host != -* && $nx =~ ^stratadrive/[a-zA-Z0-9_.-]+$ ]]
[[ $port =~ ^[1-9][0-9]{3,4}$ && $port -le 65533 ]]
: "${CARLA_ENGINE:?}" "${CARLA_SOURCE:?}" "${CARLA_PY:?}" "${CARLA_FIXTURE:?}" "${M12_WALL_PLANT:?}"
case "$mode" in
    wall10) options=(--wall-nullrhi --ticks 400);;
    wall10-view) options=(--cameras --wall-live-view --wall-warmup-ticks 150 --ticks 400);;
    wall5-study|wall5-cut) options=(--wall-nullrhi --wall-inline-render --wall-step-ms 5 --wall-hv-dependency-ms 50 --ticks 900);;
    *) exit 2;;
esac
repo=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -m 700 -- "$3"
out=$(realpath "$3")
run=$(python3 -c 'from secrets import token_hex; print(token_hex(16))')
remote="results/observer-$run"
echo "$remote" >"$out/nx-result-path"
opts=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=5)
pids=()
target=
cleanup() {
    if [[ -n $target ]] && kill -0 "$target" 2>/dev/null; then
        ssh "${opts[@]}" "$host" "test ! -d $nx/$remote || touch $nx/$remote/cancel" || true
    fi
    for pid in $(jobs -pr); do kill "$pid" 2>/dev/null || true; done
    for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT
for delta in 0 1 2; do
    p=$((port+delta))
    ssh "${opts[@]}" -o ControlMaster=no -N -L "127.0.0.1:$p:127.0.0.1:$p" "$host" &
    pids+=("$!")
done
ssh "${opts[@]}" "$host" "cd $nx && exec timeout 12m python3 src/deploy/m12_2r/feedback_observer.py target --run $run --port $port --output $remote --library build/tests/integration/someip/libm12_speed_observer.so" >"$out/nx.log" 2>&1 &
target=$!;pids+=("$target")
for _ in {1..30}; do
    ssh "${opts[@]}" "$host" "test -f $nx/$remote/ready" && break
    kill -0 "$target";sleep .2
done
ssh "${opts[@]}" "$host" "test -f $nx/$remote/ready"
if [[ $mode = wall5-cut ]]; then
    options+=(--native-fault observer-loss)
    export STRATADRIVE_M12_LINK_GUARD="$out/guard.sock"
    (
        for _ in {1..1800}; do
            if [[ -s $out/bridge/moving ]]; then
                kill -0 "${pids[0]}" "${pids[1]}" "${pids[2]}" || exit 1
                python3 -c 'import time;print(time.monotonic_ns())' >"$out/cut-ns"
                kill "${pids[0]}" "${pids[1]}" "${pids[2]}" || exit 1
                touch "$out/tunnels-signalled"
                break
            fi
            sleep .05
        done
    ) &
    pids+=("$!")
fi
export STRATADRIVE_M12_WHEEL_OBSERVER="$out/wheel.sock"
python3 "$repo/deploy/m12_2r/feedback_observer.py" host --run "$run" --port "$port" \
    --output "$out/bridge" --local "$STRATADRIVE_M12_WHEEL_OBSERVER" >"$out/host.log" 2>&1 &
bridge=$!;pids+=("$bridge")
for _ in {1..50}; do [[ -S $STRATADRIVE_M12_WHEEL_OBSERVER ]] && break;kill -0 "$bridge";sleep .1;done
[[ -S $STRATADRIVE_M12_WHEEL_OBSERVER ]]
status=0
python3 "$repo/tests/integration/carla/m7_1o_run.py" --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" \
    --python "$CARLA_PY" --fixture "$CARLA_FIXTURE" --runtime "$out/runtime" --output "$out/trial" \
    --vehicle-substeps 320 --solver-work --compact-work --wall-native --m12-absolute-grid --held-steer-sleep \
    --startup-seconds 600 --scenario "$repo/tests/integration/carla/scenarios/m7_integrated_v1.txt" \
    --native-actual "$M12_WALL_PLANT" "${options[@]}" >"$out/carla.log" 2>&1 || status=$?
if [[ -f $out/bridge/observing ]]; then
    bridge_status=0; target_status=0
    wait "$bridge" || bridge_status=$?
    wait "$target" || target_status=$?
    printf '{"carla":%d,"relay":%d,"target":%d}\n' "$status" "$bridge_status" "$target_status" >"$out/exits.json"
    scp -q "${opts[@]}" -- "$host:$nx/$remote/controller.jsonl" "$out/"
    if [[ $mode = wall5-cut && $status = 0 && -f $out/tunnels-signalled ]]; then
        python3 "$repo/tests/integration/carla/audit_m7_wall_carla.py" "$out/trial" --output "$out/physics-audit.json"
        python3 "$repo/deploy/m12_2r/audit_wall.py" "$out/trial" >"$out/journal-audit.json"
        python3 "$repo/deploy/m12_2r/audit_cut.py" "$out" "$out/physics-audit.json" >"$out/cut-audit.json"
    elif (( bridge_status || target_status )) || [[ $mode = wall5-cut ]]; then
        status=1
    fi
else
    status=1
fi
exit "$status"
