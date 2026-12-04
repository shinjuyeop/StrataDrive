#!/usr/bin/env bash
# Run from the repository root using an existing strict SSH alias.
set -euo pipefail
if (( $# != 8 )); then
    echo "Usage: $0 SSH_ALIAS NX_ROOT HOST_CODEC ARCHIVE NEW_OUTPUT COUNT VISION_PORT CLOCK_PORT" >&2
    exit 2
fi
host=$1 root=$2 codec=$3 archive=$4 output=$5 count=$6 vision=$7 clock=$8
[[ $host =~ ^[a-zA-Z0-9_.-]+$ && $host != -* && $root =~ ^stratadrive/[a-zA-Z0-9_.-]+$ ]]
[[ $count =~ ^[0-9]+$ && $vision =~ ^[0-9]+$ && $clock =~ ^[0-9]+$ && $vision != "$clock" ]]
mkdir -- "$output"
run=$(python3 -c 'from secrets import token_hex; print(token_hex(16))')
ssh_options=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=5 -o ControlMaster=no)
pids=()
cleanup() {
    for pid in "${pids[@]}"; do
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    done
}
trap cleanup EXIT
for lane in vision clock; do
    if [[ $lane = vision ]]; then port=$vision; n=$count; else port=$clock; n=24; fi
    ssh "${ssh_options[@]}" -L "127.0.0.1:$port:127.0.0.1:$port" "$host"         "cd $root && timeout 5m env PYTHONPATH=src:src/deploy ../m12-1b-4d534763/deps/perception/bin/python src/deploy/m12_2/endpoint.py $lane $run $port $n results/$run-$lane.jsonl --model ../m12-1-c4ec3874/reference/perception/models/dfine-960.onnx --manifest ../m12-1-c4ec3874/reference/perception/models.json --resize ../m12-1b-4d534763/deps/cuda_resize.so --codec ../m12-1b-4d534763/deps/m12_zstd.so"         >"$output/$lane.log" 2>&1 &
    pids+=("$!")
done
for lane in vision clock; do
    for _ in {1..60}; do
        if grep -q '^ready$' "$output/$lane.log"; then break; fi
        sleep .2
    done
    grep -q '^ready$' "$output/$lane.log"
done
PYTHONPATH="$PWD:$PWD/deploy" python3 deploy/m12_2/replay.py "$run" "$vision" "$clock" "$codec" "$archive" "$output/result.json" --count "$count"
for pid in "${pids[@]}"; do wait "$pid"; done
pids=()
