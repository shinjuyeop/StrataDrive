"""Join original control, transport and physical records for selected frames and the first lost slot."""
import argparse
import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from audit_integrated import admitted, proof_bytes, records, sent_observations
from clock_profile import Profile
from controller_load import audit as controller_load
from controller_releases import input_waits, issued, late_roots, period_ns, rows
from command_supply import distribution, path_inputs, receipts
from frame_authority import stages
from timing_contract import MS, PERIOD, packet_limits


def exchanged(run, binding):
    board = ((key, t, raw) for key, t, raw in records(run / "nx/carla-wire.bin", binding) if key[0] == 4)
    for key, t, raw in records(run / "trial/native-wire.bin", binding):
        if key[0] == 3:
            yield key, t, None, raw
        else:
            peer = next(board, None)
            if not peer or peer[0] != key or peer[2] != raw:
                raise ValueError(f"unmatched Outputs {key}")
            yield key, t, peer[1], raw
    if next(board, None):
        raise ValueError("unreceived NX Outputs")


def leaf_paths(commands, packets, observed, slots, zones, leaves, delivered, grant_limits):
    paths = []
    for i, cmd in enumerate(commands):
        batch, leaf = cmd["command_nx"], cmd["leaf"]
        zone = leaf.rsplit("-", 1)[0]
        payload = bytes.fromhex(packets[i])
        events = delivered["central-1", len(payload), int.from_bytes(payload[-4:], "little")]
        left, right = bisect_left(events, cmd["actual_nx"]), bisect_right(events, observed)
        slot = slots.get(batch)  # speed-controller slots exclude NormalStop
        if slot and slot["root_ns"] != cmd["root_nx"]:
            raise ValueError("different allocation parent")
        paths.append(dict(leaf=leaf, allocation=batch, controller=cmd["root_nx"],
                          controller_input=slot["controller_input_ns"] if slot else None,
                          controller_accepted=slot["controller_accepted_ns"] if slot else None,
                          grant_issued=slot["grant_issued_ns"] if slot else None,
                          grant_support=grant_limits.get(slot["grant_sequence"]) if slot else None,
                          central_actual_rx=slot["readiness"][-1]["central_actual_rx_ns"] if slot else None,
                          allocation_wheel=slot["readiness"][-1]["wheel"] if slot else None,
                          dispatched=cmd["command_envelope_sent_nx"], zone=zones.get((zone, cmd["token"], batch)),
                          leaf_accepted=leaves.get((leaf, batch)), actual=cmd["actual_nx"],
                          central_sdk=events[left] if right-left == 1 else None))
    return paths


def wire_window(near, trip, clock, span, binding, wheel_values):
    """Test each resident Host packet at the earliest admissible instant, before UE overhead."""
    window = []
    for i,(seq, at, sent, obs, flags, packets) in enumerate(near):
        start = max(at, trip["due"])
        end = min(trip["cutoff"], near[i+1][1] if i+1 < len(near) else trip["cutoff"])
        if start >= end or not flags[1]:
            continue
        cmd, limits, _, _ = packet_limits(tuple(packets))
        low, high = clock.bounds(start)
        proof = dict(actual=packets[:3], commands=packets[3:6], release=packets[6:14], credit=packets[14:21], permission=packets[-1])
        value = stages(clock, min(limits.values()), obs, start, span)
        why = None
        try:
            admitted(proof, flags, max(obs, low), max(obs, low), int(binding["application"]), wheel_values)
        except ValueError as error:
            why = str(error)
        window.append(dict(sequence=seq, start=start, end=end, nx_wire=sent, host_wire=at, observed=obs,
                           expiry=min(limits.values()), command_batch=[c["command_nx"] for c in cmd],
                           actual_minus_command_ns=[c["actual_nx"]-c["command_nx"] for c in cmd],
                           limiting=[k for k in limits if limits[k]==min(limits.values())], shape_error=why,
                           feasible_at_start=not why and obs<=high and min(value["preview_slack_ns"],value["observation_slack_ns"])>=0,
                           **value))
    return window


def parent_gaps(roots, first_new_root, due_bounds, span, period=20*MS, late=None):
    """Lower bound on gaps between the old parent's last start and any new-parent Outputs."""
    floor_roots = sorted(first_new_root)
    # Include transitions in which one generation was skipped or a later
    # packet referred to an older parent. Use the first qualifying wire time.
    first_at_or_after = [first_new_root[root] for root in floor_roots]
    for i in range(len(first_at_or_after)-2, -1, -1):
        first_at_or_after[i] = min(first_at_or_after[i], first_at_or_after[i+1])
    gaps, transport, inside = [], [], set()
    pairs = 0
    late = late or {}
    for old, new in zip(roots, roots[1:]):
        old_slot, new_slot = late.get(old, old), late.get(new, new)
        if (new_slot-old_slot) % period or new_slot <= old_slot:
            continue
        pairs += 1
        i = bisect_left(floor_roots, new)
        if i == len(floor_roots):
            continue
        sent = first_at_or_after[i]
        if sent < new:
            raise ValueError("new parent on wire before release")
        last_start = old_slot + 30*MS - span
        gaps.append(max(0, sent-last_start))
        transport.append(sent-new)
        # A physical due lies strictly inside even allowing for clock error.
        j = bisect_right(due_bounds, (last_start, float("inf")))
        while j < len(due_bounds) and due_bounds[j][0] < sent:
            if due_bounds[j][1] < sent:
                inside.add(j)
            j += 1
    return dict(positive_pairs=sum(gap > 0 for gap in gaps), observed_adjacent_pairs=pairs, matched_pairs=len(gaps), due_count=len(due_bounds),
                      due_strictly_in_gap=len(inside), lower_bound_gap_ms=distribution(gaps),
                      next_root_to_first_wire_ms=distribution(transport))


