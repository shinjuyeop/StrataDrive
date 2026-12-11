#!/usr/bin/env bash
# Own the bounded evidence volume until the Host has verified its archive.
set -euo pipefail
if [[ ${1:-} = telemetry ]]; then
    run=$2
    [[ $run =~ ^[0-9a-f]{32}$ ]]
    out="results/$run"
    tail -n +1 -F "$out/telemetry.jsonl" &
    telemetry=$!
    stop_telemetry() {
        kill "$telemetry" 2>/dev/null || true
        wait "$telemetry" 2>/dev/null || true
    }
    trap stop_telemetry EXIT
    trap 'exit 143' TERM HUP INT
    while [[ ! -f $out/.evidence-closed ]]; do
        kill -0 "$telemetry" || exit 1
        sleep .2
    done
    exit 0
fi
run=$1
shift
[[ $run =~ ^[0-9a-f]{32}$ ]]
out="results/$run"
mkdir -- "$out"
sudo -n mount -t tmpfs -o "size=3072m,mode=0700,uid=$(id -u),gid=$(id -g),nosuid,nodev" tmpfs "$out"
touch "$out/.evidence-functional" "$out/.evidence-stream"
python3 src/deploy/m12_2r/evidence_stream.py guard "$out" &
guard=$!
close_volume() {
    local status=$?
    touch "$out/.evidence-closed"
    wait "$guard" || status=1
    exit "$status"
}
trap close_volume EXIT
trap 'exit 143' TERM HUP INT
export STRATADRIVE_M12_HOST_EVIDENCE=1 STRATADRIVE_CARLA_STREAM=1
"$@"
