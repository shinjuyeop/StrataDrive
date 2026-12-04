#!/usr/bin/env bash
# Sample NX system resources while the requested verification command runs.
set -euo pipefail
if (( $# < 2 )); then
    echo "Usage: $0 NEW_LOG_PREFIX COMMAND [ARGS...]" >&2
    exit 2
fi
prefix=$1
shift
set -o noclobber
{
    date -Is
    nvpmodel -q
    free -m
    df -h .
} >"${prefix}.before"
tegrastats --interval 250 >"${prefix}.tegrastats" &
monitor=$!
trap 'kill "$monitor" 2>/dev/null || true; wait "$monitor" 2>/dev/null || true' EXIT
status=0
(time "$@") >"${prefix}.run" 2>&1 || status=$?
{
    date -Is
    nvpmodel -q
    free -m
    for device in /sys/class/thermal/cooling_device*; do
        if [[ -r "$device/type" && -r "$device/cur_state" ]]; then
            printf '%s %s\n' "$(cat "$device/type")" "$(cat "$device/cur_state")"
        fi
    done
} >"${prefix}.after"
exit "$status"
