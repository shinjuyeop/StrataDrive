"""Join a rejected Outputs to the Central slot and verify the held-wheel expiry ceiling."""

import argparse
import json
from pathlib import Path

from audit_integrated import proof_bytes, records
from clock_profile import Profile
from command_supply import receipts
from controller_releases import issued, rows
from timing_contract import MS, packet_limits


def single(matches, description):
    items = list(matches)
    if len(items) != 1:
        raise ValueError(f"expected one {description}, found {len(items)}")
    return items[0]


def audit(run, slots, supply, sequence):
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    interval = int(binding["model_step_ns"]) + int(binding["wall_preview_reserve_ns"])
    if interval != 12 * MS:
        raise ValueError("unexpected physical interval and reserve")
    clock = Profile(run)
    focus = [row for row in supply["first_protected_frame_checks"] if row["sequence"] == sequence]
    if not focus or not any(row["reason"] for row in focus):
        raise ValueError("candidate was not rejected on the first protected frame")
    victim = single(set(row["frame"] for row in focus), "protected frame")
    due_host = supply["first_trip"]["due_ns"]
    candidates = {}
    for owner, path in (("nx", "nx/carla-wire.bin"), ("host", "trial/native-wire.bin")):
        candidates[owner] = single(
            ((ts, data) for key, ts, data in records(run / path, binding) if key == (4, sequence)), owner)
    tx, nx_bytes = candidates["nx"]
    rx, host_bytes = candidates["host"]
    if nx_bytes != host_bytes or any((row["sent_nx_ns"], row["received_host_ns"]) != (tx, rx) for row in focus):
        raise ValueError("candidate wire identity differs from the gate evidence")
    observed, flags, packets, _ = proof_bytes(nx_bytes)
    commands, limits, _, _ = packet_limits(tuple(packets))
    actual_expiry = min(limits.values())
    if not flags[1] or any(row["expiry_nx_ns"] != actual_expiry or row["observed_nx_ns"] != observed for row in focus):
        raise ValueError("candidate authority differs from the gate evidence")
    batch = single({cmd["command_nx"] for cmd in commands}, "Central allocation")
    root = single({cmd["root_nx"] for cmd in commands}, "Controller root")
    with slots.open() as src:
        slot = single((r for r in map(json.loads, src) if r["batch_ns"] == batch), "recorded slot")
    waiting = next((r for r in slot["readiness"] if r["reason"] == 5), None)
    if waiting is None or waiting["wheel"] is None:
        raise ValueError("selected slot has no held-wheel wait")
    ready = slot["readiness"][-1]
    fresh = ready["wheel"]
    accepted = ready["central_actual_rx_ns"]
    if (root != slot["root_ns"] or ready["reason"] != 0
            or not waiting["at_nx_ns"] < fresh["nx_wire_ns"] <= fresh["drive_release_ns"] <= accepted
            <= ready["at_nx_ns"] <= batch <= tx):
        raise ValueError("wheel and allocation order")

    if not clock.dynamic:
        raise ValueError("allocation comparison requires the bounded Host/NX clock")
    due_bounds = clock.bounds(due_host + interval, clock.count(due_host))
    # Give the held wheel every benefit: assume zero dispatch time, immediate
    # visibility at the first legal physical release and no other expiry cap.
    # A negative upper margin under these assumptions rules out this bridge.
    held_ceiling = waiting["wheel_source_ns"] + 30 * MS + 1
    held_margin = [held_ceiling - 1 - at for at in reversed(due_bounds)]
    fresh_frame = fresh["frame"]
    captured = {}
    next_receipt = None
    for receipt in receipts(run, binding):
        frame = int(receipt["frame"])
        if fresh_frame - 2 <= frame <= fresh_frame:
            phases = ("wall_release_ns", "wall_applied_ns", "wall_postphysics_ns",
                      "physics_acquisition_begin_ns", "physics_acquisition_end_ns")
            captured[frame] = {phase: int(receipt[phase]) for phase in phases}
        if frame == fresh_frame + 1:
            next_receipt = receipt
        if frame >= max(fresh_frame + 1, victim):
            break
    physical = captured[fresh_frame]
    if (physical["physics_acquisition_begin_ns"] != fresh["host_ns"] or next_receipt is None
            or int(next_receipt["previous_published_frame"]) != fresh_frame):
        raise ValueError("allocation wheel does not match the retained physical receipt")
    published = int(next_receipt["previous_receipt_published_ns"])
    host_times = single(
        (r for r in rows(run / "trial/native-receipt-timing.csv") if int(r["frame"]) == fresh_frame), "Host EV settlement")
    host_times = {k: int(v) for k, v in host_times.items()}
    if not (physical["physics_acquisition_end_ns"] <= published <= host_times["read_ns"]
            <= host_times["settle_begin_ns"] <= host_times["settle_end_ns"]):
        raise ValueError("publication and settlement order")
    events = list(rows(run / "nx/central-1.events.csv"))
    controller = [
        r for r in events
        if r["event"] in ("carla-controller-input-wait", "carla-controller-held")
        and int(r["value"]) == waiting["next_controller_release_ns"]
    ]
    fresh_used = None
    parents, _ = issued(run)
    for accepted_root, (source, expiry) in parents.items():
        if source != fresh["nx_source_ns"]:
            continue
        accepted_row = single((row for row in events if row["event"] == "carla-speed-request"
                               and (int(row["value"]), int(row["deadline"])) == (source, expiry)), "Controller acceptance")
        pose_row = single((row for row in events if row["event"] == "carla-route-source"
                           and (int(row["value"]), int(row["deadline"])) == (fresh_frame, source)), "same-frame pose")
        if not accepted_root <= int(pose_row["ns"]) <= int(accepted_row["ns"]):
            raise ValueError("same-frame pose and Controller acceptance order")
        fresh_used = dict(root_ns=accepted_root, accepted_ns=int(accepted_row["ns"]), pose_observed_ns=int(pose_row["ns"]))
    return dict(run=run.name, sequence=sequence, protected_frame=victim, checks=focus, slot=slot,
                controller_at_allocation=dict(waits=controller, wheel_source_vs_release_ns=(
                    fresh["nx_source_ns"] - waiting["next_controller_release_ns"]),
                    wheel_central_rx_vs_release_ns=accepted - waiting["next_controller_release_ns"],
                    later_controller_with_fresh_pair=fresh_used),
                chain_ns=dict(slot_to_grant_issued=slot["grant_issued_ns"] - slot["due_ns"],
                              grant_issued_to_confirmed=waiting["at_nx_ns"] - slot["grant_issued_ns"],
                              confirmed_to_wheel_source=fresh["nx_source_ns"] - waiting["at_nx_ns"],
                              wheel_source_to_nx_wire=fresh["nx_wire_ns"] - fresh["nx_source_ns"],
                              nx_wire_to_drive=fresh["drive_release_ns"] - fresh["nx_wire_ns"],
                              drive_to_central=accepted - fresh["drive_release_ns"],
                              central_rx_to_batch=batch - accepted, batch_to_nx_outputs=tx - batch,
                              acquisition_end_to_receipt=published - physical["physics_acquisition_end_ns"],
                              receipt_to_host_read=host_times["read_ns"] - published,
                              host_read_to_settled=host_times["settle_end_ns"] - host_times["read_ns"]),
                physical_frames_host_ns=captured, held_wheel_exclusive_expiry_ceiling_ns=held_ceiling,
                earliest_physical_end_with_reserve_nx_bounds_ns=due_bounds,
                held_wheel_margin_at_due_bounds_ns=held_margin,
                allocation_grant_ceiling_over_actual_expiry_ns=slot["grant_expiry_ns"] - actual_expiry,
                outputs_grant_expiry_nx_ns=limits["grant"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("slots", type=Path, help="slot JSONL from allocation_phase.py")
    parser.add_argument("supply", type=Path, help="report from command_supply.py")
    parser.add_argument("sequence", type=int)
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.slots, json.loads(args.supply.read_text()), args.sequence), indent=2))
