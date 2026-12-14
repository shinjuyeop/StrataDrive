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

from audit_integrated import frame, nx_wire, proof_bytes, require, stop_selection, wire_records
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


def audit(run):
    trial = run / "trial"
    integrated = json.loads((run / "integrated-audit.json").read_text())
    require(integrated["original_packet_comparison"] == integrated["physics"]["journal"] == "PASS",
            "verified physical journal required")
    before, after = transition(trial, integrated)
    binding = json.loads((trial / "result.json").read_text())["binding"]
    require(before["run"] == binding["run"], "run mismatch")
    epoch = int(binding["application"])
    prior = actuals(before["original_actual"]["native"]["actual"])
    causal = [p["causal"] for p in prior]
    clock = Profile(run)
    due = int(after["wall_release_ns"])
    cutoff = int(after["original_actual"].get("host_protection_selected_ns", after["wall_applied_ns"]))
    matched = mismatched = 0
    first = None
    with (trial / "native-wire.bin").open("rb") as wire:
        for (kind, seq), arrival, _, raw in wire_records(wire, binding):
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
    return dict(last_driving_frame=int(before["frame"]), last_physical_causal=causal,
                due_ns=due, cutoff_ns=cutoff, first_stationary_packet=first,
                matching=matched, mismatching=mismatched,
                stationary_applied=bool(after["original_actual"]["admitted_actual"]["normal_stop"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(audit(parser.parse_args().run), indent=2))
