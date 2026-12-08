"""Measure original feedback delivery and source headroom in the joint timing profile."""
import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import json
import struct
from pathlib import Path

from audit_host_supply import read_engine_calls
from audit_integrated import nx_wire, records, proof_bytes
from clock_profile import Profile
from command_supply import distribution, receipts
from controller_releases import issued, rows
from release_windows import changed_ingress
from timing_contract import MS, PERIOD, packet_limits


def route_sources(run):
    requests, _ = issued(run)
    by_input = {value: root for root, value in requests.items()}
    if len(by_input) != len(requests):
        raise ValueError("ambiguous Controller input and expiry")
    pose = None
    sources = {}
    stop = None
    for r in rows(run / "nx/central-1.events.csv"):
        if r["event"] == "normal-stop-requested":
            stop = int(r["ns"])
        elif r["event"] == "carla-route-source":
            if pose is not None:
                raise ValueError("route update without a matching request")
            pose = int(r["deadline"])
        elif r["event"] == "carla-speed-request":
            dep, expiry = int(r["value"]), int(r["deadline"])
            root = by_input[dep, expiry]
            if pose is None or not dep <= pose <= root or expiry > pose + 60*MS + 1:
                raise ValueError("Controller pose provenance or expiry")
            sources[root] = pose
            pose = None
    return sources, stop


def startup_permissions(run, entries):
    """Join original Drive ACKs to UE observations up to the first AllowNormal."""
    seen = {}
    last = None
    for stamp in sorted(entries):
        _, packets, accepted = entries[stamp]
        packet = packets[-1]
        if not packet or packet == last:
            continue
        last = packet
        reader = nx_wire(packet, 1, 4, 5)
        epoch, _, _, _, operation = reader.get("IQQQI")
        tag = reader.get("B")
        can_id, fd, flags, length = reader.get("IBBB")
        if (operation, tag, can_id, fd, length) != (0, 3, 0x194, 1, 64) or flags not in (0, 4):
            raise ValueError("unexpected Drive permission envelope")
        payload = reader.take(64)
        sequence, application, source = struct.unpack_from("<IIQ", payload, 4)
        if application != epoch:
            raise ValueError("Drive permission epoch differs from envelope")
        key = (epoch, source)
        seen[key] = sequence
        if payload[:4] == bytes((1, 0, 1, 1)):
            break
    else:
        return None

    issued = {(int(r["epoch"]), int(r["original_source"])): int(r["peer"])
              for r in rows(run / "nx/central-1.transport.csv") if r["event"] == "permission-issued"}
    if any(issued.get(k) != seq for k, seq in seen.items()):
        raise ValueError("UE startup grant differs from issued identity")
    first, end = next(iter(seen)), key
    acknowledged = set()
    for r in rows(run / "nx/rear-1-drive.transport.csv"):
        k = (int(r["epoch"]), int(r["payload_source"]))
        if r["event"] == "leaf-completed" and r["decision"] == "1" and k in issued and first <= k <= end:
            acknowledged.add(k)
    if not seen.keys() <= acknowledged:
        raise ValueError("UE startup grant lacks a corresponding accepted Drive original")
    times = [source for _, source in seen]
    return dict(drive_accepted=len(acknowledged), observed_by_ue=len(seen),
                missing=len(acknowledged - seen.keys()), first_normal_sequence=sequence,
                first_normal_accepted=bool(accepted),
                longest_source_gap_ms=max((b-a for a,b in zip(times,times[1:])), default=0)/MS)


def verify_ingress(run, binding):
    entries = changed_ingress(run / "engine-spool")
    if not entries:
        raise ValueError("missing UE ingress observations")
    start, end = min(entries), max(entries)
    previous = None
    matched, missed = 0, 0
    expected_order = iter(entries)
    previous_receive = 0
    for (kind, _), arrival, raw in records(run / "trial/native-wire.bin", binding):
        if kind != 4:
            continue
        observed, _, packets, _ = proof_bytes(raw)
        if observed > end:
            break
        actual = packets[:3] + [packets[-1]]
        if observed in entries:
            at, original, _ = entries[observed]
            if next(expected_order) != observed or at < previous_receive:
                raise ValueError("UE processed original feedback out of wire order")
            previous_receive = at
            if original != actual or at < arrival:
                raise ValueError(f"ingress payload or arrival differs at {observed}")
            matched += 1
        elif start < observed < end and actual != previous:
            missed += 1
        previous = actual
    if matched != len(entries):
        raise ValueError("unmatched UE ingress")
    all_times = [at for at, _, _ in entries.values()]
    first_at, last_at = min(all_times), max(all_times)
    times = sorted(at for at, _, accepted in entries.values() if accepted)
    _, sync = read_engine_calls(run / "runtime/frame-sync.bin").get("frame_sync", ([], []))
    # Bound engine statistics to the period with genuine ingress observations.
    calls = [c for c in sync if c["end_ns"] >= first_at and c["begin_ns"] <= last_at]
    overlaps = [(c, bisect_left(times, c["end_ns"]) - bisect_right(times, c["begin_ns"]))
                for c in calls if c["end_ns"] > c["begin_ns"]]
    longest = max(overlaps, key=lambda pair: pair[0]["wall_ns"], default=None)
    return dict(journal_changes=matched, accepted=len(times), missed_between_first_and_last=missed,
                wire_order_and_receive_time_verified=True,
                startup_permissions=startup_permissions(run, entries),
                verified_while_in_frame_sync=sum(n for _, n in overlaps),
                frame_sync_calls_with_ingress=sum(n > 0 for _, n in overlaps),
                longest_frame_sync_ms=longest[0]["wall_ns"]/MS if longest else None,
                ingress_during_longest_sync=longest[1] if longest else None)


