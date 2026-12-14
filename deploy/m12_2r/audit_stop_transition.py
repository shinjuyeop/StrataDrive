"""Compare stationary StopLease packets with the last physically applied P05 sources.

Only the integrated journal establishes physical use. An unselected packet
can identify a continuity failure but cannot earn credit for a normal stop.
"""
import argparse
import csv
from itertools import islice
import json
from pathlib import Path
import struct

from audit_integrated import HEADER, frame, nx_wire, proof_bytes, require, stop_selection, wire_records
from clock_profile import Profile


def stop_packets(commands):
    requests, results = [], []
    require(len(commands) == 3, "missing stationary role")
    for command in commands:
        raw = bytes.fromhex(command)
        require(len(raw) >= 8 and raw[:4] == b"STP1", "not a stationary selection")
        q, r = struct.unpack_from(">HH", raw, 4)
        require(q and r and 8+q+r == len(raw), "bad selection size")
        requests.append(raw[8:8+q].hex())
        results.append(raw[8+q:].hex())
    return dict(stop_requests=requests, stop_results=results)


def actuals(packets):
    require(len(packets) == 3 and all(packets), "missing Actual")
    return [frame(nx_wire(p, int(i == 2), 7, 9), i, True) for i, p in enumerate(packets)]


def transition(trial, integrated):
    path = trial / "native-first-boundary.csv"
    trip = None
    if path.exists():
        with path.open() as stream:
            trip, = csv.DictReader(stream)
        last = int(trip["last_frame"])
    else:
        require(integrated["nx_stationary_intervals"] > 0, "no terminal hold")
        last = int(integrated["last_frame"]) - integrated["nx_stationary_intervals"]
    with (trial / "trace.jsonl").open("rb") as stream:
        first = json.loads(next(stream))["receipt"]
        offset = last - int(first["frame"])
        require(offset > 0, "missing normal approach")
        a = json.loads(next(islice(stream, offset-1, None)))["receipt"]
        b = json.loads(next(stream))["receipt"]
    require((int(a["frame"]), int(b["frame"])) == (last, last+1) and a["run"] == b["run"] and
            a["original_actual"]["admitted_actual"]["normal"], "wrong last driving frame")
    output = b["original_actual"]["admitted_actual"]
    if trip:
        require(output["protection"] and int(b["original_actual"]["host_protection_selected_ns"]) ==
                int(trip["at_ns"]), "wrong local trip")
    else:
        require(output["normal_stop"] and not output["protection"], "missing physical stop")
    return a, b


