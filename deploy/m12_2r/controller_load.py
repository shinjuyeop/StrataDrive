"""Count real parent fanout, Front-before-Rear ACKs and Leaf command deliveries."""
from collections import defaultdict

from command_supply import distribution
from controller_releases import rows
from timing_contract import LEAVES


def zone_replacements(run, zone, slots):
    """Match each command to the most recently accepted parent at this Zone."""
    active = None
    received = accepted_after_mismatch = 0
    mismatches = set()
    for r in rows(run / "nx" / (zone + "-1.transport.csv")):
        if r["operation"] == "1" and r["event"] == "zone-result-enqueued" and r["decision"] == "1":
            active = (r["epoch"], int(r["original_source"]), int(r["inner_deadline"]))
        elif r["operation"] == "3" and r["event"] == "zone-received":
            slot = slots.get(int(r["payload_source"]))
            if slot is not None:
                received += 1
                if (not active or active[:2] != (r["epoch"], slot["root_ns"])
                        or int(r["original_source"]) != slot["root_ns"] or int(r["inner_deadline"]) > active[2]):
                    mismatches.add((r["epoch"],r["token"]))
        elif (r["operation"] == "3" and r["event"] == "zone-result-enqueued" and r["decision"] == "1"
              and (r["epoch"],r["token"]) in mismatches):
            accepted_after_mismatch += 1
    return dict(received=received, parent_mismatch=len(mismatches), accepted_with_mismatched_parent=accepted_after_mismatch)


def audit(run, parents, slots, leaf_accepts, feedback):
    transactions = {}
    deferred = set()
    for r in rows(run / "nx/central-1.transport.csv"):
        event = r["event"]
        if event == "vehicle-authorization-deferred" and int(r["original_source"]) in parents:
            deferred.add(int(r["original_source"]))
        op = r["operation"]
        if op not in ("1", "3") or r["peer"] not in ("0", "1"):
            continue
        root = int(r["original_source"])
        batch = int(r["payload_source"])
        if root not in parents or (op == "3" and batch not in slots):
            continue
        if event not in ("central-enqueued", "central-result-accepted", "central-result-rejected", "central-result-timeout"):
            continue
        key = (op, int(r["peer"]), root if op == "1" else batch)
        identity = (r["epoch"], r["token"], r["original_source"], r["inner_deadline"])
        at = int(r["ns"])
        if event == "central-enqueued":
            if key in transactions:
                raise ValueError(f"duplicate dispatch {key}")
            transactions[key] = [identity, at, None, None]
        else:
            tx = transactions[key]
            if tx[0] != identity or tx[2] is not None or at < tx[1]:
                raise ValueError(f"ACK identity/order {key}")
            tx[2:] = [at, event]

    delay = defaultdict(list)
    counts = {}
    for op, name, expected in [("1", "parent", parents), ("3", "commands", slots)]:
        for peer, zone in enumerate(("front", "rear")):
            transfers = [t for (kind, receiver, _), t in transactions.items() if (kind, receiver) == (op, peer)]
            accepted = [t for t in transfers if t[3] == "central-result-accepted"]
            counts[name + "/" + zone] = dict(expected=len(expected), sent=len(transfers), ack=len(accepted),
                                             rejected_or_timeout=sum(t[3] in ("central-result-rejected", "central-result-timeout") for t in transfers))
            delay[name + "/" + zone + "_ack"] = [ack-sent for _, sent, ack, _ in accepted]
    for batch in slots:
        rear = transactions.get(("3", 1, batch))
        if rear:
            front = transactions["3", 0, batch]
            if front[3] != "central-result-accepted" or rear[1] < front[2]:
                raise ValueError("Rear dispatched before validated Front result")
            delay["front_ack_to_rear_enqueue"].append(rear[1]-front[2])
    times = sorted(parents)
    return dict(issued=len(times), deferred=len(deferred), allocated_parents=len({s["root_ns"] for s in slots.values()}),
                issued_hz=(len(times)-1)*1e9/(times[-1]-times[0]) if len(times)>1 else None,
                by_zone=counts, zone_parent={z:zone_replacements(run,z,slots) for z in ("front","rear")},
                leaf_accepted={leaf:sum((leaf,b) in leaf_accepts for b in slots) for leaf in LEAVES},
                actual_batches=len(feedback), allocation_to_three_actual_wire_ms=distribution([t-b for b,t in feedback.items()]),
                delay_ms={k:distribution(v) for k,v in delay.items()})
