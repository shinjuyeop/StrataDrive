#!/usr/bin/env bash
# CARLA functional fixture. Separate SSH connections carry control, vision,
# typed actuator/electrical Plant traffic and observational telemetry.
set -euo pipefail
if (( $# != 6 )); then
    echo "Usage: $0 SSH_ALIAS NX_ROOT NEW_OUTPUT CASE SEED PORT_BASE" >&2
    exit 2
fi
host=$1 nx=$2 output=$3 case_name=$4 seed=$5 base_port=$6
[[ $host =~ ^[a-zA-Z0-9_.-]+$ && $host != -* && $nx =~ ^stratadrive/[a-zA-Z0-9_.-]+$ ]]
[[ $seed = 11 || $seed = 29 ]]
[[ $base_port =~ ^[1-9][0-9]{3,4}$ && $base_port -le 65522 ]]
route=straight
classical_profile=profiles/m11-classical-v1.json
m14=0
route_profile=tests/integration/carla/scenarios/m8_curve30_v1.json
endurance=0
nx_timeout=32m telemetry_timeout=31m
case "$case_name" in
    flat-60)
        ticks=8000
        route_profile=tests/integration/carla/scenarios/m14_flat60_v1.json
        classical_profile=profiles/m14-flat60-v1.json
        m14=$case_name
        ;;
    s01-20)
        ticks=4500
        route_profile=tests/integration/carla/scenarios/m8_straight30_v1.json
        classical_profile=profiles/m14-straight20-v1.json
        m14=$case_name
        ;;
    s01-40)
        ticks=8000
        route_profile=tests/integration/carla/scenarios/m14_straight40_v1.json
        classical_profile=profiles/m14-straight40-v1.json
        m14=$case_name
        ;;
    f01) ticks=1300 ;;
    f02) ticks=1300; route=curve ;;
    f03-car|f03-pedestrian) ticks=2000 ;;
    f04) ticks=2300 ;;
    f04-30) ticks=3000 ;;
    endurance-1|endurance-5|endurance-15|endurance-30)
        minutes=${case_name#endurance-}
        ticks=$((minutes*6000))
        route=curve
        route_profile=tests/integration/carla/scenarios/m13_endurance30_v1.json
        endurance=1
        nx_timeout=${minutes}h telemetry_timeout=${minutes}h
        ;;
    *) exit 2 ;;
esac
planner=${STRATADRIVE_M12_PLANNER:-learned}
nx_learned_manifest=${STRATADRIVE_M13_NX_LEARNED_MANIFEST:-../m12-1-c4ec3874/reference/planner/native.manifest}
if [[ -n ${STRATADRIVE_M13_NX_LEARNED_MANIFEST:-} ]]; then
    [[ $planner = learned && -z ${STRATADRIVE_M12_ARCHIVE:-} &&
       $nx_learned_manifest =~ ^models/[a-zA-Z0-9][a-zA-Z0-9_.-]*/native\.manifest$ ]]
fi
case "$planner" in
    classical)
        [[ ${M12_LEARNED_FAULT:-none} = none && -z ${STRATADRIVE_M12_ARCHIVE:-} ]]
        planner_args=()
        ;;
    learned)
        planner_args=()
        if [[ -z ${STRATADRIVE_M12_ARCHIVE:-} ]]; then
            planner_args=(--learned-control "${HOST_LEARNED_MANIFEST:?}" --learned-fault "${M12_LEARNED_FAULT:-none}")
        fi
        ;;
    *) exit 2 ;;
esac
gnss_hz=${STRATADRIVE_M12_FUNCTIONAL_GNSS_HZ:-10}
[[ $gnss_hz = 10 || $gnss_hz = 20 ]]
plant_pty=${STRATADRIVE_M14_PLANT_PTY:-0}
[[ $plant_pty = 0 || ( $plant_pty = 1 && $m14 != 0 ) ]] || exit 2
if [[ $m14 != 0 ]]; then
    [[ $planner = classical && $gnss_hz = 20 && ${STRATADRIVE_M12_ACTIVE_CAMERA:-0} = 0 &&
       ${STRATADRIVE_M12_ASYNC_CAMERA:-0} = 0 && ${STRATADRIVE_M12_STREAM_PLANT:-0} = 1 ]]
