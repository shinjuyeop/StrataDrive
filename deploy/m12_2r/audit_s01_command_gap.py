"""Diagnose a rejected S01 preview or aged UE ingress from both wire recordings.

Both checks are offline. They grant no authority and cannot reconstruct
unrecorded Host publications in runtime recording mode.
"""
import argparse
import csv
import json
from pathlib import Path

from audit_integrated import proof_bytes, records
from audit_output_handover import wire_bounds
from audit_wall import require
from clock_profile import Profile
from frame_authority import read_frames
from release_windows import changed_ingress
from timing_contract import LEAVES, MS, PERIOD, packet_limits


NORMAL_PROOF_AGE = 8 * MS  # m7_native::normal_proof_age, inclusive


def batch(commands):
    """All three decoded roles must refer to a single original parent."""
    parents = {(c["root_sequence"], c["root_nx"], c["root_expiry_nx"]) for c in commands}
    if len(commands) != 3 or len(parents) != 1 or {c["leaf"] for c in commands} != set(LEAVES):
        return None
    root, source, parent_end = parents.pop()
    require(all(0 < source <= c["command_nx"] < c["expiry_nx"] <= parent_end for c in commands),
            "invalid command chronology")
    causal = all(c["actual_causal"] == c["sequence"] and c["command_nx"] <= c["actual_nx"] for c in commands)
    return dict(causal=causal, root=root, root_ns=source, command_sequences=[c["sequence"] for c in commands],
                expiry_ns=min(c["expiry_nx"] for c in commands))


def matched_outputs(run, binding, clock, start, end):
    window = {}
    for (kind, seq), at, raw in records(run / "trial/native-wire.bin", binding):
        if at > end:
            break
        if kind == 4 and at >= start:
            require(seq not in window, "repeated Host sequence")
            window[seq] = (at, raw)
    require(window, "empty Host output window")
    last = max(window)
    for (kind, seq), sent, raw in records(run / "nx/carla-wire.bin", binding):
        if kind != 4:
            continue
        if seq > last:
            break
        if seq not in window:
            continue
        at, copy = window.pop(seq)
        require(raw == copy and sent <= clock.bounds(at)[1], "wire disagreement")
        yield seq, sent, at, raw
    require(not window, "missing NX output")


def supply(run, binding, clock, start, end):
    for seq, sent, at, raw in matched_outputs(run, binding, clock, start, end):
        observed, flags, packets, _ = proof_bytes(raw)
        if flags[1]:
            # Decode original actuator context. Discard the older profile's
            # derived age ceilings, which do not apply to joint50-hv70.
            commands, _, _, _ = packet_limits(tuple(packets))
            cohort = batch(commands)
            if cohort:
                yield dict(cohort, output=seq, observed_ns=observed, sent_ns=sent,
                           host_ns=at, packets=packets[3:6])


def transition(run):
    trial = run / "trial"
    binding = json.loads((trial / "result.json").read_text())["binding"]
    with (trial / "native-first-boundary.csv").open() as stream:
        event, = csv.DictReader(stream)
    require(event["predicate"] == "CARLA_server_trip", "not a Host server trip")
    n = int(event["last_frame"])
    previous, current = read_frames(run / "engine-spool", binding, n, n + 1)
    prior = previous["original_actual"]
    now = current["original_actual"]
    require(prior["admitted_actual"]["normal"] and now["admitted_actual"]["protection"] and
            int(now["host_protection_selected_ns"]) == int(event["at_ns"]) and
            not int(current["normal_gate_overflow"]) and current["normal_gate_checks"],
            "missing transition evidence")
    return binding, event, previous, current


