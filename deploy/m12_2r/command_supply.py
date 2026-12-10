"""Audit complete NX command batches and actual UE gate calls, using original clocks and packets."""
import argparse
from bisect import bisect_right
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import struct

from audit_integrated import admitted, proof_bytes, records, sent_observations
from clock_profile import Profile
from frame_authority import stages
from release_windows import changed_ingress
from timing_contract import LEAVES, MS, PERIOD, packet_limits, read_csv


def distribution(values, quantiles=(5, 50, 95)):
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    return dict(count=len(values), min=ordered[0] / MS, max=ordered[-1] / MS,
                **{f"p{q}": ordered[math.ceil(len(ordered) * q / 100) - 1] / MS for q in quantiles})


def receipts(run, binding):
    base = int(binding["frame"])
    spool = run / "engine-spool"
    with (spool / "receipt.idx").open("rb") as idx, (spool / "receipt").open("rb") as stream:
        while entry := idx.read(16):
            offset, size = struct.unpack("=QQ", entry)
            if offset != stream.tell() or not 0 < size <= 1048576:
                raise ValueError("receipt index")
            row = json.loads(stream.read(size))
            base += 1
            if (int(row["frame"]) != base or row["run"] != binding["run"] or row["session"] != binding["session"]
                    or row["actor"] != binding["actor"] or row["physics_generation"] != binding["physics"]["generation"]):
                raise ValueError("physical receipt identity")
            yield row


def path_inputs(nx):
    zones, leaves, delivered = {}, {}, defaultdict(list)
    for name in ("front-1", "rear-1"):
        for r in read_csv(nx / (name + ".transport.csv")):
            if r["event"] == "zone-received" and r["operation"] == "3":
                zones[name, int(r["token"]), int(r["payload_source"])] = int(r["ns"])
    for leaf in LEAVES:
        for r in read_csv(nx / (leaf + ".leaf-events.csv")):
            if r["event"] == "valid-input" and r["detail"] == "1":
                leaves[leaf, int(r["source"])] = int(r["ns"])
    for owner in ("front-1", "rear-1", "central-1"):
        event = "rx-queued" if owner == "central-1" else "send-begin"
        for r in read_csv(nx / (owner + ".sdk-api.csv")):
            if r["event"] == event:
                delivered[owner, int(r["bytes"]), int(r["crc"])].append(int(r["ns"]))
    readiness = defaultdict(list)
    for r in read_csv(nx / "central-1.transport.csv"):
        if r["event"] == "allocation-readiness":
            readiness[int(r["source"])].append(dict(at_nx_ns=int(r["ns"]), reason=int(r["decision"]),
                                                    prior_expiry_nx_ns=int(r["deadline"])))
    return zones, leaves, delivered, readiness