fi
[[ $gnss_hz = 10 || -z ${STRATADRIVE_M12_ARCHIVE:-} ]]
cruise=${STRATADRIVE_M13_CRUISE_REFERENCE:-0}
[[ $cruise = 0 || ( $cruise = 1 && $endurance = 1 && -z ${STRATADRIVE_M12_ARCHIVE:-} ) ]]
[[ $case_name != endurance-1 || $cruise = 1 ]]
: "${CARLA_ENGINE:?}" "${CARLA_SOURCE:?}" "${CARLA_PY:?}" "${CARLA_FIXTURE:?}" "${DFINE_REFERENCE:?}" "${HOST_BUILD:?}" "${HOST_CODEC:?}"
control=$((base_port+10)) vision=$((base_port+11)) plant=$((base_port+12))
mkdir -- "$output"
output=$(realpath -- "$output")
repo=$(pwd)
run=$(python3 -c 'from secrets import token_hex; print(token_hex(16))')
ssh_options=(-n -o BatchMode=yes -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=5 -o ControlMaster=no)
if [[ -n ${STRATADRIVE_M13_NX_LEARNED_MANIFEST:-} ]]; then
    host_manifest=$(sha256sum "${HOST_LEARNED_MANIFEST:?}" | cut -d' ' -f1)
    nx_manifest=$(ssh "${ssh_options[@]}" "$host" "cd $nx && sha256sum $nx_learned_manifest" | cut -d' ' -f1)
    if [[ $host_manifest != "$nx_manifest" ]]; then
        echo 'Host and NX Learned manifests differ' >&2
        exit 2
    fi
    printf '%s\n' "$host_manifest" > "$output/learned-manifest.sha256"
fi
ctl_host="$HOST_BUILD/tests/integration/carla/m7_1g/m7_wheel_shadow"
plant_host="$HOST_BUILD/tests/integration/carla/m7_1h/m12_plant_owner"
binary=$(ssh "${ssh_options[@]}" "$host" "cd $nx && mkdir -p -- results && sha256sum build/native/tests/integration/carla/m7_1g/m7_wheel_shadow" | cut -d' ' -f1)
digest=b865ac0f2597afd6fcb9e887ed7738e98e7690ecb4d5cebf42724a3e6b384884
[[ $(sha256sum "$DFINE_REFERENCE/models/dfine-960.onnx" | cut -d' ' -f1) = "$digest" ]]
umask 077
export PYTHONPATH="$repo:$repo/deploy:$repo/deploy/m12_2${PYTHONPATH:+:$PYTHONPATH}"
export STRATADRIVE_M12_BRIDGE="$output/bridge.json"
python3 - "$STRATADRIVE_M12_BRIDGE" "$run" "$control" "$vision" "$HOST_CODEC" "$repo/deploy/m12_2/proxy.py" "$binary" "$digest" "$case_name" "$planner" "$ticks" "$gnss_hz" "$cruise" <<'PY'
import json,sys
from pathlib import Path
out, run, control, vision, codec, proxy, binary, model, case, planner, ticks, gnss_hz, cruise = sys.argv[1:]
Path(out).write_text(json.dumps(dict(run=run,control_port=int(control),vision_port=int(vision),
    codec=str(Path(codec).resolve()),proxy=proxy,target_binary_sha256=binary,model_sha256=model,
    case=case,planner=planner,expected_physical_intervals=int(ticks),gnss_hz=int(gnss_hz),
    cruise_reference=cruise=="1"))+"\n")
