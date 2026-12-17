"""Join each first complete normal Outputs batch to SDK, Host publication and UE ingress.

These are transport observations, not claims of command eligibility or application.
Clocks on opposite ends of the transport are never subtracted.
"""
import argparse
from collections import Counter, defaultdict, deque
import csv
import json
from pathlib import Path

from audit_active_plan import milliseconds
from audit_integrated import proof_bytes, records, require
from audit_parent_handover import parents
from command_supply import receipts
from release_windows import changed_ingress
from timing_contract import packet_limits


def publications(trial):
    status = json.loads((trial / "native-recording.json").read_text())
    if status["profile"] == "runtime":
        require(not status["publication_formatted"] and not (trial / "native-publication.csv").exists(),
                "unexpected runtime publications")
        return None
    require(not status["writer_failed"] and not status["publication_omitted"], "incomplete publication journal")
    data = {}
    previous = 0
    with (trial / "native-publication.csv").open() as stream:
        for row in csv.DictReader(stream):
            seq, obs, rx, begin, end = [int(row[k]) for k in
                ("sequence", "observed_nx", "received_host", "publish_begin_host", "publish_end_host")]
            require(seq > previous and obs > 0 and 0 < rx <= begin <= end, "invalid publication order")
            data[seq] = (obs, rx, begin, end)
            previous = seq
    require(len(data) == status["publication_eligible"] == status["publication_formatted"],
            "publication count mismatch")
    return data


def host_stages(wire, observed, packets, publication, ingress):
    result = {}
    if publication is not None:
        obs, rx, begin, end = publication
        require(obs == observed and rx <= wire <= begin <= end, "different or noncausal publication")
        result.update(wire_to_publish_begin=begin-wire, publish_duration=end-begin, wire_to_published=end-wire)
    if ingress is not None:
        at, originals, accepted = ingress
        require(originals == packets[:3] + [packets[-1]] and at >= wire, "invalid UE ingress")
        if publication is not None:
            require(at >= begin, "ingress before publication began")
            # The reader can finish while the publishing thread is still returning.
            result["ingress_minus_publish_end"] = at - end
        result["wire_to_ingress"] = at - wire
    return result


def release_drains(rows, entries, selected):
    """Only the pump that actually staged a physical receipt carries this marker."""
    sizes, elapsed, first = Counter(), [], None
    applied = changed = 0
    for row in rows:
        state = row["original_actual"]
        if "ordered_drained_at_release" not in state:
            continue
        count = state["ordered_drained_at_release"]
        require(type(count) is int and 1 <= count <= 256, "invalid release drain")
        sizes[count] += 1
        if not state["admitted_actual"]["normal"]:
            continue
        applied += 1
        pump, admission, staged, at = (int(row[key]) for key in (
            "wall_selected_pump_ns", "wall_stage_admission_ns", "wall_staged_ns", "wall_applied_ns"))
        require(0 < pump <= admission <= staged <= at, "noncausal pump")
        native = state["native"]
        obs = int(native["observed_ns"])
        require(obs not in selected, "reused drained observation")
        selected[obs] = (count, row)
        entry = entries.get(obs)
        if entry is None:  # An unchanged heartbeat has no new ingress event.
            continue
        received, originals, accepted = entry
        require(accepted and originals == [*native["actual"], native["permission"]] and
                pump <= received <= admission, "invalid drained ingress")
        changed += 1
        elapsed.append(at - received)
        if first is None:
            first = dict(frame=int(row["frame"]), observed_nx=obs, pump_host=pump,
                         ingress_host=received, admission_host=admission, applied_host=at)
    return dict(selected_pumps=sum(sizes.values()), outputs=sum(k*v for k, v in sizes.items()),
                size_histogram=dict(sizes), normal=applied, changed_and_applied=changed,
                changed_ingress_to_application_ms=milliseconds(elapsed), first=first)


def compare_drain(mark, history, current, epoch, counts, examples):
    """A drain of N ends at the staged output. Compare to the packet N positions earlier."""
    count, row = mark
    seq, wire, flags, packets = current
    native = row["original_actual"]["native"]
    require(flags[1] and packets[:6] == [*native["actual"], *native["commands"]] and
            packets[-1] == native["permission"], "wrong drained output")
    require(len(history) >= count, "missing pre-drain history")
    prior_seq, _, prior_flags, prior_packets = history[-count]
    if not prior_flags[1]:
        counts["prior_not_normal"] += 1
        return
    before, after = parents(prior_packets, epoch), parents(packets, epoch)
    if len(set(after)) != 1:
        counts["selected_mixed"] += 1
    elif len(set(before)) > 1:
        counts["mixed_to_matching"] += 1
        if len(examples) < 8:
            due = int(row["wall_release_ns"])
            examples.append(dict(frame=int(row["frame"]), before=before, after=after,
                                 previous_sequence=prior_seq, sequence=seq, drained=count,
                                 wire_after_due_ns=wire-due,
                                 pump_after_due_ns=int(row["wall_selected_pump_ns"])-due,
                                 applied_after_due_ns=int(row["wall_applied_ns"])-due))
    else:
        counts["same_parent" if before == after else "changed_parent"] += 1