def audit(run, slot_file, out):
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    span = PERIOD + int(binding["wall_preview_reserve_ns"])
    if span != 12*MS or int(binding["model_step_ns"]) != PERIOD:
        raise ValueError("unexpected physical contract")
    clock = Profile(run)
    with slot_file.open() as stream:
        slots = {s["batch_ns"]: s for s in map(json.loads, stream)}
    zones, leaves, delivered, _ = path_inputs(run / "nx")
    grant_limits = {}
    matched_slots = set()
    for r in rows(run / "nx/central-1.transport.csv"):
        if r["event"] == "permission-limit":
            grant_limits[int(r["peer"])] = dict(kind=int(r["decision"]), source=int(r["original_source"]),
                                                expiry=int(r["inner_deadline"]))
        elif (r["event"], r["operation"], r["peer"], r["decision"]) == ("central-enqueued", "3", "0", "1"):
            batch = int(r["payload_source"])
            slot = slots.get(batch)
            if slot:
                if (slot["root_ns"], slot["command_expiry_ns"]) != (int(r["original_source"]), int(r["inner_deadline"])):
                    raise ValueError("allocation source or expiry differs from original enqueue")
                matched_slots.add(batch)
    if not slots or len(matched_slots) != len(slots):
        raise ValueError("allocation slots missing from this run")
    selected, trip, prev_cap, last_normal = {}, None, None, None
    for r in receipts(run, binding):
        frame, due = int(r["frame"]), int(r["wall_release_ns"])
        state = r["original_actual"]
        if r.get("normal_gate_overflow"):
            raise ValueError("gate trace overflow")
        if state["admitted_actual"]["normal"]:
            n = state["native"]
            obs = int(n["observed_ns"])
            at = int(r["wall_stage_admission_ns"])
            if obs in selected or not any(int(c["observed"]) == obs and c["phase"] == "stage" and not c["reason"]
                                          and int(c["first"]) <= at <= int(c["last"]) for c in r["normal_gate_checks"]):
                raise ValueError("missing unique matching stage")
            selected[obs] = dict(frame=frame, due=due, stage=at, generation=int(r["clock_stage_generation"]),
                                 applied=int(r["wall_applied_ns"]), expiry=int(r["original_nx_expiry"]),
                                 packets=n["actual"]+n["commands"]+n["release"]+n["credit"]+[n["permission"]])
            prev_cap = int(r["clock_applied_cap_ns"])
            last_normal = frame
        elif trip is None and "host_protection_selected_ns" in state and prev_cap:
            trip = dict(frame=frame, due=due, first_pump=int(r["wall_first_due_pump_ns"]), previous_cap=prev_cap,
                        previous_normal_frame=last_normal, follows_normal=frame==last_normal+1,
                        cutoff=min(due+PERIOD, prev_cap) if frame==last_normal+1 else None, selected=int(state["host_protection_selected_ns"]),
                        checks=r["normal_gate_checks"])
    due_times = [p["due"] for p in selected.values()]
    if trip and trip["follows_normal"]:
        due_times.append(trip["due"])
    due_bounds = sorted(clock.bounds(t) for t in due_times)
    parents, held = issued(run)
    roots = sorted(parents)
    first_new_root = {}
    wheel_values, first_cohort, feedback = {}, {}, {}
    metrics, limiting = defaultdict(list), Counter()
    wheel_to_complete = {}
    tightest = None
    near = []
    applied_count = 0
    for (kind, seq), host, sent, raw in exchanged(run, binding):
        if kind == 3:
            _, samples, _ = sent_observations(raw)
            source, value = samples[3]
            wheel_values[clock.source(source)] = value
            continue
        obs, flags, packets, _ = proof_bytes(raw)
        if trip and trip["follows_normal"] and host < trip["cutoff"]:
            packet = (seq, host, sent, obs, flags, packets)
            if host <= trip["due"]:
                near[:] = [packet]
            else:
                near.append(packet)
        if not flags[1]:
            continue
        cmd, limits, _, wheel = packet_limits(tuple(packets))
        # Any older parent in a mixed Outputs still caps its physical interval.
        # Ignore all other gates here to obtain an optimistic supply bound.
        oldest_parent = min(c["root_nx"] for c in cmd)
        first_new_root.setdefault(oldest_parent, sent)
        ids = tuple(c["command_nx"] for c in cmd)
        if len(set(ids)) == 1 and all(c["sequence"] == c["actual_causal"] for c in cmd) and flags[2:] == (255,255,255):
            first_cohort.setdefault(ids[0], sent)
            if ids[0] in slots and ids[0] not in feedback and all(c["actual_nx"] >= ids[0] for c in cmd):
                feedback[ids[0]] = sent
                ready = next((r for r in reversed(slots[ids[0]].get("readiness", [])) if r["reason"] == 0), None)
                if ready is not None and (wheel_rx := ready.get("central_actual_rx_ns")):
                    host_upper = clock.bounds(host)[1]
                    if not wheel_rx <= ids[0] <= sent <= host_upper:
                        raise ValueError("complete batch predates Central's original wheel or wire send")
                    wheel_to_complete[ids[0]] = wheel_rx
                    metrics["central_wheel_to_allocation"].append(ids[0]-wheel_rx)
                    metrics["central_wheel_to_first_three_actual_nx"].append(sent-wheel_rx)
                    metrics["central_wheel_to_first_three_actual_host_upper"].append(host_upper-wheel_rx)
        pick = selected.pop(obs, None)
        if not pick:
            continue
        expiry = min(limits.values())
        if pick.pop("packets") != packets or pick["expiry"] != expiry or not host <= pick["stage"] <= pick["applied"]:
            raise ValueError("original selected identity or clock order")
        paths = leaf_paths(cmd, packets, obs, slots, zones, leaves, delivered, grant_limits)
        stage = stages(clock, expiry, obs, pick["stage"], span, pick["generation"])
        slack = stage["preview_slack_ns"]
        if slack < 0:
            raise ValueError("selected expired authority")
        bounds = clock.bounds(host)
        if bounds[1] < sent:
            raise ValueError("impossible wire order")
        limits_here = sorted(k for k,v in limits.items() if v == expiry)
        limiting.update(['+'.join(limits_here)])
        first = first_cohort.get(ids[0]) if len(set(ids)) == 1 else None
        row = dict(**pick, sequence=seq, observed=obs, nx_wire=sent, host_wire=host, host_wire_nx_bounds=bounds,
                   first_sequence_matched_nx=first, drive_actual_wheel=wheel, limits=limits, paths=paths,
                   stage_upper_nx=clock.bounds(pick["stage"], pick["generation"])[1],
                   required_end_upper_nx=expiry-1-slack, margin_ns=slack)
        out.write(json.dumps(row)+'\n')
        if tightest is None or slack < tightest["margin_ns"]:
            tightest = row
        applied_count += 1
        m = {"stage_margin":slack, "observation_margin":stage["observation_slack_ns"],
             "joint_time_margin":min(slack,stage["observation_slack_ns"]), "nx_wire_margin":expiry-1-sent-span, "wire_to_stage_host":pick["stage"]-host,
             "wire_to_wire_upper":bounds[1]-sent, "stage_to_apply":pick["applied"]-pick["stage"],
             "due_to_stage":pick["stage"]-pick["due"], "actual_wheel_age_at_stage_upper":row["stage_upper_nx"]-wheel}
        if all(p["controller"] in parents for p in paths):
            oldest_root = min(p["controller"] for p in paths)
            oldest_input = min(parents[p["controller"]][0] for p in paths)
            m["original_controller_to_stage_upper"] = row["stage_upper_nx"]-oldest_root
            m["physical_input_to_stage_upper"] = row["stage_upper_nx"]-oldest_input
        if first:
            m["first_sequence_matched_to_selected_send"] = sent-first
        if len(set(ids)) == 1 and ids[0] in wheel_to_complete:
            m["central_wheel_to_selected_stage_upper"] = row["stage_upper_nx"]-wheel_to_complete[ids[0]]
        for p in paths:
            order = ["allocation","dispatched","zone","leaf_accepted","actual","central_sdk"]
            for a,b in zip(order, order[1:]):
                if p[a] is not None and p[b] is not None:
                    m[p['leaf']+'/'+a+'_to_'+b] = p[b]-p[a]
        for k,v in m.items():
            metrics[k].append(v)
    if selected:
        raise ValueError("selected physical observations missing on wire")
    if trip:
        trip["wire_window"] = wire_window(near, trip, clock, span, binding, wheel_values) if trip["follows_normal"] else []
    root_bound = parent_gaps(roots, first_new_root, due_bounds, span, period_ns(run), late_roots(run))
    root_bound.update(issued_parents=len(parents), held_releases=len(held))
    return dict(run=run.name, session=binding["run"], selected_frames=applied_count, root_bound=root_bound,
                controller_input_wait=input_waits(run, parents, held),
                controller_load=controller_load(run, parents, slots, leaves, feedback), distributions_ms={
        k:distribution(v) for k,v in metrics.items()}, limiting=limiting, tightest_selected=tightest, first_trip=trip)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("run","allocation_slots","selected_jsonl"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    with args.selected_jsonl.open("x") as out:
        print(json.dumps(audit(args.run, args.allocation_slots, out), indent=2))