PY
pids=()
collector=
cleanup() {
    if [[ -n $collector ]]; then
        kill "$collector" 2>/dev/null || true
        wait "$collector" 2>/dev/null || true
    fi
    for pid in "${pids[@]}"; do
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    done
    if [[ -n ${ledger:-} && -L ${STRATADRIVE_M12_LATCH_DIR:-} ]] &&
        rmdir -- "$ledger" 2>/dev/null; then
        unlink -- "$STRATADRIVE_M12_LATCH_DIR"
    fi
}
trap cleanup EXIT
profile=${STRATADRIVE_M12_TRACE_PLANT:-0}
shadow=${STRATADRIVE_M12_ASYNC_CAMERA:-0}
merge=${STRATADRIVE_M12_MERGE_BEGIN:-0}
stream=${STRATADRIVE_M12_STREAM_PLANT:-0}
[[ $stream = 0 || $stream = 1 ]]
live_can=${STRATADRIVE_M12_LIVE_CAN:-0}
[[ $live_can = 0 || $live_can = 1 ]]
live_someip=${STRATADRIVE_M12_LIVE_SOMEIP:-0}
[[ $live_someip = 0 || $live_someip = 1 ]]
if [[ $live_someip = 1 ]]; then [[ $live_can = 1 && $stream = 1 ]]; fi
host_evidence=${STRATADRIVE_M12_HOST_EVIDENCE:-0}
[[ $host_evidence = 0 || $host_evidence = 1 ]]
evidence_wrapper=
if [[ $host_evidence = 1 ]]; then
    [[ -z ${STRATADRIVE_M12_ARCHIVE:-} && $stream = 1 ]]
    evidence_wrapper="bash src/deploy/m12_2/functional_nx.sh $run"
fi
remote_can=""
if [[ $live_can = 1 ]]; then
    remote_can="bash src/deploy/m12_2/run_can_fixture.sh sd${run:0:8}f sd${run:0:8}r"
fi
if [[ $endurance = 1 ]]; then
    [[ $host_evidence = 1 && ( $planner = learned || $cruise = 1 ) && $shadow = 0 && $live_someip = 1 &&
       ${STRATADRIVE_M12_ACTIVE_CAMERA:-0} = 0 && ${M12_LEARNED_FAULT:-none} = none &&
       ${STRATADRIVE_M12_CUT_AFTER:-0} = 0 && ${STRATADRIVE_M12_DROP_CAMERA_FROM:-0} = 0 ]]
    # Budget for the original uncropped RGB+Depth pairs, solver and EV logs.
    python3 - "$output" "$minutes" <<'FREE'
from shutil import disk_usage
import sys

required_gib = int(sys.argv[2]) * 22
if disk_usage(sys.argv[1]).free < required_gib * (1 << 30):
    raise SystemExit(f"endurance test requires {required_gib} GiB of free Host evidence storage")
FREE
fi
export STRATADRIVE_M12_ENDURANCE_TICKS=$((endurance*ticks))
unset STRATADRIVE_M12_STREAM_PLANT
if [[ $stream = 1 ]]; then
    [[ $merge = 0 ]]
    export STRATADRIVE_M12_STREAM_PLANT=1 STRATADRIVE_M12_HOST_RECOVERY=1
fi
[[ $shadow = 0 || $shadow = 1 ]]
active=${STRATADRIVE_M12_ACTIVE_CAMERA:-0}
[[ $active = 0 || $active = 1 ]]
if [[ $active = 1 ]]; then [[ $shadow = 0 && $stream = 1 && -z ${STRATADRIVE_M12_ARCHIVE:-} ]]; fi
[[ $merge = 0 || $merge = 1 ]]
startup=${STRATADRIVE_M12_STARTUP_SECONDS:-600}
[[ $startup = 600 || $startup = 1200 ]]
export STRATADRIVE_M12_STARTUP_SECONDS="$startup"
[[ $profile = 0 || $profile = 1 ]]
if [[ $profile = 1 ]]; then export STRATADRIVE_M12_PLANT_HOST_TRACE="$output/plant-rpc-host.csv"; fi
ledger=
if [[ ${STRATADRIVE_M12_HOST_RECOVERY:-0} = 1 ]]; then
    export STRATADRIVE_M12_LATCH_DIR="$output/ev-ledger"
    export STRATADRIVE_M12_HOST_PLANT_BINARY="$plant_host"
    if [[ -n ${STRATADRIVE_M13_FUNCTIONAL_LEDGER_ROOT:-} ]]; then
        ledger_root=$(realpath -e -- "$STRATADRIVE_M13_FUNCTIONAL_LEDGER_ROOT")
        ledger=$(mktemp -d -- "$ledger_root/functional-ev-$run.XXXXXXXX")
        ln -s -- "$ledger" "$STRATADRIVE_M12_LATCH_DIR"
        stat -c '%d %n' "$ledger" "$output" >"$output/ledger-devices.txt"
    else
        mkdir -- "$STRATADRIVE_M12_LATCH_DIR"
    fi
