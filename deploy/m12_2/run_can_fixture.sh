#!/usr/bin/env bash
# Dedicated simulated interfaces for a finite CARLA run. Own only created links.
set -euo pipefail
front=$1 rear=$2
shift 2
[[ $front =~ ^sd[0-9a-f]{8}f$ && $rear = "${front%f}r" ]]
created=()
cleanup() {
    for link in "${created[@]}"; do sudo -n ip link delete "$link" || true; done
}
trap cleanup EXIT
trap 'exit 143' TERM HUP INT
for link in "$front" "$rear"; do
    sudo -n ip link add "$link" type vcan
    created+=("$link")
    sudo -n ip link set "$link" mtu 72 up
done
export STRATADRIVE_M12_FRONT_CAN="$front" STRATADRIVE_M12_REAR_CAN="$rear"
"$@"
