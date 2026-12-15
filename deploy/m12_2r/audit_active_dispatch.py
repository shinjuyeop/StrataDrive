"""Trace Active requests through the allocator and ordered Zone/Leaf delivery.

Only NX monotonic timestamps are compared. The optional physical join
counts complete command sets on the audited Host receipts separately.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from audit_active_boundary import central_requests, command_parent
from audit_active_plan import milliseconds, rows as json_rows
from audit_integrated import frame, nx_wire, require
from controller_releases import period_ns, rows
from timing_contract import LEAVES, MS


def zone_receipts(nx, epoch):
    """Follow the two transport tokens independently. The Rear send needs a Front result."""
    pending, front_acks = {}, {}
    for row in rows(nx / "central-1.transport.csv"):
        if row["operation"] != "3" or row["decision"] != "1" or int(row["epoch"]) != epoch:
            continue
        peer, token, stamp = int(row["peer"]), int(row["token"]), int(row["payload_source"])
        key = peer, stamp
        identity = token, int(row["original_source"]), int(row["inner_deadline"]), int(row["sent"])
        if row["event"] == "central-enqueued":
            require(key not in pending and peer in (0, 1), "duplicate or invalid Zone send")
            if peer == 1:
                require(stamp in front_acks and front_acks[stamp] <= identity[3], "Rear before Front result")
            pending[key] = identity
        elif row["event"] == "central-result-accepted" and peer == 0:
            require(stamp not in front_acks and pending.get(key) == identity, "unmatched Front result")
            front_acks[stamp] = int(row["ns"])
    zones = {}
    for peer, owner in enumerate(("front-1", "rear-1")):
        for row in rows(nx / (owner + ".transport.csv")):
            if row["event"] != "zone-received" or row["operation"] != "3" or int(row["epoch"]) != epoch:
                continue
            stamp, at = int(row["payload_source"]), int(row["ns"])
            key = peer, stamp
            identity = tuple(int(row[k]) for k in ("token", "original_source", "inner_deadline", "sent"))
            require(key not in zones and pending.get(key) == identity and identity[3] <= at,
                    "duplicate or unmatched Zone receipt")
            if peer == 0 and stamp in front_acks:
                require(at <= front_acks[stamp], "Front result before receipt")
            zones[key] = (at, identity[1], identity[0], identity[2])
    return zones


def can_defer_repeat(row):
    """Same slot, original coverage and single prior release as defer_active_repeat."""
    return (0 < row["previous_ns"] and 0 < row["slot_ns"] - row["previous_ns"] <= 10*MS and
            row["slot_ns"] <= row["at_ns"] < row["controller_ns"] and
            row["controller_ns"] + 4_500_000 < row["slot_ns"] + 10*MS and
            row["slot_ns"] + 20*MS < row["held_ns"] <= row["root_end_ns"])


def allocation_path(nx, counters):
    """Pair the existing readiness trace with its wheel and next Front send."""
    stream = rows(nx / "central-1.transport.csv")
    pending = []
    authorized = None
    previous = None
    for row in stream:
        if row["event"] == "allocation-readiness":
            wheel = next(stream, None)
            require(wheel and wheel["event"] == "allocation-wheel" and
                    all(row[k] == wheel[k] for k in ("ns", "epoch", "peer", "decision", "sent", "source")),
                    "unpaired allocation readiness")
            pending.append(dict(at_ns=int(row["ns"]), epoch=int(row["epoch"]), reason=int(row["decision"]),
                                due_ns=int(row["source"]),
                                slot_ns=int(row["sent"]), grant_source_ns=int(row["original_source"]),
                                grant_end_ns=int(row["inner_deadline"]), grant=int(row["peer"]),
                                held_ns=int(row["deadline"]), previous_ns=int(row["payload_source"]),
                                controller_ns=int(wheel["inner_deadline"]), wheel_ns=int(wheel["original_source"]),
                                root_end_ns=int(wheel["payload_source"])))
            if pending[-1]["reason"] in (9, 10):
                r = pending[-1]
                counters["reservation_observations"] += 1
                require(previous and authorized == (r["epoch"], previous["root_ns"]) and
                        previous["epoch"] == r["epoch"] and
                        r["previous_ns"] == previous["command_ns"] and
                        r["held_ns"] == previous["expiry_ns"] and
                        r["slot_ns"] <= r["at_ns"] < r["slot_ns"] + 10*MS and
                        r["due_ns"] <= r["grant_source_ns"] <= r["at_ns"] and
                        r["grant_end_ns"] > r["slot_ns"] + 18*MS and
                        r["controller_ns"] + 4_500_000 < r["slot_ns"] + 10*MS,
                        "reservation lost original root or slot")
                if r["reason"] == 9:
                    require(r["root_end_ns"] == r["held_ns"] and
                            0 <= r["slot_ns"] - r["previous_ns"] < 20*MS and
                            r["at_ns"] <= r["controller_ns"] and
                            r["at_ns"] + 10*MS < r["held_ns"] <= r["slot_ns"] + 20*MS,
                            "invalid final-step reservation")
                else:
                    require(can_defer_repeat(r), "invalid deferred duplicate")
                    counters["repeat_deferral_observations"] += 1
                r["prior_root_ns"] = previous["root_ns"]
        if row["event"] != "central-enqueued" or row["peer"] != "0" or row["decision"] != "1":
            continue
        if row["operation"] == "1":
            authorized = int(row["epoch"]), int(row["original_source"])
        if row["operation"] != "3":
            continue
        previous = dict(epoch=int(row["epoch"]), root_ns=int(row["original_source"]), command_ns=int(row["payload_source"]),
                        expiry_ns=int(row["inner_deadline"]), front_token=int(row["token"]))
        yield previous, pending
        pending = []
    if any(change["reason"] in (9, 10) for change in pending):
        counters["undispatched_reservation"] += 1


def physical_batches(run, binding, roots, reserved):
    """Count at most one admission per reserved batch, with all three parents."""
    integrated = json.loads((run / "integrated-audit.json").read_text())
    require(integrated["physics"]["journal"] == integrated["original_packet_comparison"] == "PASS",
            "physical journal or original packet comparison missing")
    epoch = int(binding["application"])
    applied = {}
    for row in json_rows(run / "trial/trace.jsonl"):
        receipt = row["receipt"]
        original = receipt["original_actual"]
        if not original["admitted_actual"]["normal"]:
            continue
        raw = original["native"]["commands"]
        require(len(raw) == 3 and receipt["run"] == binding["run"], "missing physical commands or wrong run")
        # NormalStop has different parents. Restrict the join by command
        # source before looking up a VehicleRequest in the Active ledger.
        stamps = []
        for i, packet in enumerate(raw):
            data = nx_wire(packet, int(i == 2), i + 2, 5)
            data.get("IQQQI")
            stamps.append(frame(data, i, False)["source"])
            if stamps[0] not in reserved or stamps[0] in applied:
                break
        if len(stamps) != 3 or len(set(stamps)) != 1:
            continue
        stamp = stamps[0]
        parents = [command_parent(packet, i, epoch, roots) for i, packet in enumerate(raw)]
        require(all(p["request_ns"] == reserved[stamp]["root_ns"] for p in parents)
                and not receipt["wall_authority_expired_during_physics"], "invalid reserved command")
        applied[stamp] = int(receipt["frame"])
    return applied


def allocation_coverage(roots, seen, repeats):
    """Count parent requests separately from distinct (sequence, model) plans."""
    require(seen <= roots.keys(), "unknown allocated request")
    used_plans = {roots[root]["plan"] for root in seen}
    requested = {info["plan"] for info in roots.values()}
    missing = roots.keys() - seen
    return dict(requests_without_batch=len(missing),
                requests_without_batch_but_plan_used=sum(roots[r]["plan"] in used_plans for r in missing),
                requested_references=len(requested), references_without_batch=len(requested - used_plans),
                repeat_parent_age_ms=milliseconds([age for age, _ in repeats]),
                min_repeat_remaining_ms=min((remaining/MS for _, remaining in repeats), default=None))


def audit(run, details=None, physical=False):
    nx = run / "nx"
    require(period_ns(run) == 10*MS, "100 Hz Active only")
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    roots = central_requests(run, binding)
    epoch = int(binding["application"])
    zones = zone_receipts(nx, epoch)
    leaves = {}
    for role, leaf in enumerate(LEAVES, 2):
        for row in rows(nx / (leaf + ".leaf-events.csv")):
            if row["event"] == "valid-input" and row["detail"] == "1" and int(row["epoch"]) == epoch:
                key = leaf, int(row["source"])
                require(key not in leaves and int(row["owner"]) == role, "duplicate or wrong Leaf command")
                leaves[key] = int(row["ns"]), int(row["deadline"])

    metrics, counts = defaultdict(list), Counter()
    reserved_batches = {}
    seen = set()
    repeats = []
    for batch, changes in allocation_path(nx, counts):
        root, command = batch["root_ns"], batch["command_ns"]
        if root not in roots:
            continue
        require(changes and changes[-1]["reason"] == 0, "missing allocation approval")
        ready = changes[-1]
        require(batch["epoch"] == ready["epoch"] == epoch and
                ready["due_ns"] <= ready["grant_source_ns"] <= ready["at_ns"] <= command and
                ready["slot_ns"] <= ready["at_ns"] and ready["grant_end_ns"] > ready["slot_ns"] + 18*MS and
                root <= command < batch["expiry_ns"] <= min(roots[root]["deadline_ns"], ready["grant_end_ns"]),
                "allocation grant or parent order")
        counts["active_batches"] += 1
        reserved = next((r for r in changes if r["reason"] in (9, 10)), None)
        if reserved:
            require(reserved["epoch"] == epoch and reserved["prior_root_ns"] in roots and
                    reserved["due_ns"] == ready["due_ns"], "reservation carried into unrelated allocation")
            require(command not in reserved_batches, "repeated reservation delivery")
            reserved_batches[command] = batch
            counts["reserved_jobs"] += 1
            if reserved["reason"] == 10:
                require(reserved["root_end_ns"] == roots[reserved["prior_root_ns"]]["deadline_ns"],
                        "deferred duplicate lost prior authority")
                counts["deferred_repeat_jobs"] += 1
                counts["deferred_repeat_replaced"] += root > reserved["at_ns"]
            counts["reserved_new_root"] += root > reserved["at_ns"]
            counts["reserved_new_plan"] += roots[root]["plan"] != roots[reserved["prior_root_ns"]]["plan"]
            counts["reserved_extended"] += batch["expiry_ns"] > reserved["held_ns"]
            counts["reserved_before_next_slot"] += command < reserved["slot_ns"] + 10*MS
        first = root not in seen
        if first:
            seen.add(root)
            metrics["request_to_first_command"].append(command-root)
            if reserved:
                metrics["reserved_request_to_first_command"].append(command-root)
                metrics["reserved_prior_margin"].append(reserved["held_ns"]-command)
        else:
            counts["repeat_batches"] += 1
            repeats.append((command-root, batch["expiry_ns"]-command))
        pair = [zones.get((peer, command)) for peer in (0, 1)]
        inputs = [leaves.get((leaf, command)) for leaf in LEAVES]
        valid = [item[0] if item else None for item in inputs]
        if None in pair or None in valid:
            counts["unconfirmed_batches"] += 1
        else:
            front, rear = pair
            require(front[1] == rear[1] == root and front[2] == batch["front_token"] and
                    front[3] == rear[3] == batch["expiry_ns"] and
                    all(item[1] == batch["expiry_ns"] for item in inputs) and
                    command <= front[0] <= rear[0] <= valid[2] and front[0] <= min(valid[:2]),
                    "unexpected Zone/Leaf lineage")
            counts["confirmed_batches"] += 1
            metrics["command_to_front"].append(front[0]-command)
            metrics["front_to_rear"].append(rear[0]-front[0])
            metrics["rear_to_last_leaf"].append(max(valid)-rear[0])
            metrics["command_to_three_leaves"].append(max(valid)-command)
            if first:
                metrics["request_to_three_leaves"].append(max(valid)-root)
                if reserved:
                    metrics["reserved_request_to_three_leaves"].append(max(valid)-root)
                    metrics["reserved_margin_at_leaves"].append(reserved["held_ns"]-max(valid))
        if details:
            details.write(json.dumps(dict(**batch, plan=roots[root]["plan"], first=first, zones=pair,
                                          leaf_valid_ns=valid, readiness=changes)) + "\n")
    require(seen, "no Active requests joined to batches")
    result = dict(counts=dict(counts, requests=len(roots), allocated_requests=len(seen)),
                  allocation_coverage=allocation_coverage(roots, seen, repeats),
                  latency_ms={name: dict(milliseconds(data), min=min(data)/MS) for name, data in metrics.items()})
    if physical:
        applied = physical_batches(run, binding, roots, reserved_batches)
        result["counts"]["reserved_physically_applied"] = len(applied)
        result["reserved_frame_by_command_ns"] = applied
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--details", type=Path)
    parser.add_argument("--physical", action="store_true", help="join sealed receipts after integrated audit")
    args = parser.parse_args()
    if args.details:
        with args.details.open("x") as out:
            report = audit(args.run, out, args.physical)
    else:
        report = audit(args.run, physical=args.physical)
    print(json.dumps(report, indent=2))
