#!/usr/bin/env bash
# Dedicated CARLA trial. Both result directories are new.
set -euo pipefail
if (( $# != 4 )); then echo 'Usage: run_integrated.sh SSH_ALIAS NX_PROJECT NEW_HOST_OUTPUT NX_RUN_NAME' >&2; exit 2; fi
peer=$1 nx=$2 label=$4
export STRATADRIVE_M12_RECORDING=${STRATADRIVE_M12_RECORDING:-audit}
case "$STRATADRIVE_M12_RECORDING" in audit|runtime|debug) ;; *) exit 2 ;; esac
ticks=${STRATADRIVE_WALL_TICKS:-800}
plateau=${STRATADRIVE_PLATEAU_MS:-500}
[[ $ticks =~ ^[1-9][0-9]{0,5}$ && $plateau =~ ^[1-9][0-9]{0,6}$ && $plateau -lt $((ticks*10)) ]]
export STRATADRIVE_NATIVE_DURATION_MS=$((ticks*10))
export STRATADRIVE_M12_ENGINE_CLOSE=${STRATADRIVE_M12_ENGINE_CLOSE:-1}
[[ $STRATADRIVE_M12_ENGINE_CLOSE = 0 || $STRATADRIVE_M12_ENGINE_CLOSE = 1 ]]
game_priority=${STRATADRIVE_M12_GAME_PRIORITY:-0}
[[ $game_priority = 0 || $game_priority = 10 ]]
tunnel_priority=${STRATADRIVE_M12_TUNNEL_PRIORITY:-0}
[[ $tunnel_priority = 0 || $tunnel_priority = 8 ]]
eager=${STRATADRIVE_M12_EAGER_OUTPUTS:-0}
[[ $eager = 0 || $eager = 1 ]]
controller_hz=${STRATADRIVE_M12_CONTROLLER_HZ:-50}
[[ $controller_hz = 50 || $controller_hz = 100 ]]
controller_input_wait=${STRATADRIVE_M12_CONTROLLER_INPUT_WAIT:-0}
[[ $controller_input_wait = 0 || ( ( $controller_input_wait = 1 || $controller_input_wait = 2 ) && $controller_hz = 100 ) ]]
socket_timing=${STRATADRIVE_M12_PLANT_SOCKET_TIMING:-0}
[[ $socket_timing = 0 || $socket_timing = 1 ]]
wheel_phase=${STRATADRIVE_M12_WHEEL_PHASE:-0}
[[ $wheel_phase = 0 || $wheel_phase = 1 ]]
fast=${STRATADRIVE_CARLA_ACTUATOR_2MS:-0}
[[ $fast = 0 || $fast = 1 ]]
[[ $peer =~ ^[a-zA-Z0-9_.-]+$ && $peer != -* && $nx =~ ^stratadrive/[a-zA-Z0-9_-]+$ && $label =~ ^[a-zA-Z0-9_-]+$ ]]
: "${CARLA_ENGINE:?}" "${CARLA_SOURCE:?}" "${CARLA_PY:?}" "${CARLA_FIXTURE:?}" "${M12_REMOTE_PLANT:?}"
repo=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -m700 -- "$3"
out=$(realpath "$3")
printf '%s\n' "$STRATADRIVE_M12_RECORDING" >"$out/recording-profile.txt"
unset STRATADRIVE_M12_WAL_FILE
if [[ -n ${STRATADRIVE_M12_WAL_ROOT:-} ]]; then
    wal_dir=$(realpath -e -- "$STRATADRIVE_M12_WAL_ROOT")/$label
    mkdir -m700 -- "$wal_dir"
    export STRATADRIVE_M12_WAL_FILE=$wal_dir/native-ev.sqlite
