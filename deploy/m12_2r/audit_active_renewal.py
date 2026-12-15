"""Measure the prior physical authority at each observed Active plan change.

Run with the matching operating profile first on PYTHONPATH. Use NX clocks
throughout. A successor request alone proves neither delivery nor application.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from audit_active_boundary import central_requests
from audit_active_plan import milliseconds
from audit_integrated import require
from audit_parent_handover import parents
from command_supply import receipts
from timing_contract import packet_limits


def transition(previous, successor):
    request = successor["request_ns"]
    require(request > previous["request_ns"] and successor["plan"] != previous["plan"],
            "not a successor plan")
    return dict(previous=previous, successor=successor["plan"], request_ns=request,
                plan_remaining_ns=previous["expires_ns"] - request,
                controller_remaining_ns=previous["deadline_ns"] - request,
                command_remaining_ns=previous["command_expiry_ns"] - request,
                physical_remaining_ns=previous["physical_expiry_ns"] - request)


def applied(receipt, roots, epoch):
    proof = receipt["original_actual"]["native"]
    packets = (*proof["actual"], *proof["commands"], *proof["release"], *proof["credit"], proof["permission"])
    identities = parents(packets, epoch)
    requests = [root for _, root in identities]
    if not any(t in roots for t in requests):  # startup or NormalStop
        return None
    require(all(t in roots for t in requests) and len({roots[t]["plan"] for t in requests}) == 1,
            "mixed physical plans")
    commands, limits, _, _ = packet_limits(packets)
    expiry = min(limits.values())
    require(expiry == int(receipt["original_nx_expiry"]), "physical expiry mismatch, check operating profile")
    require(len(commands) == len(requests) == 3 and
            all(c["root_nx"] == t and c["root_expiry_nx"] == roots[t]["deadline_ns"]
                and t <= c["command_nx"] < c["expiry_nx"] <= c["root_expiry_nx"]
                for t, c in zip(requests, commands)),
            "command or parent changed")
    # A single plan may have two Controller roots during a CAN handover.
    # Report both, retaining the latest request and the earliest deadline.
    return dict(roots[max(requests)], parents=identities, deadline_ns=min(roots[t]["deadline_ns"] for t in requests),
                frame=int(receipt["frame"]), physical_expiry_ns=expiry,
                command_expiry_ns=min(c["expiry_nx"] for c in commands),
                limiting=sorted(k for k, v in limits.items() if v == expiry))


def audit(run):
    integrated = json.loads((run / "integrated-audit.json").read_text())
    require(integrated["original_packet_comparison"] == integrated["physics"]["journal"] == "PASS",
            "original packet comparison and physical journal required")
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    roots = central_requests(run, binding)
    previous = None
    changes, protections, partial = [], [], []
    active = 0
    counts = Counter()
    for receipt in receipts(run, binding):
        state = receipt["original_actual"]["admitted_actual"]
        if previous and state["protection"]:
            successor = next((r for t, r in roots.items()
                              if t > previous["request_ns"] and r["plan"] != previous["plan"]), None)
            protections.append(dict(frame=int(receipt["frame"]), previous=previous,
                                    first_new_request=transition(previous, successor) if successor else None))
        current = applied(receipt, roots, int(binding["application"])) if state["normal"] else None
        if current:
            active += 1
            if len(set(current["parents"])) > 1:
                partial.append(current)
            counts[tuple(current["limiting"])] += 1
            if previous and previous["plan"] != current["plan"]:
                changes.append(transition(previous, current))
        previous = current
    require(changes, "no consecutive Active plan changes")
    values = [v["physical_remaining_ns"] for v in changes]
    return dict(active_frames=active, changes=len(values), at_or_after_expiry=sum(v <= 0 for v in values),
                request_before_prior_physical_expiry_ms=dict(milliseconds(values), min=min(values)/1e6),
                tightest=min(changes, key=lambda v: v["physical_remaining_ns"]),
                limiting_by_frame=[dict(limits=k, frames=v) for k, v in counts.most_common()],
                different_parent_frames=partial, protection_boundaries=protections)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(audit(parser.parse_args().run), indent=2))