def gate_headroom(clock, at, gen, span, observed, commands, limits, poses, stop):
    upper = clock.bounds(at, gen)[1]
    through = max(upper + span, clock.bounds(at + span, gen)[1])
    roots = {c["root_nx"] for c in commands}
    if any(root not in poses and (stop is None or root < stop) for root in roots):
        raise ValueError("driving request lacks its original pose")
    groups = defaultdict(list)
    for name, expiry in limits.items():
        group = "credit" if name.startswith("credit") else name.rsplit(".", 1)[-1]
        groups[group].append(expiry - 1 - through)
    driving_poses = [poses[root] for root in roots if root in poses]
    if driving_poses:
        groups["pose_model_input"] = [min(driving_poses) + 60*MS - through]
    groups["proof_at_check"] = [observed + 8*MS - upper]
    return {name: min(values) for name, values in groups.items()}


def measure(run):
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    audit = json.loads((run / "integrated-audit.json").read_text())
    if audit["original_packet_comparison"] != "PASS":
        raise ValueError("expected a byte-matched Host/NX run")
    profile = (run / "hv-profile.txt").read_text().strip()
    if profile != "m12-wall10-joint50-hv70-v1" or int(binding["model_step_ns"]) != PERIOD:
        raise ValueError("expected the joint 50/70ms profile and 10ms physics")
    clock = Profile(run)
    poses, stop = route_sources(run)
    span = PERIOD + int(binding["wall_preview_reserve_ns"])
    if span != 12*MS:
        raise ValueError("unexpected physics reserve")
    margins = defaultdict(list)
    protected_frame = None
    rejection = None
    pump = None
    for r in receipts(run, binding):
        original = r["original_actual"]
        if protected_frame is None and margins and original["admitted_actual"]["protection"]:
            protected_frame = int(r["frame"])
            rejection = next((c for c in r["normal_gate_checks"] if c["reason"]), None)
            at = int(r.get("wall_first_due_pump_ns", 0))
            stamp = int(r.get("wall_first_due_observed_nx", 0))
            if at and stamp:
                pump = dict(first=at, observed=stamp, generation=clock.count(at))
        if not original["admitted_actual"]["normal"]:
            continue
        p = original["native"]
        packets = (*p["actual"], *p["commands"], *p["release"], *p["credit"], p["permission"])
        commands, limits, _, _ = packet_limits(packets)
        if min(limits.values()) != int(r["original_nx_expiry"]):
            raise ValueError(f'profile expiry differs at frame {r["frame"]}; run with the matching timing_contract')
        t, gen = int(r["wall_stage_admission_ns"]), int(r["clock_stage_generation"])
        values = gate_headroom(clock, t, gen, span, int(p["observed_ns"]), commands, limits, poses, stop)
        for name, value in values.items():
            margins[name].append(value)
    if len(margins["proof_at_check"]) != audit["nx_normal_intervals"]:
        raise ValueError("normal receipt count differs from the wire audit")
    observed = {k: distribution(v) for k, v in sorted(margins.items())}
    failed = None
    first_pump_candidate = None
    check = rejection or pump
    if check:
        target = int(check["observed"])
        for (kind, seq), _, raw in records(run / "trial/native-wire.bin", binding):
            if kind != 4:
                continue
            stamp, flags, packets, _ = proof_bytes(raw)
            if stamp != target:
                continue
            if not flags[1] and not rejection:
                break
            cmds, limits, _, _ = packet_limits(tuple(packets))
            values = gate_headroom(clock, int(check["first"]), int(check["generation"]),
                                   span, stamp, cmds, limits, poses, stop)
            candidate = dict(frame=protected_frame, sequence=seq, margin_ms={k: v/MS for k, v in values.items()})
            if rejection:
                failed = dict(**candidate, phase=rejection["phase"], reason=rejection["reason"])
            else:
                first_pump_candidate = candidate
            break
        if rejection and failed is None:
            raise ValueError("unmatched rejected candidate")
    return dict(run=run.name, session=binding["run"], ingress=verify_ingress(run, binding),
                admitted_stage_margin_ms=observed, first_protected_frame=protected_frame, first_rejection=failed,
                projected_first_pump_without_rejection=first_pump_candidate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(measure(parser.parse_args().run), indent=2))
