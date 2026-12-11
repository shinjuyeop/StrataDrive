#!/usr/bin/env bash
# Own the bounded evidence volume until the Host has verified its archive.
set -euo pipefail
if [[ ${1:-} = abort ]]; then
    run=$2
    [[ $run =~ ^[0-9a-f]{32}$ ]]
    # Match the original process even if its numeric PID has been reused.
    python3 - "results/$run/.evidence-owner" <<'PY'
import os
from pathlib import Path
import signal
import sys

try:
    pid, started = Path(sys.argv[1]).read_text().split()
    with os.fdopen(os.pidfd_open(int(pid)), 'rb') as owner:
        stat = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        if stat[19] == started:
            signal.pidfd_send_signal(owner.fileno(), signal.SIGTERM)
except (FileNotFoundError, ProcessLookupError):
    pass
PY
    exit 0
fi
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
owner=
close_volume() {
    local status=$?
    touch "$out/.evidence-closed"
    wait "$guard" || status=1
    exit "$status"
}
terminate_owner() {
    if [[ -n $owner ]]; then
        kill "$owner" 2>/dev/null || true
        wait "$owner" 2>/dev/null || true
    fi
    exit 143
}
trap close_volume EXIT
trap terminate_owner TERM HUP INT
export STRATADRIVE_M12_HOST_EVIDENCE=1 STRATADRIVE_CARLA_STREAM=1
"$@" </dev/null &
owner=$!
python3 - "$owner" "$out/.evidence-owner" <<'PY'
from pathlib import Path
import sys

pid, marker = sys.argv[1:]
try:
    stat = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    Path(marker).write_text(f'{pid} {stat[19]}\n')
except FileNotFoundError:
    pass
PY
wait "$owner"