fi
if [[ ${STRATADRIVE_M12_HOST_PROTECT:-0} = 1 ]]; then
    [[ $stream = 1 && -z ${STRATADRIVE_M12_ARCHIVE:-} && $active = 0 ]]
    export STRATADRIVE_M12_PROTECT_DIR="$output/host-protection"
    mkdir -- "$STRATADRIVE_M12_PROTECT_DIR"
    STRATADRIVE_M12_PROTECT_KEY=$(python3 -c 'from secrets import token_hex; print(token_hex(32))')
    export STRATADRIVE_M12_PROTECT_KEY
fi
python3 deploy/m12_2/plant_host.py "$plant" "$plant_host" >"$output/plant.log" 2>&1 &
pids+=("$!")
plant_forward="127.0.0.1:$plant:127.0.0.1:$plant"
if [[ $plant_pty = 1 ]]; then
    # Use interactive SSH transport for this one connection. Only a bounded
    # sleep owns the PTY. Binary plant data stays on the forwarded TCP channel.
    printf '%s\n' pty >"$output/plant-tunnel.txt"
    ssh "${ssh_options[@]}" -tt -R "$plant_forward" "$host" "exec sleep $nx_timeout" >"$output/plant-ssh.log" 2>&1 &
else
    ssh "${ssh_options[@]}" -N -R "$plant_forward" "$host" >"$output/plant-ssh.log" 2>&1 &
fi
pids+=("$!")
ssh "${ssh_options[@]}" -N -L "127.0.0.1:$vision:127.0.0.1:$vision" "$host" >"$output/vision-ssh.log" 2>&1 &
pids+=("$!")
ssh "${ssh_options[@]}" -L "127.0.0.1:$control:127.0.0.1:$control" "$host"   "cd $nx && export PYTHONPATH=src:src/deploy STRATADRIVE_M14_S01_SIL=$m14 STRATADRIVE_M12_TRACE_PLANT=$profile STRATADRIVE_M12_ASYNC_CAMERA=$shadow STRATADRIVE_M12_ACTIVE_CAMERA=$active STRATADRIVE_M12_MERGE_BEGIN=$merge STRATADRIVE_M12_STREAM_PLANT=$stream STRATADRIVE_M12_LIVE_SOMEIP=$live_someip STRATADRIVE_M12_STARTUP_SECONDS=$startup STRATADRIVE_M12_ENDURANCE_TICKS=$STRATADRIVE_M12_ENDURANCE_TICKS; base=../m12-1-c4ec3874; runtime=../m12-1b-4d534763; $remote_can $evidence_wrapper timeout $nx_timeout bash src/deploy/m12_measure.sh results/$run \$runtime/deps/perception/bin/python src/deploy/m12_2/distributed_endpoint.py $run $control $vision $plant --native build/native/tests/integration/carla/m7_1g/m7_wheel_shadow --warmup-images \$base/inputs/smoke-images --learned $nx_learned_manifest --model \$base/reference/perception/models/dfine-960.onnx --manifest \$base/reference/perception/models.json --resize \$runtime/deps/cuda_resize.so --codec \$runtime/deps/m12_zstd.so --output results/$run"   >"$output/nx.log" 2>&1 &
pids+=("$!")
if [[ $host_evidence = 1 ]]; then
    python3 deploy/m12_2r/evidence_stream.py collect "$output/nx" --report "$output" --peer "$host" \
        --remote-script "$nx/src/deploy/m12_2r/evidence_stream.py" --remote-folder "$nx/results/$run" \
        --functional >"$output/evidence-collect.log" 2>&1 &
    collector=$!
fi
for _ in {1..80}; do
    if ssh "${ssh_options[@]}" "$host" "cd $nx && grep -q '^ready$' results/$run.run" 2>/dev/null; then break; fi
    sleep .25