fi
# Optional: keep the buffered high-rate wire capture off the WAL block device.
# The capture is never fsynced during a run, so its dirty pages expire together
# (vm.dirty_expire_centisecs) and the bulk writeback can delay the WAL fsync.
wire_dir=
if [[ -n ${STRATADRIVE_M12_WIRE_ROOT:-} ]]; then
    [[ -n ${wal_dir:-} ]]
    wire_dir=$(realpath -e -- "$STRATADRIVE_M12_WIRE_ROOT")/$label
    mkdir -m700 -- "$wire_dir"
    if [[ $(stat -c %d -- "$wire_dir") == $(stat -c %d -- "$wal_dir") ]]; then
        echo 'STRATADRIVE_M12_WIRE_ROOT must be on a different device from the WAL' >&2; exit 2
    fi
fi
sha256sum "$M12_REMOTE_PLANT" > "$out/plant.sha256"
fault=${STRATADRIVE_WALL_FAULT:-}
case "$fault" in ""|actuation|actual|link) ;; *) exit 2;; esac
component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}
case "$component" in ""|central-stop|front-stop|rear-stop|steering-stop|brake-stop|drive-stop|bms-stop|power-stop|service-withdraw|socketcan-crc|socketcan-bus-loss) ;; *) exit 2;; esac
[[ -z $component || ( -z $fault && $ticks = 800 ) ]]
nxcase=normal
case "$component" in
    front-stop|rear-stop) nxcase=zone-stop ;;
    steering-stop|brake-stop|drive-stop|bms-stop|power-stop) nxcase=leaf-stop ;;
    ?*) nxcase=$component ;;
esac
delay_us=${STRATADRIVE_PROOF_DELAY_US:-0}
[[ $delay_us =~ ^(0|[1-9][0-9]{0,3})$ && $delay_us -le 1000 ]]
route=${STRATADRIVE_M12_ROUTE:-}
route_args=()
if [[ -z $route ]]; then unset STRATADRIVE_M12_ROUTE; fi
speed=${STRATADRIVE_TARGET_MPS:-0.5}
case "$route" in ""|curve|straight) ;; *) exit 2;; esac
case "$speed:$route" in 0.5:*|1.0:curve|1.0:straight|2.0:curve|2.0:straight) ;; *) exit 2;; esac
bounded=${STRATADRIVE_BOUNDED_CLOCK:-0}
[[ $bounded = 0 || $bounded = 1 ]]
nxsrc=${STRATADRIVE_M12_NX_SOURCE:-src}
[[ $nxsrc =~ ^src(-[a-zA-Z0-9_-]+)?$ ]]
nxbuild=${STRATADRIVE_M12_NX_BUILD:-build}
[[ $nxbuild =~ ^build(-[a-zA-Z0-9_-]+)?$ ]]
if [[ -n $route ]]; then
    route_args=(--wall-route-profile "$repo/tests/integration/carla/scenarios/m8_${route}30_v1.json")
    [[ -z $fault && -z $component ]]
fi
stream=${STRATADRIVE_CARLA_STREAM:-0}
[[ $stream = 0 || $stream = 1 ]]
hv_profile=${STRATADRIVE_M12_HV_PROFILE:-reference}
hv_ms=30
case "$hv_profile" in
    reference) ;;
    m12-wall10-hv50-v1)
        [[ $bounded = 1 && $speed = 0.5 && -n $route && $stream = 1 ]]
        hv_ms=50 ;;
    *) exit 2 ;;
esac
export STRATADRIVE_M12_HV_PROFILE="$hv_profile"
if [[ $controller_hz = 100 ]]; then
    [[ $speed = 0.5 && -n $route && $hv_profile = reference && $wheel_phase = 0 && $eager = 0 ]]
