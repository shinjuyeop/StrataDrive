#!/usr/bin/env bash
# Run from the NX checkout. Only the private fixture network is configured.
set -euo pipefail
if (( $# != 4 )); then
    echo 'Usage: run_ecus.sh BUILD_DIR VSOMEIP_LIB NEW_OUTPUT CASE' >&2
    exit 2
fi
repo=$(cd "$(dirname "$0")/../.." && pwd)
binary=$(realpath "$1/tests/integration/someip/someip_front_adapter")
lib=$(realpath "$2")
mkdir -m 700 -- "$3"
out=$(realpath "$3")
case "$4" in normal|command-loss|central-stop|zone-stop|service-withdraw|central-rejoin|restart-live|socketcan-crc|socketcan-bus-loss|owner-pause|monitor-overrun|leaf-stop) ;; *) exit 2;; esac
args=(STRATADRIVE_THREE_ECU=1 STRATADRIVE_SOMEIP_VCAN=1
      STRATADRIVE_PROCESS_LEAVES=1 STRATADRIVE_NATIVE_WATCH=1 STRATADRIVE_NATIVE_FIFO=1
      STRATADRIVE_NATIVE_TIMING=1 STRATADRIVE_AUX_IO_CPU=0
      "STRATADRIVE_SOMEIP_OBSERVATION_LIB=$lib")
if [[ ${STRATADRIVE_CARLA_PLANT:-0} = 1 ]]; then
    if [[ ${STRATADRIVE_BOUNDED_CLOCK:-0} = 1 ]]; then args+=(STRATADRIVE_BOUNDED_CLOCK=1); fi
    case ${STRATADRIVE_M12_CONTROLLER_HZ:-50} in
        100)
            [[ -n ${STRATADRIVE_M12_ROUTE:-} && ${STRATADRIVE_TARGET_MPS:-} = 0.5 &&
               ${STRATADRIVE_M12_HV_PROFILE:-reference} = reference &&
               ${STRATADRIVE_M12_WHEEL_PHASE:-0} = 0 && ${STRATADRIVE_M12_EAGER_OUTPUTS:-0} = 0 ]]
            args+=(STRATADRIVE_M12_CONTROLLER_HZ=100);;
        50) ;;
        *) exit 2;;
    esac
    case ${STRATADRIVE_M12_CONTROLLER_INPUT_WAIT:-0} in
        1|2)
            [[ ${STRATADRIVE_M12_CONTROLLER_HZ:-50} = 100 ]]
            args+=("STRATADRIVE_M12_CONTROLLER_INPUT_WAIT=$STRATADRIVE_M12_CONTROLLER_INPUT_WAIT");;
        0) ;;
        *) exit 2;;
    esac
    case ${STRATADRIVE_M12_WHEEL_PHASE:-0} in
        1) args+=(STRATADRIVE_M12_WHEEL_PHASE=1);;
        0) ;;
        *) exit 2;;
    esac
    case ${STRATADRIVE_M12_EAGER_OUTPUTS:-0} in
        1) args+=(STRATADRIVE_M12_EAGER_OUTPUTS=1);;
        0) ;;
        *) exit 2;;
    esac
    recording=${STRATADRIVE_M12_RECORDING:-audit}
    case "$recording" in audit|runtime|debug) ;; *) exit 2 ;; esac
    args+=("STRATADRIVE_M12_RECORDING=$recording")
    component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}
    case "$component:$4" in
        :normal) ;;
        central-stop:central-stop|front-stop:zone-stop|service-withdraw:service-withdraw|socketcan-crc:socketcan-crc|socketcan-bus-loss:socketcan-bus-loss) ;;
        rear-stop:zone-stop) args+=(STRATADRIVE_FAULT_REAR=1) ;;
        steering-stop:leaf-stop|brake-stop:leaf-stop|drive-stop:leaf-stop|bms-stop:leaf-stop|power-stop:leaf-stop) args+=("STRATADRIVE_FAULT_LEAF=${component%-stop}") ;;
        *) exit 2;;
    esac
    if [[ -n $component ]]; then args+=("STRATADRIVE_CARLA_COMPONENT_FAULT=$component"); fi
    if [[ -n ${STRATADRIVE_M12_ROUTE:-} ]]; then
        case "$STRATADRIVE_M12_ROUTE" in curve|straight) ;; *) exit 2;; esac
        case "${STRATADRIVE_TARGET_MPS:-}" in 0.5|1.0|2.0) ;; *) exit 2;; esac
        hv_profile=${STRATADRIVE_M12_HV_PROFILE:-reference}
        case "$hv_profile" in
            reference) ;;
            m12-wall10-hv50-v1) [[ $STRATADRIVE_TARGET_MPS = 0.5 && ${STRATADRIVE_BOUNDED_CLOCK:-0} = 1 && ${STRATADRIVE_CARLA_STREAM:-0} = 1 ]] ;;
            *) exit 2 ;;
        esac
        case "${STRATADRIVE_M12_SENSOR_LOSS:-}" in
            "") ;;
            wheel|hv|coil) [[ $STRATADRIVE_M12_ROUTE = straight && $STRATADRIVE_TARGET_MPS = 0.5 && ${STRATADRIVE_NATIVE_DURATION_MS:-} = 8000 ]]
                args+=("STRATADRIVE_M12_SENSOR_LOSS=$STRATADRIVE_M12_SENSOR_LOSS") ;;
            *) exit 2 ;;
        esac
        args+=("STRATADRIVE_M12_HV_PROFILE=$hv_profile")
        case "${STRATADRIVE_M12_STATIONARY_INIT_MS:-0}" in
            0) ;;
            2500) [[ $STRATADRIVE_TARGET_MPS = 0.5 && ${STRATADRIVE_BOUNDED_CLOCK:-0} = 1 ]]
                  args+=(STRATADRIVE_M12_STATIONARY_INIT_MS=2500) ;;
            *) exit 2 ;;
        esac
        profiles="$repo/tests/integration/carla"
        python3 "$profiles/m8_route_contract.py" "$profiles/scenarios/m8_${STRATADRIVE_M12_ROUTE}30_v1.json" "$out/route-points.tmp"
        mv -- "$out/route-points.tmp" "$out/route-points.txt"
        if [[ ${STRATADRIVE_M12_LIVE_PLANNER:-0} = 1 ]]; then
            args+=(STRATADRIVE_M12_LIVE_PLANNER=1)
            PYTHONPATH="$profiles" python3 - "$profiles/scenarios/m8_${STRATADRIVE_M12_ROUTE}30_v1.json" >"$out/planner-load.txt" <<'PYLOAD'