done
grep -q '^ready$' "$output/plant.log"
ssh "${ssh_options[@]}" "$host" "cd $nx && grep -q '^ready$' results/$run.run"
if [[ -n $collector ]]; then
    for _ in {1..60}; do
        [[ ! -f $output/evidence-stream.ready ]] || break
        kill -0 "$collector" || exit 1
        sleep .1
    done
    [[ -f $output/evidence-stream.ready ]]
fi
telemetry="tail -n +1 -F results/$run/telemetry.jsonl"
if [[ $host_evidence = 1 ]]; then
    telemetry="bash src/deploy/m12_2/functional_nx.sh telemetry $run"
fi
ssh "${ssh_options[@]}" "$host" "cd $nx && timeout $telemetry_timeout $telemetry" \
  >"$output/telemetry.jsonl" 2>"$output/telemetry-ssh.log" &
pids+=("$!")
if [[ ${STRATADRIVE_M12_HOST_PROTECT:-0} = 1 ]]; then
    python3 - "$STRATADRIVE_M12_PROTECT_DIR/fixture-links.json" "${pids[@]:1}" <<'PY'
import json
from pathlib import Path
import sys

path, *pids = sys.argv[1:]
links = {}
for name, pid in zip(("actual", "vision", "control", "telemetry"), pids, strict=True):
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    links[name] = [int(pid), stat[19]]
Path(path).write_text(json.dumps(links))
PY
fi
if [[ -n ${STRATADRIVE_M12_ARCHIVE:-} ]]; then
    replay_args=()
    if [[ ${STRATADRIVE_M12_REPLAY_DIAGNOSTIC:-0} = 1 ]]; then replay_args+=(--diagnose); fi
    PYTHONPATH="$repo/tests/integration/carla:$PYTHONPATH" python3 deploy/m12_2/replay_closed_loop.py \
      "$STRATADRIVE_M12_ARCHIVE" "$output" --intervals "${STRATADRIVE_M12_REPLAY_INTERVALS:-200}" "${replay_args[@]}"
    wait "${pids[0]}"
    # The archive intentionally closes the control lane at a completed barrier.
    if wait "${pids[3]}"; then
        echo "expected the archive's intentional target disconnect" >&2
        exit 1
    fi
    exit 0
fi
carla_status=0
python3 tests/integration/carla/m7_1o_run.py \
    --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" --python "$CARLA_PY" --fixture "$CARLA_FIXTURE" \
    --runtime "$output/runtime" --output "$output/trial" --native-actual "$ctl_host" \
    --startup-seconds "$startup" --vehicle-substeps 320 --solver-work --held-steer-sleep \
    --simulation-continuous --cameras --ticks "$ticks" --route-profile "$route_profile" \
    --localization profiles/m11-localization-v1.json control "$route" "$seed" --localization-gnss-hz "$gnss_hz" \
    --classical "$classical_profile" --metric-camera profiles/m11-metric-world-v1.json "$case_name" \
    "$DFINE_REFERENCE/models/dfine-960.onnx" "$DFINE_REFERENCE/models.json" \
    "${planner_args[@]}" --rpc-port "$base_port" || carla_status=$?
# A probe that fails before admitting any physics may never connect to either
# listener. Close the owned listeners so that diagnostics can be sealed now.
if (( carla_status != 0 && host_evidence == 1 )) && [[ ! -s $output/telemetry.jsonl ]] && \
    ! compgen -G "$output/ev-ledger/intent-*" >/dev/null; then
    ssh "${ssh_options[@]}" "$host" "cd $nx && bash src/deploy/m12_2/functional_nx.sh abort $run" || true
    kill "${pids[0]}" 2>/dev/null || true
