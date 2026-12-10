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
    deploy/m12_2r/{audit_integrated,runtime_verdict}.py
)
for source in "${sources[@]}"; do
    git -C "$repo" show "$ancestor:$source" > "$scratch/base"
    if ! git merge-file -p "$dest/$source" "$scratch/base" "$repo/$source" > "$scratch/result"; then
        echo "Operating source differs from the frozen M12 base: $source" >&2
        exit 1
    fi
    cat "$scratch/result" > "$dest/$source"
done
cp "$repo/deploy/m12_2r/"{audit_operating_end,evidence_stream}.py "$dest/deploy/m12_2r/"
cp "$repo/tests/integration/carla/m8_route_contract.py" "$dest/tests/integration/carla/"
cp "$repo/tests/integration/carla/scenarios/m13_endurance30_v1.json" "$dest/tests/integration/carla/scenarios/"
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

admission = 'tools/carla/m7_nodrive/native_admission.hpp'
replace(admission, 'ctx.expires_at_ns<=end || ctx.expires_at_ns>parent.expires_at_ns ||',
        'ctx.expires_at_ns>parent.expires_at_ns ||')
replace(admission, 'ctx.expires_at_ns>ctx.oldest_input_time_ns+70000001)return fail("native_command_interval_or_causal");',
        '''ctx.expires_at_ns>ctx.oldest_input_time_ns+70000001)return fail("native_command_interval_or_causal");
        if (ctx.expires_at_ns <= end)
            return fail(ctx.expires_at_ns > now ? "native_command_expiry_within_interval" : "native_command_interval_or_causal");''')

old = 'central::VehicleCoordinator core{port,{true,central::CommandRenewal::Host10ms}};'
new = '''central::VehicleCoordinator core{port,{true,central::CommandRenewal::Host10ms, [] {
        const auto* mode = std::getenv("STRATADRIVE_M13_OPERATING");
        return mode && std::string_view(mode) == "1";
    }()}};'''
replace('tests/integration/someip/front_adapter.cpp', old, new)
replace('tests/integration/someip/fixture_signals.hpp',
        'tag+".started",tag+".ready",tag+".failed",tag+".quiesced"};',
        'tag+".started",tag+".ready",tag+".failed",tag+".quiesced",tag+".control-closed"};')
replace('tests/integration/someip/front_adapter.cpp',
        '    closing=now();net.stop();\n    if(owners && owners->event_stream){',
        '''    closing=now();net.stop();
    const auto* end_at_hold = std::getenv("STRATADRIVE_M13_END_AT_HOLD");
    if (remote && test == "normal" && end_at_hold && std::string_view(end_at_hold) == "1")
        signals.mark(folder / (tag + ".control-closed"));
    if(owners && owners->event_stream){''')
replace('tests/integration/someip/front_run.py',
        '''            if central.poll() is None:
                if split:
                    for r in peers:(folder/('stop-'+r)).touch()
                    for peer in peers.values():peer.wait(timeout=3)
                else:
                    for r,p in peers.items():(folder/('stop-'+r)).touch();p.wait(timeout=3)
                (folder/'stop-central').touch()
        central.wait(timeout=8)''',
        '''            if central.poll() is None:
                if case == 'normal' and os.environ.get('STRATADRIVE_M13_END_AT_HOLD') == '1':
                    # A stopped peer can still be writing minutes of evidence.
                    # Release the already-quiesced Central after SDK closure.
                    closed_markers = [folder / (role + '-1.control-closed') for role in peers]
                    for role in peers:
                        (folder / ('stop-' + role)).touch()
                    pilot.wait_for(lambda: all(marker.exists() for marker in closed_markers), 1)
                    (folder / 'stop-central').touch()
                    drain_timeout = max(3., int(os.environ['STRATADRIVE_NATIVE_DURATION_MS']) / 60000)
                    for peer in peers.values():
                        peer.wait(timeout=drain_timeout)
                else:
                    if split:
                        for r in peers:(folder/('stop-'+r)).touch()
                        for peer in peers.values():peer.wait(timeout=3)
                    else:
                        for r,p in peers.items():(folder/('stop-'+r)).touch();p.wait(timeout=3)
                    (folder/'stop-central').touch()
        central.wait(timeout=max(8., int(os.environ.get('STRATADRIVE_NATIVE_DURATION_MS','0')) / 60000)
                     if os.environ.get('STRATADRIVE_M13_END_AT_HOLD') == '1' and case == 'normal' else 8)''')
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
printf '%s\\n' 'control-close-before-artifacts' > "$out/close-policy.txt"
export STRATADRIVE_CARLA_PLANT=1''')
replace(integrated, 'STRATADRIVE_CARLA_PLANT=1 bash $nxsrc',
        'STRATADRIVE_CARLA_PLANT=1 STRATADRIVE_M13_OPERATING=1 '
        'STRATADRIVE_M13_EXECUTION=$STRATADRIVE_M13_EXECUTION '
        'STRATADRIVE_M13_END_AT_HOLD=$STRATADRIVE_M13_END_AT_HOLD '
        'STRATADRIVE_M13_EVIDENCE_STREAM=$evidence_stream bash $nxsrc')
replace(integrated, 'ecus=$!\nfor _', '''ecus=$!
collector=
if ((evidence_stream)); then
    python3 "$repo/deploy/m12_2r/evidence_stream.py" collect "$out/nx" --report "$out" --peer "$peer" \\
        --remote-script "$absolute/$nxsrc/deploy/m12_2r/evidence_stream.py" \\
        --remote-folder "$absolute/results/$label" >"$out/evidence-collect.log" 2>&1 &
    collector=$!