def physical_handoff(run, before, epoch):
    """Bind the first StopLease dispatch to a settled, not merely delivered, command."""
    command = None
    stops = {}
    with (run / "nx/central-1.transport.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] != "central-enqueued" or int(row["epoch"]) != epoch:
                continue
            if row["operation"] == "3":
                require(not stops, "new command during stop handoff")
                command = int(row["payload_source"])
            if row["operation"] == "5":
                stops[int(row["peer"])] = int(row["sent"])
                if len(stops) == 2:
                    break
    require(command and set(stops) == {0, 1}, "missing stop dispatch")
    sent = min(stops.values())
    evidence = None
    with (run / "nx/central-1.events.csv").open() as stream:
        events = csv.DictReader(stream)
        for event in events:
            if event["event"] not in ("carla-stop-applied", "carla-stop-unmatched"):
                continue
            paired = next(events, None)
            require(paired and paired["event"] == "carla-stop-command" and
                    all(int(v["epoch"]) == epoch and int(v["role"]) == 7 for v in (event, paired)),
                    "wrong physical selection owner")
            if int(paired["ns"]) <= sent:
                evidence = event, paired
    require(evidence and evidence[0]["event"] == "carla-stop-applied", "stop before physical match")
    event, paired = evidence
    number, observed, sequence = int(event["value"]), int(event["deadline"]), int(paired["value"])
    require(int(paired["deadline"]) == command <= observed <= int(event["ns"]) <= int(paired["ns"]) <= sent,
            "selected proof does not cover last issued command")
    require(number <= int(before["frame"]), "future physical selection")
    with (run / "trial/trace.jsonl").open("rb") as stream:
        first = json.loads(next(stream))["receipt"]
        offset = number - int(first["frame"])
        require(offset > 0, "missing earlier physical selection")
        selected = json.loads(next(islice(stream, offset-1, None)))["receipt"]
    require(selected["run"] == before["run"] and int(selected["frame"]) == number and
            int(selected["application"]) == epoch and selected["original_actual"]["admitted_actual"]["normal"],
            "unbound physical frame")
    packet = selected["original_actual"]["native"]
    require(int(packet["observed_ns"]) == observed and
            all(v["causal"] == sequence for v in actuals(packet["actual"])), "unselected normal proof")
    return dict(frame=number, host_applied_ns=int(selected["wall_applied_ns"]),
                observed_ns=observed, source_ns=command, sequence=sequence,
                checked_ns=int(event["ns"]), first_stop_sent_ns=sent)


def audit(run, *, require_echo=False):
    trial = run / "trial"
    integrated = json.loads((run / "integrated-audit.json").read_text())
    require(integrated["original_packet_comparison"] == integrated["physics"]["journal"] == "PASS",
            "verified physical journal required")
    before, after = transition(trial, integrated)
    binding = json.loads((trial / "result.json").read_text())["binding"]
    require(before["run"] == binding["run"], "run mismatch")
    epoch = int(binding["application"])
    handoff = physical_handoff(run, before, epoch) if require_echo else None
    prior = actuals(before["original_actual"]["native"]["actual"])
    causal = [p["causal"] for p in prior]
    clock = Profile(run)
    due = int(after["wall_release_ns"])
    cutoff = int(after["original_actual"].get("host_protection_selected_ns", after["wall_applied_ns"]))
    matched = mismatched = 0
    first = None
    with (trial / "native-wire.bin").open("rb") as wire:
        for (kind, seq), arrival, _, raw in wire_records(wire, binding):
            if handoff and kind == 3 and "echo_wire_sequence" not in handoff:
                number, = struct.unpack_from(">Q", raw, HEADER.size)
                if number == handoff["frame"]:
                    echo, pose_frame = struct.unpack_from(">QQ", raw, len(raw)-48)
                    require(echo == handoff["observed_ns"] and pose_frame == number and
                            arrival >= handoff["host_applied_ns"], "wrong physical echo")
                    handoff["echo_wire_sequence"] = seq
            if kind != 4 or not int(before["wall_applied_ns"]) <= arrival <= cutoff:
                continue
            observed, flags, packets, _ = proof_bytes(raw)
            if flags[1] or not all(p and p.startswith("53545031") for p in packets[3:6]):
                continue
            current = actuals(packets[:3])
            if any(p["state"] != 0 for p in current):
                continue
            proof = dict(stop_packets(packets[3:6]), enable_ns=flags[0])
            at = max(arrival, due)
            now = max(observed, clock.source(at))
            end = clock.bounds(at+10_000_000, clock.count(at))[1]
            # Check every other StopLease predicate before isolating causality.
            try:
                lease = stop_selection(proof, current, now, application=epoch, end=end, decode=nx_wire)
            except ValueError:
                continue
            candidate = [p["causal"] for p in current]
            if first is None:
                first = dict(wire_sequence=seq, host_arrival_ns=arrival, nx_observed_ns=observed,
                             lease=lease, causal=candidate)
            if candidate == causal:
                matched += 1
            else:
                mismatched += 1
    require(first is not None, "no comparable StopLease")
    if handoff:
        require("echo_wire_sequence" in handoff and causal == [handoff["sequence"]]*3,
                "missing echo or changed final physical sources")
        with (run / "nx/carla-wire.bin").open("rb") as wire:
            received = next((at for (kind, seq), at, _, _ in wire_records(wire, binding)
                             if kind == 3 and seq == handoff["echo_wire_sequence"]), None)
        require(received and handoff["observed_ns"] <= received <= handoff["checked_ns"],
                "NX did not receive selection before handoff")
        handoff["nx_received_ns"] = received
    return dict(last_driving_frame=int(before["frame"]), last_physical_causal=causal,
                **(dict(physical_handoff=handoff) if handoff else {}),
                due_ns=due, cutoff_ns=cutoff, first_stationary_packet=first,
                matching=matched, mismatching=mismatched,
                stationary_applied=bool(after["original_actual"]["admitted_actual"]["normal_stop"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--require-echo", action="store_true", help="verify the Active physical handoff")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, require_echo=args.require_echo), indent=2))