def audit(run, details):
    trial = run / "trial"
    result = json.loads((trial / "result.json").read_text())
    binding = result["binding"]
    if int(binding["wall_preview_reserve_ns"]) != 2 * MS or int(binding["model_step_ns"]) != PERIOD:
        raise ValueError("unexpected timing contract")
    span = PERIOD + 2 * MS
    clock = Profile(run)
    checks, selected = defaultdict(list), {}
    first_trip = None
    normal = expired = trace_frames = 0
    first_normal = normal_end = None
    previous_normal_frame = None
    for r in receipts(run, binding):
        frame = int(r["frame"])
        state = r["original_actual"]
        if r.get("normal_gate_overflow", 0):
            raise ValueError(f"gate trace overflow at frame {frame}")
        if "normal_gate_checks" not in r:
            raise ValueError(f"missing gate trace at frame {frame}")
        trace_frames += 1
        if state["admitted_actual"]["normal"]:
            if previous_normal_frame is not None and frame != previous_normal_frame + 1:
                raise ValueError("discontinuous normal authority")
            previous_normal_frame = frame
            normal += 1
            applied = int(r["wall_applied_ns"])
            first_normal = applied if first_normal is None else first_normal
            normal_end = int(r["physics_acquisition_end_ns"])
            expired += bool(r["wall_authority_expired_during_physics"])
            native = state["native"]
            observed = int(native["observed_ns"])
            if observed in selected:
                raise ValueError("reused normal physical observation")
            selected[observed] = (frame, int(r["wall_stage_admission_ns"]), int(r["clock_stage_generation"]),
                                  int(r["original_nx_expiry"]), [*native["actual"], *native["commands"],
                                  *native["release"], *native["credit"], native["permission"]])
        if "host_protection_selected_ns" in state and first_trip is None:
            first_trip = dict(frame=frame, host_ns=int(state["host_protection_selected_ns"]),
                              due_ns=int(r["wall_release_ns"]), applied_ns=int(r["wall_applied_ns"]))
        for c in r.get("normal_gate_checks", []):
            checks[int(c["observed"])].append((frame, c))
    ingress = changed_ingress(run / "engine-spool")
    zones, leaves, delivered, readiness = path_inputs(run / "nx")
    due_times = sorted(readiness)
    board = ((seq, at, raw) for (kind, seq), at, raw in records(run / "nx/carla-wire.bin", binding) if kind == 4)
    dist, gates, reasons = defaultdict(list), defaultdict(list), Counter()
    transition_counts = Counter()
    first_examples = {}
    batches = set()
    n_wire = near_first = near_repeat = 0
    rejected = []
    focal_batches = []
    chosen = set()
    wheels = {}
    previous_observation = 0
    for (kind, seq), received, raw in records(trial / "native-wire.bin", binding):
        if kind == 3:
            _, samples, _ = sent_observations(raw)
            source, value = samples[3]
            wheels[clock.source(source)] = value
            continue
        peer = next(board, None)
        if not peer or peer[0] != seq or peer[2] != raw:
            raise ValueError(f"NX and Host disagree at {seq}")
        sent = peer[1]
        observed, flags, packets, _ = proof_bytes(raw)
        if observed <= previous_observation:
            raise ValueError(f"ambiguous Outputs observation at {seq}")
        previous_observation = observed
        if not flags[1]:
            continue
        n_wire += 1
        cmds, limits, _, _ = packet_limits(tuple(packets))
        expiry = min(limits.values())
        margin = expiry - sent - span - 1
        rows = checks.pop(observed, [])
        target = selected.get(observed)
        if target:
            frame, at, generation, original, payload = target
            if original != expiry or packets != payload:
                raise ValueError(f"applied identity at {seq}")
            value = stages(clock, expiry, observed, at, span, generation)
            dist["admission"].append(value["preview_slack_ns"])
            if value["preview_slack_ns"] < 0:
                raise ValueError("negative selected preview")
            if not any(f == frame and c["phase"] == "stage" and not c["reason"]
                       and int(c["first"]) <= at <= int(c["last"]) for f, c in rows):
                raise ValueError("selected candidate lacks matching stage check")
            chosen.add(observed)
        by_frame = defaultdict(list)
        for frame, c in rows:
            at, end, gen = map(int, (c["first"], c["last"], c["generation"]))
            if not received <= at <= end or not 0 < gen <= clock.count(at):
                raise ValueError("UE check clock or causal order")
            stage = c["phase"]
            key = (frame, seq)
            value = stages(clock, expiry, observed, at, span, gen)
            if stage == "ingress" and c["reason"] != "remote_clock_expired":
                expected = (at, packets[:3] + [packets[-1]], int(not c["reason"]))
                if ingress.get(observed) != expected:
                    raise ValueError(f"ingress packets or decision differ at {seq}")
            if stage == "stage":
                prior = by_frame[key][-1] if by_frame[key] else None
                if not prior or prior["phase"] != "preview" or prior["reason"]:
                    raise ValueError("stage without successful preview")
                gates["preview_to_stage"].append(at - prior["last_host_ns"])
            reasons[stage + "/" + (c["reason"] or "ok")] += int(c["attempts"])
            low, high = clock.bounds(received)
            if high < sent:
                raise ValueError("impossible NX to Host wire order")
            event = dict(frame=frame, sequence=seq, observed_nx_ns=observed, expiry_nx_ns=expiry,
                         sent_nx_ns=sent, received_host_ns=received, wire_latency_bounds_ns=[max(0, low-sent), high-sent],
                         phase=stage, reason=c["reason"], attempts=c["attempts"], first_host_ns=at,
                         last_host_ns=end, generation=gen, margin_ns=value["preview_slack_ns"],
                         wire_margin_ns=stages(clock, expiry, observed, received, span)["preview_slack_ns"],
                         nx_margin_ns=margin, freshness_ns=value["observation_slack_ns"])
            by_frame[key].append(event)
            if c["reason"] or (first_trip and frame == first_trip["frame"]):
                witness = max(observed, clock.bounds(at, gen)[0])
                proof = dict(actual=packets[:3], commands=packets[3:6], release=packets[6:14],
                             credit=packets[14:21], permission=packets[-1])
                try:
                    admitted(proof, flags, witness, witness, int(binding["application"]), wheels)
                    event["instant_shape_error"] = None
                except ValueError as error:
                    event["instant_shape_error"] = str(error)
                event["limiting"] = [k for k, v in limits.items() if v == expiry]
                event["command_seq"] = [c["sequence"] for c in cmds]
                event["root_seq"] = [c["root_sequence"] for c in cmds]
            if first_trip and frame == first_trip["frame"]:
                rejected.append(event)
            details.write(json.dumps(event) + "\n")
        for events in by_frame.values():
            failure = next((e for e in events if e["reason"]), None)
            if failure:
                phase = failure["phase"]
                passed = "/".join(e["phase"] for e in events if not e["reason"] and e["first_host_ns"] < failure["first_host_ns"])
                boundary = (passed + " -> " if passed else "") + phase + ":" + failure["reason"]
                transition_counts[boundary] += 1
                if boundary not in first_examples or failure["first_host_ns"] < first_examples[boundary][-1]["first_host_ns"]:
                    first_examples[boundary] = events[:events.index(failure)+1]
        if not all(v == 255 for v in flags[2:]) or (first_trip and received >= first_trip["host_ns"]):
            continue
        same = len({(c["sequence"], c["command_nx"], c["root_sequence"]) for c in cmds}) == 1
        if not same or any(c["sequence"] != c["actual_causal"] for c in cmds):
            continue
        batch = cmds[0]["command_nx"]
        if batch in batches:
            near_repeat += 0 <= margin < MS
            continue
        batches.add(batch)
        near_first += 0 <= margin < MS
        dist["first_batch_nx_margin"].append(margin)
        dist["first_batch_host_margin"].append(stages(clock, expiry, observed, received, span)["preview_slack_ns"])
        root = cmds[0]["root_nx"]
        dist["root_to_allocation"].append(batch - root)
        dist["allocation_to_outputs"].append(sent - batch)
        dist["assemble_to_wire"].append(sent - observed)
        path = []
        for i, c in enumerate(cmds):
            leaf = c["leaf"]
            zone = leaf.rsplit("-", 1)[0]
            at_zone = zones.get((zone, c["token"], batch))
            accept = leaves.get((leaf, batch))
            packet = bytes.fromhex(packets[i])
            def sdk_time(owner):
                events = delivered[owner, len(packet), int.from_bytes(packet[-4:], "little")]
                matches = [t for t in events if max(c["actual_nx"], accept or 0) <= t <= observed]
                return matches[0] if len(matches) == 1 else None
            stamps = (batch, c["command_envelope_sent_nx"], at_zone, accept, sdk_time(zone), sdk_time("central-1"), sent)
            names = ("allocation_to_dispatch", "dispatch_to_zone", "zone_to_leaf", "leaf_to_zone_actual_send",
                     "zone_actual_send_to_central_sdk", "central_sdk_to_outputs")
            for name, a, b in zip(names, stamps, stamps[1:]):
                if a is not None and b is not None:
                    if b < a:
                        raise ValueError(f"noncausal {name} at {seq}")
                    dist[leaf + "/" + name].append(b - a)
            path.append(dict(leaf=leaf, stamps_nx_ns=stamps))
        if all(p["stamps_nx_ns"][-2] is not None for p in path):
            dist["last_central_sdk_to_outputs"].append(sent - max(p["stamps_nx_ns"][-2] for p in path))
        if len(focal_batches) < 3 or margin < focal_batches[-1]["margin_ns"]:
            index = bisect_right(due_times, batch)
            due = due_times[index-1] if index else None
            waits = [r for r in readiness.get(due, ()) if r["at_nx_ns"] <= batch]
            focal_batches.append(dict(sequence=seq, margin_ns=margin, root_nx_ns=root, expiry_nx_ns=expiry,
                                      last_due_nx_ns=due, readiness=waits, limiting=[k for k, v in limits.items() if v == expiry],
                                      path=path))
            focal_batches.sort(key=lambda v: v["margin_ns"])
            del focal_batches[3:]
    if checks or len(chosen) != normal:
        raise ValueError("unmatched UE gate or physics observation")
    verdict = json.loads((run / "runtime-verdict.json").read_text())
    if "normal" not in verdict or "frames" not in verdict:
        raise ValueError(f"incomplete original runtime verdict: {verdict.get('errors', [])}")
    if normal != verdict["normal"] or trace_frames != verdict["frames"]:
        raise ValueError("trace coverage differs from runtime verdict")
    camera_path = run / "shadow-delivery.json"
    video = None
    if camera_path.exists():
        camera = json.loads(camera_path.read_text())
        video = dict(complete=camera["complete"], pairs=camera["matched_physical"])
    elif "-nullrhi" not in [arg.lower() for arg in json.loads((run / "server-trial.json").read_text())["argv"]]:
        raise ValueError("missing camera delivery audit")
    boundary = trial / "native-first-boundary.csv"
    protection = next(iter(read_csv(boundary)), None) if boundary.is_file() else None
    if first_trip and (not protection or int(protection["at_ns"]) != first_trip["host_ns"]):
        raise ValueError("Host first protection differs from physical receipt")
    return dict(run=run.name, session=binding["run"], contract=verdict["drive_contract"],
                normal_frames=normal, expired_normal=expired, normal_s=(normal_end-first_normal)/1e9 if normal else 0,
                band_ms=verdict["band_ms"], protection=protection, first_trip=first_trip, joint=verdict["joint"],
                video=video,
                normal_outputs=n_wire, complete_batches=len(batches), first_batches_0_to_1ms=near_first,
                repeated_outputs_0_to_1ms=near_repeat, physical_receipts_with_trace=trace_frames,
                first_rejection_counts=dict(transition_counts), earliest_rejections=first_examples,
                gate_attempts=dict(reasons), distributions_ms={k: distribution(v) for k,v in sorted({**dist,**gates}.items())},
                first_protected_frame_checks=sorted(rejected, key=lambda v:v["first_host_ns"]),
                tightest_first_batches=focal_batches)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("gate_jsonl", type=Path, help="new file for all joined gate observations")
    args = parser.parse_args()
    with args.gate_jsonl.open("x") as details:
        report = audit(args.run, details)
    print(json.dumps(report, indent=2))