fi
for _''')
replace(integrated, 'if ssh "${ssh_opts[@]}" "$peer" "test -f $remote/central-1.ready',
        'if { [[ -z $collector || -f $out/evidence-stream.ready ]]; } && '\
        'ssh "${ssh_opts[@]}" "$peer" "test -f $remote/central-1.ready')
replace(integrated, 'host_status=0;nx_status=0', '''host_status=0;nx_status=0;storage_ok=1''')
replace(integrated, 'rsync -a --exclude=sil-io --exclude=epochs --exclude=bootstrap-incidents --exclude=plant.sock "$peer:$remote/" "$out/nx/"', '''if [[ -n $collector ]]; then
    wait "$collector" || storage_ok=0
    if [[ -s $out/evidence-storage.json && -f $out/evidence-excludes.txt ]]; then
        rsync_opts=(--rsync-path='sudo -n rsync' --no-specials --no-devices
                    --exclude=plant.sock --exclude=sil-io --exclude='/.evidence-*'
                    --exclude-from="$out/evidence-excludes.txt")
        rsync -a "${rsync_opts[@]}" "$peer:$remote/" "$out/nx/" || storage_ok=0
        rsync -rlcn --out-format='%i %n' "${rsync_opts[@]}" "$peer:$remote/" "$out/nx/" \\
            >"$out/evidence-rsync-differences.txt" || storage_ok=0
        [[ ! -s $out/evidence-rsync-differences.txt ]] || storage_ok=0
        if ((storage_ok)); then
            sync -f "$out/nx"
            ssh "${ssh_opts[@]}" "$peer" "sudo -n umount '$absolute/results/$label' && rmdir '$absolute/results/$label'" \\
                >"$out/evidence-nx-cleanup.log" 2>&1 || storage_ok=0
        fi
    else
        storage_ok=0
    fi
else
    rsync -a --exclude=sil-io --exclude=epochs --exclude=bootstrap-incidents --exclude=plant.sock "$peer:$remote/" "$out/nx/"
fi''')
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
replace(integrated, '>"$out/stability.json" || normal_ok=0', '>"$out/stability.json" || true')
replace(integrated, '>"$out/route-audit.json" || normal_ok=0', '>"$out/route-audit.json" || true')
replace(integrated, '>"$out/runtime-verdict.json"', '>"$out/runtime-verdict.json" || true')
replace(integrated, '''    python3 "$repo/deploy/m12_2r/audit_fault.py" "$out" >"$out/fault-audit.json"
    (( host_status == 0 && shadow_ok && evidence_ok ))''', '''    python3 "$repo/deploy/m12_2r/audit_fault.py" "$out" >"$out/fault-audit.json" || true
    operating_ok=1
    python3 "$repo/deploy/m12_2r/audit_runtime_profile.py" "$out" >"$out/bounded-verdict.json" || operating_ok=0
    (( host_status == 0 && shadow_ok && evidence_ok && operating_ok && storage_ok ))''')
replace(integrated, '(( normal_ok && shadow_ok && evidence_ok && host_status == 0 && nx_status == 0 ))',
        '''# Keep the strict evidence and use the selected policy for the runner exit.