fi
printf '%s\n' "$controller_hz" >"$out/controller-hz.txt"
printf '%s\n' "$controller_input_wait" >"$out/controller-input-wait.txt"
live_planner=${STRATADRIVE_M12_LIVE_PLANNER:-0}
case "$live_planner" in 0) ;; 1) [[ -n $route && $bounded = 1 && $speed = 0.5 && -n ${STRATADRIVE_M12_SHADOW_CONFIG:-} ]] ;; *) exit 2 ;; esac
dwell=${STRATADRIVE_M12_STATIONARY_INIT_MS:-0}
case "$dwell" in 0) ;; 2500) [[ -n $route && $speed = 0.5 && $bounded = 1 && $stream = 1 ]] ;; *) exit 2 ;; esac
loss=${STRATADRIVE_M12_SENSOR_LOSS:-}
case "$loss" in
    "") ;;
    wheel|hv|coil) [[ $route = straight && $bounded = 1 && $speed = 0.5 && $ticks = 800 && $stream = 1 && -z $fault && -z $component ]] ;;
    *) exit 2 ;;
esac
printf '%s\n' "$hv_profile" >"$out/hv-profile.txt"
if [[ -n $loss ]]; then printf '%s\n' "$loss" >"$out/sensor-loss.txt"; fi
if ((ticks>950 || stream)); then
    stream=1
    export STRATADRIVE_CARLA_STREAM=1 STRATADRIVE_M12_EVIDENCE_DIR="$out/engine-spool"
    if [[ -n ${STRATADRIVE_M12_SPOOL_ROOT:-} ]]; then
        spool=$(realpath -e -- "$STRATADRIVE_M12_SPOOL_ROOT")/$label
        mkdir -m700 -- "$spool"
        ln -s -- "$spool" "$STRATADRIVE_M12_EVIDENCE_DIR"
    else
        mkdir -m700 "$STRATADRIVE_M12_EVIDENCE_DIR"
    fi
    python3 - "$out" "${wire_dir:-${wal_dir:-$out}}" "${wal_dir:-$out}" "$STRATADRIVE_M12_EVIDENCE_DIR" <<'PYSTORAGE'
import json, os, sys
from pathlib import Path
out, wire, wal, spool = map(Path, sys.argv[1:])
devices = {}
for name, path in (('wire', wire), ('wal', wal), ('engine_spool', spool)):
    dev = path.stat().st_dev
    devices[name] = f'{os.major(dev)}:{os.minor(dev)}'
profile = dict(devices=devices, wire_timing_requested=os.getenv('STRATADRIVE_M12_WIRE_TIMING') == '1',
               wire_reserve_requested=os.getenv('STRATADRIVE_M12_WIRE_RESERVE') == '1')
with (out/'storage-profile.json').open('x') as stream:
    json.dump(profile, stream, indent=2)
PYSTORAGE
fi
remote=$nx/results/$label
ssh_opts=(-o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=yes)
absolute=$(ssh "${ssh_opts[@]}" "$peer" "cd $nx && test ! -e results/$label && pwd")
socket_dir=$(mktemp -d)
export STRATADRIVE_REMOTE_PLANT_SOCKET=$socket_dir/plant
wire_socket=$STRATADRIVE_REMOTE_PLANT_SOCKET
if ((delay_us)); then wire_socket=$socket_dir/upstream; fi
export STRATADRIVE_CARLA_PLANT=1
printf '%s\n' "$absolute/results/$label" >"$out/nx-path"
forward=(ssh "${ssh_opts[@]}" -o ControlPath=none -o ExitOnForwardFailure=yes -N -L "$wire_socket:$absolute/results/$label/plant.sock" "$peer")
if ((tunnel_priority)); then forward=(chrt -f "$tunnel_priority" "${forward[@]}"); fi
"${forward[@]}" >"$out/tunnel.log" 2>&1 &
tunnel=$!
relay=
cleanup(){ if [[ -n ${host_metrics:-} ]]; then kill "$host_metrics" 2>/dev/null || true; wait "$host_metrics" 2>/dev/null || true; fi; if [[ -n $relay ]]; then kill "$relay" 2>/dev/null || true; wait "$relay" 2>/dev/null || true; fi; kill "$tunnel" 2>/dev/null || true; wait "$tunnel" 2>/dev/null || true; rm -f "$STRATADRIVE_REMOTE_PLANT_SOCKET" "$wire_socket"; rmdir "$socket_dir"; }
trap cleanup EXIT
while [[ ! -S $wire_socket ]]; do kill -0 "$tunnel" || { wait "$tunnel"; exit 1; }; sleep .05; done
python3 - "$out/tunnel-schedule.json" "$tunnel" "$tunnel_priority" <<'PY'
import json
import os
import sys
path, pid, requested = sys.argv[1:]
pid, requested = int(pid), int(requested)
policy = os.sched_getscheduler(pid)
priority = os.sched_getparam(pid).sched_priority
if priority != requested or policy != (os.SCHED_FIFO if requested else os.SCHED_OTHER):
    raise RuntimeError("unexpected SSH forwarding process schedule")
