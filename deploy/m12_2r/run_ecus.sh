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
        profiles="$repo/tests/integration/carla"
        python3 "$profiles/m8_route_contract.py" "$profiles/scenarios/m8_${STRATADRIVE_M12_ROUTE}30_v1.json" "$out/route-points.txt"
        args+=("STRATADRIVE_M12_ROUTE=$STRATADRIVE_M12_ROUTE" "STRATADRIVE_TARGET_MPS=$STRATADRIVE_TARGET_MPS")
    fi
    sha256sum "$binary" > "$out/adapter.sha256"
    duration=${STRATADRIVE_NATIVE_DURATION_MS:-8000}
    plateau=${STRATADRIVE_PLATEAU_MS:-500}
    [[ $duration =~ ^[1-9][0-9]{0,6}$ && $plateau =~ ^[1-9][0-9]{0,6}$ && $plateau -lt $duration ]]
    args+=(STRATADRIVE_CARLA_PLANT=1 "STRATADRIVE_NATIVE_DURATION_MS=$duration" "STRATADRIVE_PLATEAU_MS=$plateau")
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
