"""Join the first physical rejection to UE render work and original NX allocation waits."""
import argparse
import json
from pathlib import Path

from audit_host_supply import calls_within, read_engine_calls
from audit_integrated import proof_bytes, records
from clock_profile import Profile
from command_supply import receipts
from controller_releases import rows
from timing_contract import MS, packet_limits


def allocation_history(run, after, through):
    transport = rows(run / "nx/central-1.transport.csv")
    for entry in transport:
        at = int(entry["ns"])
        if not after <= at <= through or entry["event"] != "allocation-readiness":
            continue
        wheel = next(transport, None)
        if not wheel or any(wheel[k] != entry[k] for k in ("ns", "peer", "decision")) or wheel["event"] != "allocation-wheel":
            raise ValueError("allocation readiness has no matching wheel trace")
        grant_end = int(entry["inner_deadline"])
        wheel_source = int(wheel["original_source"])
        root_end = int(wheel["payload_source"])
        held_end = int(entry["deadline"])
        slot = int(entry["sent"])
        upper = min(wheel_source + 50 * MS + 1, root_end, grant_end)
        reason = int(entry["decision"])
        yield dict(at_nx_ns=at, reason=reason, grant_sequence=int(entry["peer"]),
                   wheel_source_nx_ns=wheel_source, held_expiry_nx_ns=held_end,
                   wheel_grant_root_upper_ms=(upper - at) / MS,
                   held_upper_ms=(held_end - at) / MS,
                   covers_held_wheel_dispatch=reason == 5 and 0 < wheel_source <= at
                   and slot <= at and upper > max(held_end, slot + 18 * MS, at + 14 * MS))


def power_inputs(run, grant_source, proof_source):
    central = next((row for row in rows(run / "nx/central-1.transport.csv")
                    if row["event"] == "permission-limit" and int(row["payload_source"]) == grant_source), None)
    if central is None:
        return None
    samples = {}
    for leaf in ("bms", "power", "drive"):
        samples[leaf] = [
            dict(release_from_proof_ms=(int(row["release_ns"]) - proof_source) / MS,
                 dependency_from_proof_ms=(int(row["dependency"]) - proof_source) / MS)
            for row in rows(run / f"nx/rear-1-{leaf}.carla-input.csv")
            if abs(int(row["release_ns"]) - proof_source) <= 20 * MS
        ]
    return dict(grant_sequence=int(central["peer"]), grant_source_nx_ns=grant_source,
                limit=int(central["decision"]), original_dependency_nx_ns=int(central["original_source"]),
                original_expiry_nx_ns=int(central["inner_deadline"]), leaf_observations=samples)


def measure(run):
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    clock = Profile(run)
    render = read_engine_calls(run / "runtime/frame-sync.bin")["frame_sync"]
    span = int(binding["model_step_ns"]) + int(binding["wall_preview_reserve_ns"])
    if span != 12 * MS or (run / "hv-profile.txt").read_text().strip() != "m12-wall10-joint50-hv70-v1":
        raise ValueError("expected the isolated 50/70ms profile with a 12ms span")
    previous = None
    rejected = None
    for receipt in receipts(run, binding):
        state = receipt["original_actual"]["admitted_actual"]
        if previous and state["protection"]:
            rejected = next((check for check in receipt["normal_gate_checks"] if check["reason"]), None)
            break
        if state["normal"]:
            previous = receipt
    if rejected is None:
        return None
    prior = previous["original_actual"]["native"]
    prior_packets = (*prior["actual"], *prior["commands"], *prior["release"], *prior["credit"], prior["permission"])
    _, prior_limits, _, _ = packet_limits(prior_packets)
    if min(prior_limits.values()) != int(previous["original_nx_expiry"]):
        raise ValueError("expiry differs from UE receipt; run inside a matching prepare_joint_timing.sh profile")

    start = int(previous["wall_stage_admission_ns"])
    check_at = int(rejected["first"])
    generation = int(rejected["generation"])
    nx_check = clock.bounds(check_at, generation)[1]
    nx_begin = clock.bounds(start, clock.count(start))[0]
    original = int(rejected["observed"])
    calls = calls_within(render, start, check_at)
    result = dict(frame=int(receipt["frame"]), reason=rejected["reason"], phase=rejected["phase"],
                  previous_stage_host_ns=start, rejection_host_ns=check_at, rejection_nx_upper_ns=nx_check,
                  between_stage_and_check_ms=(check_at - start) / MS,
                  previous_expiry_at_check_ms=(int(previous["original_nx_expiry"]) - nx_check) / MS,
                  frame_sync_ms=sum(call["wall_ns"] for call in calls) / MS,
                  frame_sync_cpu_ms=sum(call["cpu_ns"] for call in calls) / MS,
                  frame_sync_one_frame_lag=bool(calls) and all(call["one_frame_lag"] for call in calls))
    for (kind, seq), received, raw in records(run / "trial/native-wire.bin", binding):
        if kind != 4:
            continue
        stamp, flags, packets, _ = proof_bytes(raw)
        if stamp < original:
            continue
        if stamp > nx_check + 10 * MS:
            break
        if stamp != original and not flags[1]:
            continue
        commands, limits, _, _ = packet_limits(tuple(packets))
        batch = [command["sequence"] for command in commands]
        if stamp == original:
            result.update(rejected_outputs=seq, rejected_command_sequences=batch)
            result["grant_support"] = power_inputs(run, limits["grant_source"] - 50 * MS - 1, original)
            continue
        if "rejected_outputs" not in result or batch == result["rejected_command_sequences"] or len(set(batch)) != 1:
            continue
        if any(command["actual_causal"] != batch[0] for command in commands):
            continue
        received_gen = clock.count(received)
        end = max(clock.bounds(received, received_gen)[1] + span,
                  clock.bounds(received + span, received_gen)[1])
        result["next_complete_batch"] = dict(outputs=seq, command_sequences=batch,
                                             host_arrival_after_check_ms=(received - check_at) / MS,
                                             original_margin_at_arrival_ms=(min(limits.values()) - 1 - end) / MS)
        break
    if "rejected_outputs" not in result:
        raise ValueError("original gate candidate missing from Host evidence")
    result["allocation_history"] = list(allocation_history(run, nx_begin, nx_check))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(measure(parser.parse_args().run), indent=2))
