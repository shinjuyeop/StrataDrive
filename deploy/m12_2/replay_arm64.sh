#!/usr/bin/env bash
# Same-architecture comparison for the exact M11 numerical replay auditor.
set -euo pipefail
if (( $# != 2 )); then
    echo "Usage: $0 NATIVE_ROUTE SPEED_CAP (stdin: frozen replay lines)" >&2
    exit 2
fi
: "${M12_AUDIT_HOST:?}" "${M12_AUDIT_ROOT:?}"
[[ $M12_AUDIT_HOST =~ ^[a-zA-Z0-9_.-]+$ && $M12_AUDIT_HOST != -* ]]
[[ $M12_AUDIT_ROOT =~ ^stratadrive/[a-zA-Z0-9_.-]+$ && $2 =~ ^[0-9]+(\.[0-9]+)?$ ]]
route=$(realpath "$1")
hash=$(sha256sum -- "$route" | cut -d' ' -f1)
options=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5)
remote=$(ssh -n "${options[@]}" "$M12_AUDIT_HOST" "mktemp $M12_AUDIT_ROOT/results/.m12-replay.XXXXXXXX")
[[ $remote = "$M12_AUDIT_ROOT/results/.m12-replay."* && ${remote##*.} =~ ^[a-zA-Z0-9]{8}$ ]]
trap 'ssh -n "${options[@]}" "$M12_AUDIT_HOST" "rm -f -- $remote"' EXIT
scp -q "${options[@]}" -- "$route" "$M12_AUDIT_HOST:$remote"
ssh "${options[@]}" "$M12_AUDIT_HOST" "[ \$(sha256sum $remote | cut -d' ' -f1) = $hash ] && $M12_AUDIT_ROOT/build/native/tests/integration/carla/m7_1f/m11_classical_replay $remote $2"