with open(path, "x") as stream:
    json.dump(dict(pid=pid, policy=policy, priority=priority), stream)
PY
if ((delay_us)); then
    python3 "$repo/deploy/m12_2r/proof_delay.py" "$STRATADRIVE_REMOTE_PLANT_SOCKET" "$wire_socket" "$delay_us" "$out/proof-delay.csv" >"$out/relay.log" 2>&1 &
    relay=$!
fi
render_options=(--wall-nullrhi --wall-inline-render)
if [[ -n ${STRATADRIVE_M12_SHADOW_CONFIG:-} ]]; then
    STRATADRIVE_M12_SHADOW_CONFIG=$(realpath -e -- "$STRATADRIVE_M12_SHADOW_CONFIG")
    export STRATADRIVE_M12_SHADOW_CONFIG
    render_options=(--cameras --wall-warmup-ticks 150)
    if [[ ${STRATADRIVE_M12_SHADOW_INLINE_RENDER:-0} = 1 ]]; then render_options+=(--wall-inline-render); fi
fi
python3 "$repo/tests/integration/carla/m7_1o_run.py" --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" \
    --python "$CARLA_PY" --fixture "$CARLA_FIXTURE" --runtime "$out/runtime" --output "$out/trial" \
    --wall-hv-dependency-ms "$hv_ms" --vehicle-substeps 320 --solver-work --compact-work --wall-native --m12-absolute-grid --held-steer-sleep --wall-server-priority "$game_priority" \
    --startup-seconds 600 --scenario "$repo/tests/integration/carla/scenarios/m7_integrated_v1.txt" \
    "${route_args[@]}" --native-actual "$M12_REMOTE_PLANT" "${render_options[@]}" --ticks "$ticks" >"$out/carla.log" 2>&1 &
carla=$!
while [[ ! -f $out/trial/plant-request ]]; do kill -0 "$carla" || { wait "$carla"; exit 1; };sleep .1;done
# A cold editor can spend the entire sampling budget loading a map. Start the
# Host scheduler and disk counters at the same pre-arm barrier on both routes.
if ((stream)); then
    python3 "$repo/deploy/m12_2r/runtime_sample.py" "$out" "$((ticks/100+120))" &
    host_metrics=$!
fi
# Place the bounded high-rate wire capture beside the WAL before native startup.
# The probe waits at plant-request until all 8 roles have been launched.
if ((stream)) && [[ -n $wire_dir ]]; then
    ln -s -- "$wire_dir/native-wire.bin" "$out/trial/native-wire.bin"
elif ((stream)) && [[ -n ${wal_dir:-} ]]; then
    ln -s -- "$wal_dir/native-wire.bin" "$out/trial/native-wire.bin"