def ingress_age(clock, gate, trip, ingress, outputs):
    """Test one necessary freshness bound without assigning a sole cause."""
    require(gate["phase"] == "ingress" and gate["reason"] == "native_ingress_context"
            and int(gate["attempts"]) == 1 and gate["first"] == gate["last"],
            "not a single rejected ingress")
    observed, when, generation = (int(gate[k]) for k in ("observed", "last", "generation"))
    require(clock.dynamic and 0 < generation <= clock.count(when), "invalid ingress clock generation")
    require(observed in ingress, "missing UE ingress")
    at, originals, accepted = ingress[observed]
    require(at == when and not accepted and when <= trip, "rejected ingress time or outcome")
    match = None
    # Exhaust the iterator to check both ends of the entire capture window.
    for seq, sent, host, raw in outputs:
        stamp, flags, packets, _ = proof_bytes(raw)
        if stamp != observed:
            continue
        require(match is None, "ambiguous ingress observation")
        require(flags[1] and flags[2] == 255 and originals == packets[:3] + [packets[-1]],
                "ingress normal service or packet mismatch")
        require(0 < observed <= sent and 0 < host <= when, "noncausal ingress")
        low, high = clock.bounds(when, generation)
        require(0 < low <= high and sent <= high, "invalid ingress clock interval")
        margin = observed + NORMAL_PROOF_AGE - high
        require(margin < 0, "age does not explain ingress rejection")
        match = dict(output=seq, observed_nx_ns=observed, sent_nx_ns=sent, wire_host_ns=host,
                     ingress_host_ns=when, generation=generation, observed_to_send_ns=sent-observed,
                     wire_interval_ns=wire_bounds(clock, sent, host), host_to_ingress_ns=when-host,
                     age_bounds_ns=[max(sent, low)-observed, high-observed],
                     age_limit_ns=NORMAL_PROOF_AGE, age_margin_ns=margin)
    require(match is not None, "rejected observation not on wire")
    return match


def audit_ingress(run):
    binding, event, previous, current = transition(run)
    trip = int(event["at_ns"])
    require(int(previous["wall_applied_ns"]) <= trip <= int(current["wall_applied_ns"]),
            "Host trip outside physical transition")
    clock = Profile(run)
    outputs = matched_outputs(run, binding, clock, int(previous["wall_release_ns"]) - PERIOD, trip)
    rejected = ingress_age(clock, current["normal_gate_checks"][-1], trip,
                           changed_ingress(run / "engine-spool"), outputs)
    return dict(run=binding["run"], first_protected=int(current["frame"]),
                host_trip_ns=trip, rejected=rejected)


def audit(run):
    binding, event, previous, current = transition(run)
    n = int(event["last_frame"])
    prior = previous["original_actual"]
    preview = current["normal_gate_checks"][-1]
    require(preview["phase"] == "preview" and preview["reason"] == "native_command_expiry_within_interval",
            "last gate did not reject command expiry")
    due = int(current["wall_release_ns"])
    cap = int(previous["clock_applied_cap_ns"])
    span = int(binding["model_step_ns"]) + int(binding["wall_preview_reserve_ns"])
    require(int(binding["model_step_ns"]) == PERIOD and span >= PERIOD, "unexpected step")
    clock = Profile(run)
    output = list(supply(run, binding, clock, int(previous["wall_release_ns"]) - PERIOD,
                         int(current["wall_applied_ns"]) + PERIOD))
    old, = [x for x in output if x["observed_ns"] == int(prior["native"]["observed_ns"])]
    require(old["causal"] and old["packets"] == prior["native"]["commands"] and old["host_ns"] <= int(previous["wall_applied_ns"]),
            "previous application disagreement")
    last, = [x for x in output if x["observed_ns"] == int(preview["observed"])]
    when = int(preview["last"])
    gen = int(preview["generation"])
    upper = clock.bounds(when, gen)[1]
    bound = max(upper + span, clock.bounds(when + span, gen)[1])
    require(last["causal"] and last["host_ns"] <= when < cap <= int(event["at_ns"]) and
            upper < last["expiry_ns"] <= bound, "expiry does not explain last preview")
    successor = next((x for x in output if x["causal"] and x["root_ns"] > last["root_ns"]), None)
    require(successor is not None, "no complete successor in capture window")
    for item in output:
        item.pop("packets")
    return dict(run=binding["run"], first_protected=n + 1, due_host_ns=due, cap_host_ns=cap,
                last_check_host_ns=when, span_ns=span, preview_margin_ns=last["expiry_ns"] - 1 - bound,
                applied=old, rejected=last, successor=successor,
                noncausal_outputs=[x["output"] for x in output if not x["causal"]],
                root_interval_ns=successor["root_ns"] - last["root_ns"],
                successor_after_cap_ns=successor["host_ns"] - cap)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--ingress-age", action="store_true",
                        help="check the normal proof's age at a recorded UE ingress rejection")
    args = parser.parse_args()
    inspect = audit_ingress if args.ingress_age else audit
    print(json.dumps(inspect(args.run), indent=2, allow_nan=False))
