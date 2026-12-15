"""Locate successor CAN parents at the first local Active protection boundary.

This is a timing diagnostic. A captured proof never counts as physical admission.
"""
import argparse
import csv
from itertools import islice
import json
from pathlib import Path

from audit_active_plan import rows
from audit_integrated import frame, nx_wire, proof_bytes, require, wire_records
from clock_profile import Profile


def receipts(trial, boundary):
    last = int(boundary["last_frame"])
    with (trial / "trace.jsonl").open("rb") as stream:
        first = json.loads(next(stream))["receipt"]
        offset = last - int(first["frame"])
        require(offset >= 0, "boundary before first physical receipt")
        before = first if not offset else json.loads(next(islice(stream, offset - 1, None)))["receipt"]
        after = json.loads(next(stream))["receipt"]
    require((int(before["frame"]), int(after["frame"])) == (last, last + 1)
            and before["original_actual"]["admitted_actual"]["normal"]
            and after["original_actual"]["admitted_actual"]["protection"]
            and int(after["original_actual"]["host_protection_selected_ns"]) == int(boundary["at_ns"]),
            "missing normal to local protection transition")
    require(before["run"] == after["run"], "physical run changed during protection")
    return before


def central_requests(run, binding):
    plans = {}
    for row in rows(run / "nx/live-plan.jsonl"):
        ref = row.get("active_reference")
        if ref and row["active_offered"]:
            key = tuple(ref[6:8])
            require(key not in plans and row["run"] == binding["run"] and
                    ref[0] == int(binding["application"]) and
                    ref[3] == row["slot"] <= row["native_decision"] == ref[5] <= row["observed"] < ref[4],
                    "invalid Active reference")
            plans[key] = dict(plan=key, scene_frame=row["scene"][2], release_ns=ref[3],
                              decision_ns=ref[5], observed_ns=row["observed"], expires_ns=ref[4])
    roots = {}
    selected = None
    with (run / "nx/central-1.events.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] not in ("carla-ai-plan", "carla-ai-request"):
                continue
            require(int(row["epoch"]) == int(binding["application"]), "Central request epoch")
            if row["event"] == "carla-ai-plan":
                require(selected is None, "overlapping Central plans")
                selected = int(row["value"]), int(row["deadline"])
            else:
                root, end = int(row["value"]), int(row["deadline"])
                require(selected in plans and root not in roots and
                        plans[selected]["decision_ns"] <= root <= int(row["ns"]) < end <= plans[selected]["expires_ns"],
                        "unbound Central request")
                roots[root] = dict(**plans[selected], request_ns=root, deadline_ns=end)
                selected = None
    require(selected is None, "unpaired Central plan")
    return roots


def command_parent(packet, role, epoch, roots):
    data = nx_wire(packet, int(role == 2), role + 2, 5)
    ep, _, _, _, op = data.get("IQQQI")
    command = frame(data, role, False)
    require(op == 0 and data.get("B") == 1, "missing command parent")
    parent_epoch, seq, root, deadline, *_ = data.get("IIQQdddB")
    oldest, expiry = data.get("QQ")
    require(ep == parent_epoch == command["epoch"] == epoch and command["causal"] == seq and
            root in roots and oldest <= root <= command["source"] < expiry <= deadline <= roots[root]["deadline_ns"],
            "invalid Active command parent")
    return dict(**roots[root], command_ns=command["source"], command_seq=command["seq"])


def learned_command(motion, binding, roots):
    """Bind the three applied P05 commands to the very same Learned request."""
    require(all(str(motion[k]) == str(binding[k]) for k in ("run", "actor", "session", "application")),
            "wrong physical source at interruption")
    commands = motion["original_actual"]["native"]["commands"]
    require(len(commands) == 3, "missing physical command at interruption")
    parents = [command_parent(raw, i, int(binding["application"]), roots)
               for i, raw in enumerate(commands)]
    require(len({p["request_ns"] for p in parents}) == 1 and parents[0]["plan"][1] == 4302,
            "missing physical Learned 4302 authority at interruption")
    return dict(plan=parents[0]["plan"], request_ns=parents[0]["request_ns"])


def successor_count(parents, previous):
    require(len(parents) == 3, "expected three CAN roles")
    plans = [p["plan"] for p in parents]
    return max((plans.count(key) for key in set(plans) - previous), default=0)


def record_proof(result, previous, sequence, arrival, observed, parents):
    count = successor_count(parents, previous)
    if arrival <= result["host_protection_ns"]:
        result["max_roles_before_protection"] = max(result["max_roles_before_protection"], count)
    if 0 < count < 3 and result["first_partial"] is None:
        result["first_partial"] = dict(plans=[p["plan"] for p in parents], host_arrival_ns=arrival,
                                       arrival_minus_cap_ns=arrival - result["prior_host_cap_ns"])
    if count == 3 and result["first_complete"] is None and all(p["actual_matched"] for p in parents):
        result["first_complete"] = dict(
            wire_sequence=sequence, plan=parents[0]["plan"], nx_observed_ns=observed,
            host_arrival_ns=arrival, arrival_minus_cap_ns=arrival - result["prior_host_cap_ns"],
            nx_remaining_ns=result["prior_nx_expiry_ns"] - observed, parents=parents)


def controller_trace(run, epoch, start, end, last_frame, clock):
    """Keep local UDP submission distinct from an NX observation or an accepted pose."""
    kinds = {"carla-ai-not-ready", "carla-ai-controller-wait", "carla-ai-input-wait",
             "carla-controller-held", "carla-controller-late-root", "carla-ai-handoff",
             "carla-ai-pose", "carla-ai-plan", "carla-ai-request"}
    events = []
    with (run / "nx/central-1.events.csv").open() as stream:
        for row in csv.DictReader(stream):
            at = int(row["ns"])
            if not start <= at <= end or row["event"] not in kinds:
                continue
            require(int(row["epoch"]) == epoch and int(row["role"]) == 7, "wrong Controller owner")
            events.append(dict(nx_ns=at, event=row["event"], value=int(row["value"]),
                               deadline=int(row["deadline"])))

    # The last few acquisition slots can include a batched send, a missing
    # sample or a blocked socket. Only a recorded send gets an NX time range.
    poses = {}
    with (run / "trial/pose-timing.csv").open() as stream:
        for row in csv.DictReader(stream):
            n = int(row["frame"])
            if not last_frame - 3 <= n <= last_frame:
                continue
            kind = row["event"]
            if kind not in ("receipt", "sent"):
                continue
            begin, finish = int(row["begin_ns"]), int(row["end_ns"])
            pose = poses.setdefault(n, dict(source_ns=int(row["source_ns"])))
            require(int(row["source_ns"]) == pose["source_ns"] and begin <= finish, "bad pose timing")
            if kind == "receipt":
                require("host_acquired_ns" not in pose, "duplicate pose receipt")
                pose.update(host_acquired_ns=begin, host_read_ns=finish)
            else:
                require(pose.get("host_read_ns") == begin and "host_sent_ns" not in pose,
                        "unmatched pose send")
                pose.update(host_sent_ns=finish, send_end_nx_bounds_ns=clock.bounds(finish))
    return dict(nx_events=events, pose_frames=poses)


def audit(run, *, controller=False):
    trial = run / "trial"
    integrated = json.loads((run / "integrated-audit.json").read_text())
    require(integrated["original_packet_comparison"] == integrated["physics"]["journal"] == "PASS",
            "original packet comparison and physical journal required")
    with (trial / "native-first-boundary.csv").open() as stream:
        boundary, = csv.DictReader(stream)
    prior = receipts(trial, boundary)
    binding = json.loads((trial / "result.json").read_text())["binding"]
    epoch = int(binding["application"])
    require(all(str(prior[k]) == str(binding[k]) for k in ("run", "actor", "session", "application"))
            and int(prior["physics_generation"]) == int(binding["physics"]["generation"]),
            "last physical receipt belongs to another session")
    roots = central_requests(run, binding)
    old = [command_parent(raw, i, epoch, roots)
           for i, raw in enumerate(prior["original_actual"]["native"]["commands"])]
    require(len(old) == 3, "incomplete last applied command set")
    previous = {p["plan"] for p in old}
    cap, selected = int(prior["clock_applied_cap_ns"]), int(boundary["at_ns"])
    expiry = int(prior["original_nx_expiry"])
    last_request = max(p["request_ns"] for p in old)
    successor = next((p for r, p in roots.items() if r > last_request and p["plan"] not in previous), None)
    result = dict(last_frame=int(prior["frame"]), prior_plans=sorted(previous), prior_host_cap_ns=cap,
                  prior_nx_expiry_ns=expiry, host_protection_ns=selected, max_roles_before_protection=0,
                  first_successor_request=successor, first_partial=None, first_complete=None)
    if controller:
        clock = Profile(run)
        require(clock.dynamic, "paired clock observations required for Controller trace")
        end = max(expiry, successor["request_ns"] if successor else 0)
        result["controller"] = controller_trace(run, epoch, last_request, end + 1_000_000,
                                                result["last_frame"], clock)
    with (trial / "native-wire.bin").open("rb") as stream:
        for (kind, sequence), arrival, _, raw in wire_records(stream, binding):
            if kind != 4 or arrival < int(prior["wall_applied_ns"]) or arrival > selected + 10_000_000:
                continue
            observed, flags, packets, _ = proof_bytes(raw)
            if not flags[1]:
                continue
            # The wire also contains unused snapshots. Record the first mixed
            # cohort, even if it arrived in the tick after protection.
            parents = []
            for i, packet in enumerate(packets[3:6]):
                parent = command_parent(packet, i, epoch, roots)
                actual = frame(nx_wire(packets[i], int(i == 2), 7, 9), i, True)
                matched = (actual["epoch"] == epoch and actual["causal"] == parent["command_seq"] and
                           actual["origin"] == 1 and actual["state"] in (1, 2) and
                           parent["command_ns"] <= actual["source"] <= observed)
                parents.append(dict(**parent, actual_ns=actual["source"], actual_matched=matched))
            record_proof(result, previous, sequence, arrival, observed, parents)
            if result["first_complete"] is not None:
                break
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--controller", action="store_true", help="include pose sends and Controller events")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, controller=args.controller), indent=2))