import math,sys
from m8_route_contract import wall_route
# Existing flat-road envelope plus the worst absolute grade over the frozen route.
slope=max(abs(math.sin(math.radians(p["pitch"]))) for p in wall_route(sys.argv[1])["points"])
grade=1696*9.81*slope
print(-grade,200+grade)
PYLOAD
        fi
        args+=("STRATADRIVE_M12_ROUTE=$STRATADRIVE_M12_ROUTE" "STRATADRIVE_TARGET_MPS=$STRATADRIVE_TARGET_MPS")
    fi
    if [[ ${STRATADRIVE_M12_HV_PROFILE:-reference} != reference && -z ${STRATADRIVE_M12_ROUTE:-} ]]; then exit 2; fi
    sha256sum "$binary" > "$out/adapter.sha256"
    duration=${STRATADRIVE_NATIVE_DURATION_MS:-8000}
    plateau=${STRATADRIVE_PLATEAU_MS:-500}
    [[ $duration =~ ^[1-9][0-9]{0,6}$ && $plateau =~ ^[1-9][0-9]{0,6}$ && $plateau -lt $duration ]]
    args+=(STRATADRIVE_CARLA_PLANT=1 "STRATADRIVE_NATIVE_DURATION_MS=$duration" "STRATADRIVE_PLATEAU_MS=$plateau")
    if [[ ${STRATADRIVE_M12_PLANT_SOCKET_TIMING:-0} = 1 ]]; then args+=(STRATADRIVE_M12_PLANT_SOCKET_TIMING=1); fi
    if [[ ${STRATADRIVE_CARLA_STREAM:-0} = 1 ]]; then
        # Disk writers remain SCHED_OTHER. On the dedicated SDK CPUs,
        # service the actual SOME/IP sender and callbacks before formatting logs.
        args+=(STRATADRIVE_CARLA_STREAM=1 STRATADRIVE_SDK_FIFO=1)
    fi
    if [[ ${STRATADRIVE_CARLA_ACTUATOR_2MS:-0} = 1 ]]; then args+=(STRATADRIVE_CARLA_ACTUATOR_2MS=1); fi
else
    if [[ -n ${STRATADRIVE_REJOIN_LEAF:-} ]]; then
        [[ $4 = restart-live && $STRATADRIVE_REJOIN_LEAF =~ ^(steering|brake|drive|bms|power)$ ]]
        args+=("STRATADRIVE_REJOIN_LEAF=$STRATADRIVE_REJOIN_LEAF")
        case $STRATADRIVE_REJOIN_LEAF in drive|bms|power) args+=(STRATADRIVE_FAULT_REAR=1);; esac
    fi
    args+=(STRATADRIVE_SIMPLE_VEHICLE=1 STRATADRIVE_NATIVE_DURATION_MS=2540)
    if [[ ${STRATADRIVE_FAULT_REAR:-0} = 1 ]]; then args+=(STRATADRIVE_FAULT_REAR=1); fi
    if [[ -n ${STRATADRIVE_FAULT_LEAF:-} ]]; then args+=("STRATADRIVE_FAULT_LEAF=$STRATADRIVE_FAULT_LEAF"); fi
fi
if [[ ${STRATADRIVE_CARLA_STREAM:-0} = 1 ]]; then
    python3 "$repo/deploy/m12_2r/runtime_sample.py" "$out" "$((duration/1000+15))" &
    metrics=$!
    tegrastats --interval 1000 >"$out/tegrastats.log" 2>&1 &
    thermal=$!
    trap 'kill "$thermal" "$metrics" 2>/dev/null || true; wait "$thermal" "$metrics" 2>/dev/null || true' EXIT
fi
sudo -n unshare -nm env "${args[@]}" python3 "$repo/tests/integration/someip/front_run.py" \
    --inside "$out" "$binary" "$4"
