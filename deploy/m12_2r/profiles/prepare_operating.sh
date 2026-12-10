#!/usr/bin/env bash
# Keep the frozen M12 experiment reproducible while sharing the M13 sources.
set -euo pipefail
[[ $# = 1 ]] || { echo "Usage: $0 NEW_SOURCE_DIRECTORY" >&2; exit 2; }
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
"$here/prepare_joint_timing.sh" joint50-hv70-ordered-bms100-ack-held-wheel-early-power "$dest"
ancestor=2db0ab041e72ffb6cd7aef9a051cdda44dc71fc7
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
sources=(
    central/vehicle_management/{normal_drive_readiness,normal_stop,vehicle_management}.{cpp,hpp}
    central/coordinator/vehicle_coordinator.{cpp,hpp}
    zone/gateway/async_zone_owner.{cpp,hpp}
    tools/carla/m7_nodrive/{M7NoDrivePort.cpp,bounded_clock.hpp}
    tests/integration/carla/{m7_wall_carla_probe.py,m7_1g/remote_wall_plant.cpp}
    tests/integration/someip/carla_plant.cpp
    deploy/m12_2r/runtime_verdict.py
)
for source in "${sources[@]}"; do
    git -C "$repo" show "$ancestor:$source" > "$scratch/base"
    if ! git merge-file -p "$dest/$source" "$scratch/base" "$repo/$source" > "$scratch/result"; then
        echo "Operating source differs from the frozen M12 base: $source" >&2
        exit 1
    fi
    cat "$scratch/result" > "$dest/$source"
done
cp "$repo/deploy/m12_2r/audit_operating_end.py" "$dest/deploy/m12_2r/"
python3 - "$dest" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])

def replace(path, old, new):
    target = root / path
    text = target.read_text()
    if text.count(old) != 1:
        raise ValueError(f'unexpected frozen source: {path}')
    target.write_text(text.replace(old, new))

old = 'central::VehicleCoordinator core{port,{true,central::CommandRenewal::Host10ms}};'
new = '''central::VehicleCoordinator core{port,{true,central::CommandRenewal::Host10ms, [] {
        const auto* mode = std::getenv("STRATADRIVE_M13_OPERATING");
        return mode && std::string_view(mode) == "1";
    }()}};'''
replace('tests/integration/someip/front_adapter.cpp', old, new)
integrated = 'deploy/m12_2r/run_integrated.sh'
replace(integrated, 'forward=(ssh "${ssh_opts[@]}" -o ControlPath=none',
        'forward=(ssh "${ssh_opts[@]}" -v -o Ciphers=aes128-gcm@openssh.com -o ControlPath=none')
replace(integrated, 'link:|:central-stop|:socketcan-bus-loss|:socketcan-crc)',
        'link:|actuation:|:central-stop|:front-stop|:rear-stop|:socketcan-bus-loss|:socketcan-crc)')
replace(integrated, 'export STRATADRIVE_CARLA_PLANT=1', '''
[[ $timing = bounded-v1 && $stream = 1 && $bounded = 1 && $speed = 0.5 && -n $route ]]
export STRATADRIVE_M13_OPERATING=1 STRATADRIVE_M13_END_AT_HOLD=0
export STRATADRIVE_M13_EXECUTION=service-v2
if [[ -z $fault && -z $component && -z $loss ]]; then
    export STRATADRIVE_M13_END_AT_HOLD=1
fi
printf '%s\\n' 'operating-v1' > "$out/operating-profile.txt"
printf '%s\\n' "$STRATADRIVE_M13_EXECUTION" > "$out/execution-policy.txt"
printf '%s\\n' 'certified-horizon' > "$out/clock-policy.txt"
printf '%s\\n' 'aes128-gcm@openssh.com' > "$out/tunnel-policy.txt"
export STRATADRIVE_CARLA_PLANT=1''')
replace(integrated, 'STRATADRIVE_CARLA_PLANT=1 bash $nxsrc',
        'STRATADRIVE_CARLA_PLANT=1 STRATADRIVE_M13_OPERATING=1 '
        'STRATADRIVE_M13_EXECUTION=$STRATADRIVE_M13_EXECUTION '
        'STRATADRIVE_M13_END_AT_HOLD=$STRATADRIVE_M13_END_AT_HOLD bash $nxsrc')
replace(integrated, 'normal_ok=1\n', '''normal_ok=1
wire_cap=$ticks
if actual_ticks=$(python3 "$repo/deploy/m12_2r/audit_operating_end.py" "$out" "$ticks"); then
    ticks=$actual_ticks
else
    normal_ok=0
fi
''')
replace(integrated, '--ticks "$ticks" --plateau-ms "$plateau" --target-mps "$speed" "${route_audit[@]}"',
        '--ticks "$ticks" --wire-cap "$wire_cap" --plateau-ms "$plateau" --target-mps "$speed" "${route_audit[@]}"')
replace('deploy/m12_2r/run_ecus.sh', '    component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}', '''
    [[ ${STRATADRIVE_M13_OPERATING:-0} = 1 && ${STRATADRIVE_M12_TIMING_PROFILE:-strict} = bounded-v1 ]]
    [[ ${STRATADRIVE_M13_EXECUTION:-} = service-v2 ]]
    args+=(STRATADRIVE_M13_EXECUTION=service-v2)
    case "${STRATADRIVE_M13_END_AT_HOLD:-0}" in
        0|1) args+=(STRATADRIVE_M13_OPERATING=1 "STRATADRIVE_M13_END_AT_HOLD=${STRATADRIVE_M13_END_AT_HOLD:-0}");;
        *) exit 2;;
    esac
    component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}''')
PY