def wire_bounds(clock, sent_nx, wire_host):
    """Bound the interval between wire records, including host and peer scheduling."""
    low, high = clock.bounds(wire_host)
    require(0 < sent_nx <= high and 0 < low <= high, "noncausal wire interval")
    return dict(wire_lower=max(0, low - sent_nx), wire_upper=high - sent_nx)


def audit(run, focus=None, *, wire_intervals=False):
    trial = run / "trial"
    binding = json.loads((trial / "result.json").read_text())["binding"]
    if wire_intervals:
        from clock_profile import Profile
        clock = Profile(run)
    eager = json.loads((run / "nx/plant-1.command.json").read_text())["env"].get("STRATADRIVE_M12_EAGER_OUTPUTS", "0")
    flag = run / "eager-outputs.txt"
    require(eager in ("0", "1") and (not flag.exists() or flag.read_text().strip() == eager),
            "Host and NX output mode differ")
    pubs = publications(trial)
    entries = changed_ingress(run / "engine-spool")
    selected, transitions, examples = {}, Counter(), []
    drains = release_drains(receipts(run, binding), entries, selected)
    history = deque(maxlen=256)
    sdk = defaultdict(list)
    with (run / "nx/central-1.sdk-api.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] == "rx-queued":
                sdk[int(row["bytes"]), int(row["crc"])].append(int(row["ns"]))
    board = ((seq, sent, raw) for (kind, seq), sent, raw in records(run / "nx/carla-wire.bin", binding) if kind == 4)
    samples, counts = defaultdict(list), Counter()
    prior, last, seen, example = 0, None, set(), None
    for (kind, seq), wire, raw in records(trial / "native-wire.bin", binding):
        if kind != 4:
            continue
        peer = next(board, None)
        require(peer and peer[0] == seq and peer[2] == raw, "different NX and Host Outputs")
        sent = peer[1]
        obs, flags, packets, _ = proof_bytes(raw)
        require(prior < obs <= sent, "unexpected Outputs timestamp")
        delta, prior = obs-prior, obs
        counts["outputs"] += 1
        publication = pubs.pop(seq, None) if pubs is not None else None
        entry = entries.get(obs)
        timings = host_stages(wire, obs, packets, publication, entry)
        if selected:
            current = (seq, wire, flags, packets)
            if obs in selected:
                compare_drain(selected.pop(obs), history, current, int(binding["application"]), transitions, examples)
            history.append(current)
        if not flags[1] or not all(v == 255 for v in flags[2:]) or packets[3:6] == last:
            continue
        last = packets[3:6]
        cmds, _, _, _ = packet_limits(tuple(packets))
        keys = {(c["sequence"], c["command_nx"], c["root_sequence"], c["root_nx"]) for c in cmds}
        if len(keys) != 1 or any(c["actual_causal"] != c["sequence"] for c in cmds):
            continue
        key, = keys
        if key in seen:
            continue
        seen.add(key)
        counts["complete_batches"] += 1
        if pubs is not None:
            counts["latest_slot_publications" if publication is not None else "intermediate_outputs"] += 1
        counts["ingress_recorded"] += int(entry is not None)
        counts["ingress_accepted"] += int(entry is not None and entry[2])
        counts["within_500us_of_prior_observation"] += int(delta < 500_000)
        stamps = []
        for actual, command in zip(packets[:3], cmds):
            data = bytes.fromhex(actual)
            matches = [t for t in sdk[len(data), int.from_bytes(data[-4:], "little")]
                       if command["actual_nx"] <= t <= obs]
            stamps.append(matches[0] if len(matches) == 1 else None)
        if None not in stamps:
            timings["last_central_sdk_to_outputs"] = sent - max(stamps)
            timings["last_central_sdk_to_observation"] = obs - max(stamps)
        timings["command_to_outputs"] = sent - key[1]
        if wire_intervals:
            timings.update(wire_bounds(clock, sent, wire))
        for name, value in timings.items():
            samples[name].append(value)
        if focus == obs:
            example = dict(observed_nx=obs, sequence=seq, sent_nx=sent, wire_host=wire,
                           command=key, central_sdk_nx=stamps, publication=publication,
                           ingress_host=entry[0] if entry else None, durations_ns=timings)
    require(not pubs and seen and (focus is None or example), "missing publication, batch or focus")
    require(next(board, None) is None, "unmatched trailing NX Outputs")
    require(not selected and sum(transitions.values()) == drains["normal"], "missing drained output")
    drains.update(parent_transitions=dict(transitions), mixed_to_matching_examples=examples)
    return dict(eager=eager == "1", publication_detail=pubs is not None, counts=dict(counts),
                release_drains=drains,
                latency_ms={k: milliseconds(v) for k, v in samples.items()}, focus=example)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--focus", type=int, help="first complete Outputs observation on the NX clock")
    parser.add_argument("--wire-bounds", action="store_true",
                        help="include clock-certified NX to Host wire intervals for first complete batches")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.focus, wire_intervals=args.wire_bounds), indent=2))