fi
# CARLA's only writer has completed cleanup. Verify the plant and target owners.
plant_status=0
wait "${pids[0]}" || plant_status=$?
nx_status=0
wait "${pids[3]}" || nx_status=$?
archive_status=0
archive_results() {
    local remote="$host:$nx/results/$run"
    local -a rsync_options=(-e 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes'
                            --exclude-from="$output/evidence-excludes.txt" --exclude='/.evidence-*')
    local -a board_logs=("$remote.before" "$remote.after" "$remote.run" "$remote.tegrastats")
    local -a board_options=(-e 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes')
    if (( nx_status != 0 )); then board_options+=(--ignore-missing-args); fi
    [[ -s $output/evidence-storage.json ]] || return 1
    rsync -a "${rsync_options[@]}" -- "$remote/" "$output/nx/" || return
    rsync -rcn "${rsync_options[@]}" --out-format='%i %n' -- "$remote/" "$output/nx/" \
        >"$output/evidence-metadata-differences.txt" || return
    [[ ! -s $output/evidence-metadata-differences.txt ]] || return 1
    rsync -a "${board_options[@]}" -- "${board_logs[@]}" "$output/nx/" || return
    rsync -rcn --out-format='%i %n' "${board_options[@]}" \
        -- "${board_logs[@]}" "$output/nx/" >"$output/evidence-board-differences.txt" || return
    [[ ! -s $output/evidence-board-differences.txt ]] || return 1
    sync -f "$output/nx" || return
    ssh "${ssh_options[@]}" "$host" "cd $nx && sudo -n umount results/$run && rmdir results/$run && rm -f -- results/$run.before results/$run.after results/$run.run results/$run.tegrastats"
}
if [[ -n $collector ]]; then
    wait "$collector" || archive_status=$?
    collector=
    # The live observer holds the tmpfs open until the producer writes its seal.
    if (( archive_status == 0 )); then
        wait "${pids[4]}" || archive_status=$?
    else
        kill "${pids[4]}" 2>/dev/null || true
    fi
    if (( archive_status == 0 )); then
        archive_results || archive_status=$?
    fi
    if (( archive_status == 0 )) && [[ -f $output/nx/telemetry.jsonl ]]; then
        # The live observer can race reclamation of acknowledged tmpfs blocks.
        # Keep its output and publish the verified original at the regular path.
        mv -- "$output/telemetry.jsonl" "$output/telemetry-live.jsonl"
        ln -s -- nx/telemetry.jsonl "$output/telemetry.jsonl"
    fi
fi
archive_ledger() {
    # Publish the fast ledger only after its producer and terminal recovery
    # have stopped. Keep the working copy whenever archive verification fails.
    local ledger_archive="$output/ev-ledger.archive"
    mkdir -- "$ledger_archive" || return
    rsync -a -- "$ledger/" "$ledger_archive/" || return
    rsync -rcn --out-format='%i %n' -- "$ledger/" "$ledger_archive/" \
        >"$output/ledger-archive-differences.txt" || return
    [[ ! -s $output/ledger-archive-differences.txt ]] || return
    sync -f "$ledger_archive" || return
    unlink -- "$STRATADRIVE_M12_LATCH_DIR" || return
    if ! mv -T -- "$ledger_archive" "$STRATADRIVE_M12_LATCH_DIR"; then
        ln -s -- "$ledger" "$STRATADRIVE_M12_LATCH_DIR"
        return 1
    fi
    sync -f "$output" || return
    find "$ledger" -maxdepth 1 -type f -delete || return
    rmdir -- "$ledger"
}
host_ledger_status=0
if [[ -n $ledger ]]; then
    archive_ledger || host_ledger_status=$?
    printf '%s\n' "$host_ledger_status" >"$output/ledger-archive.exit"
fi
printf '{"carla":%d,"host_plant":%d,"nx":%d,"evidence":%d}\n' \
    "$carla_status" "$plant_status" "$nx_status" "$archive_status" >"$output/exits.json"
if [[ ${STRATADRIVE_M12_HOST_PROTECT:-0} = 1 && ${STRATADRIVE_M12_CUT_AFTER:-0} != 0 ]] && \
    python3 -c 'import json,sys; sys.exit(json.load(open(sys.argv[1]))["status"] != "PASS_HOST_LOCAL_PROTECTION")' "$output/trial/result.json"; then
    nx_status=0
fi
(( carla_status == 0 && plant_status == 0 && nx_status == 0 && archive_status == 0 && host_ledger_status == 0 ))