fi
ssh "${ssh_opts[@]}" "$peer" "cd $nx && STRATADRIVE_M12_CONTROLLER_HZ=$controller_hz STRATADRIVE_M12_CONTROLLER_INPUT_WAIT=$controller_input_wait STRATADRIVE_M12_PLANT_SOCKET_TIMING=$socket_timing STRATADRIVE_M12_WHEEL_PHASE=$wheel_phase STRATADRIVE_M12_EAGER_OUTPUTS=$eager STRATADRIVE_M12_STATIONARY_INIT_MS=$dwell STRATADRIVE_M12_SENSOR_LOSS=$loss STRATADRIVE_M12_LIVE_PLANNER=$live_planner STRATADRIVE_M12_HV_PROFILE=$hv_profile STRATADRIVE_M12_RECORDING=$STRATADRIVE_M12_RECORDING STRATADRIVE_BOUNDED_CLOCK=$bounded STRATADRIVE_M12_ROUTE=$route STRATADRIVE_TARGET_MPS=$speed STRATADRIVE_CARLA_COMPONENT_FAULT=$component STRATADRIVE_CARLA_STREAM=$stream STRATADRIVE_NATIVE_DURATION_MS=$STRATADRIVE_NATIVE_DURATION_MS STRATADRIVE_PLATEAU_MS=$plateau STRATADRIVE_CARLA_ACTUATOR_2MS=$fast STRATADRIVE_CARLA_PLANT=1 bash $nxsrc/deploy/m12_2r/run_ecus.sh $nxbuild ../m12-2-60eeddcc/deps/install/lib results/$label $nxcase" >"$out/nx.log" 2>&1 &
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
shadow_ok=1
if [[ -n ${STRATADRIVE_M12_SHADOW_CONFIG:-} ]]; then
    python3 "$repo/deploy/m12_2r/audit_camera_shadow.py" delivery "$out/trial" >"$out/shadow-delivery.json" || shadow_ok=0
    if [[ -n ${STRATADRIVE_M12_CAMERA_READBACK:-} ]]; then
        for sensor in rgb depth; do
            if ! grep -q "^M12_CAPTURE $sensor " "$out/runtime/server.log"; then
                echo "Selected camera readback was not observed for $sensor" >&2
                shadow_ok=0
            fi
        done
    fi
fi
if (( live_planner )); then
    python3 "$repo/deploy/m12_2r/audit_live_plan.py" "$out" --plateau-ms "$plateau" >"$out/live-plan-audit.json" || shadow_ok=0
fi
if [[ $STRATADRIVE_M12_RECORDING != audit ]]; then
    python3 - "$out/trial/native-recording.json" "$STRATADRIVE_M12_RECORDING" <<'PYPROFILE'
import json, sys
with open(sys.argv[1]) as stream:
    status = json.load(stream)
if status["profile"] != sys.argv[2]:
    raise ValueError("Plant recording profile mismatch")
PYPROFILE
fi
evidence_ok=1
python3 "$repo/deploy/m12_2r/audit_wall.py" "$out/trial" >"$out/journal-audit.json" || evidence_ok=0
python3 "$repo/deploy/m12_2r/audit_integrated.py" "$out" >"$out/integrated-audit.json" || evidence_ok=0
if [[ -n $relay ]]; then wait "$relay"; relay=; fi
if [[ -n $fault || -n $component || -n $loss ]]; then
    python3 "$repo/deploy/m12_2r/audit_fault.py" "$out" >"$out/fault-audit.json"
    (( host_status == 0 && shadow_ok && evidence_ok ))
    exit
fi
normal_ok=1
python3 "$repo/deploy/m12_2r/audit_stability.py" "$out" --ticks "$ticks" --plateau-ms "$plateau" --target-mps "$speed" >"$out/stability.json" || normal_ok=0
route_audit=()
if [[ -n $route ]]; then
    python3 "$repo/deploy/m12_2r/audit_route.py" "$out" "${route_args[1]}" "$speed" >"$out/route-audit.json" || normal_ok=0
    route_audit=(--route-audit "$out/route-audit.json")
fi
if [[ -s $out/trial/native-recording.json && $stream == 1 ]]; then
    python3 "$repo/deploy/m12_2r/runtime_verdict.py" "$out" --profile "$STRATADRIVE_M12_RECORDING" \
        --ticks "$ticks" --plateau-ms "$plateau" --target-mps "$speed" "${route_audit[@]}" >"$out/runtime-verdict.json"
fi
(( normal_ok && shadow_ok && evidence_ok && host_status == 0 && nx_status == 0 ))