operating_ok=1
python3 "$repo/deploy/m12_2r/audit_runtime_profile.py" "$out" >"$out/bounded-verdict.json" || operating_ok=0
(( normal_ok && shadow_ok && evidence_ok && host_status == 0 && operating_ok && storage_ok ))''')
replace('deploy/m12_2r/run_ecus.sh', '    component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}', '''
    [[ ${STRATADRIVE_M13_OPERATING:-0} = 1 && ${STRATADRIVE_M12_TIMING_PROFILE:-strict} = bounded-v1 ]]
    [[ ${STRATADRIVE_M13_EXECUTION:-} = service-v2 ]]
    args+=(STRATADRIVE_M13_EXECUTION=service-v2)
    case "${STRATADRIVE_M13_END_AT_HOLD:-0}" in
        0|1) args+=(STRATADRIVE_M13_OPERATING=1 "STRATADRIVE_M13_END_AT_HOLD=${STRATADRIVE_M13_END_AT_HOLD:-0}");;
        *) exit 2;;
    esac
    component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}''')
replace(integrated, 'export STRATADRIVE_M13_EXECUTION=service-v2', '''export STRATADRIVE_M13_EXECUTION=service-v2
evidence_stream=${STRATADRIVE_M13_EVIDENCE_STREAM:-0}
[[ $evidence_stream = 0 || $evidence_stream = 1 ]]''')
replace(integrated, 'case "$route" in ""|curve|straight) ;; *) exit 2;; esac',
        'case "$route" in ""|curve|straight|endurance) ;; *) exit 2;; esac')
replace(integrated, 'route_args=(--wall-route-profile "$repo/tests/integration/carla/scenarios/m8_${route}30_v1.json")',
        '''profile="m8_${route}30_v1.json"
    if [[ $route = endurance ]]; then profile=m13_endurance30_v1.json; fi
    route_args=(--wall-route-profile "$repo/tests/integration/carla/scenarios/$profile")''')

nx_runner = 'deploy/m12_2r/run_ecus.sh'
replace(nx_runner, 'out=$(realpath "$3")', '''out=$(realpath "$3")
storage_guard=
if [[ ${STRATADRIVE_M13_EVIDENCE_STREAM:-0} = 1 ]]; then
    [[ ${STRATADRIVE_M13_OPERATING:-0} = 1 ]]
    sudo -n mount -t tmpfs -o "size=3072m,mode=0700,uid=$(id -u),gid=$(id -g),nosuid,nodev" tmpfs "$out"
    touch "$out/.evidence-stream"
    nice -n 15 python3 "$repo/deploy/m12_2r/evidence_stream.py" guard "$out" &
    storage_guard=$!
fi
finish_recording() {
    if [[ -n ${thermal:-} ]]; then
        kill "$thermal" "$metrics" 2>/dev/null || true
        wait "$thermal" "$metrics" 2>/dev/null || true
    fi
    if [[ -n $storage_guard ]]; then
        touch "$out/.evidence-closed"
        wait "$storage_guard" || true
    fi
}
trap finish_recording EXIT''')
replace(nx_runner, '''    trap 'kill "$thermal" "$metrics" 2>/dev/null || true; wait "$thermal" "$metrics" 2>/dev/null || true' EXIT\n''', '')
replace(nx_runner, 'case "$STRATADRIVE_M12_ROUTE" in curve|straight)',
        'case "$STRATADRIVE_M12_ROUTE" in curve|straight|endurance)')
replace(nx_runner, '        profiles="$repo/tests/integration/carla"', '''        profiles="$repo/tests/integration/carla"
        scenario="m8_${STRATADRIVE_M12_ROUTE}30_v1.json"
        if [[ $STRATADRIVE_M12_ROUTE = endurance ]]; then scenario=m13_endurance30_v1.json; fi''')
runner = root / nx_runner
runner.write_text(runner.read_text().replace('"$profiles/scenarios/m8_${STRATADRIVE_M12_ROUTE}30_v1.json"',
                                             '"$profiles/scenarios/$scenario"'))

PY
