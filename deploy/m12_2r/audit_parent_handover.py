"""Replay partial CAN handovers against subsequent original Host arrivals.

Arrival is an opportunity to preview another proof. Only the physical trace
and the independent Active audit establish actual admission or authority.
"""
import argparse
import json
from pathlib import Path

from audit_active_plan import milliseconds, rows
from audit_integrated import frame, nx_wire, proof_bytes, records, require


def parents(packets, epoch):
    result = []
    for role in range(3):
        actual = frame(nx_wire(packets[role], int(role == 2), 7, 9), role, True)
        wire = nx_wire(packets[3 + role], int(role == 2), role + 2, 5)
        ep, _, _, _, op = wire.get("IQQQI")
        command = frame(wire, role, False)
        require(op == 0 and wire.get("B") == 1, "missing command context")
        parent_epoch, sequence, root, *_ = wire.get("IIQQdddB")
        require(epoch == ep == actual["epoch"] == command["epoch"] == parent_epoch and
                command["seq"] == actual["causal"] and sequence == command["causal"],
                "unmatched Actual, command or parent")
        result.append((sequence, root))
    return result


def successor_timing(receipt, arrival, observed, packets, entry):
    """Keep the Host wire arrival distinct from UE reading the same Actuals."""
    due = int(receipt["wall_release_ns"])
    timing = dict(frame=int(receipt["frame"]), successor_observed_ns=observed,
                  wire_after_due_ns=arrival - due)
    for stage in ("selected_pump", "stage_admission", "staged", "applied"):
        timing[stage + "_after_due_ns"] = int(receipt["wall_" + stage + "_ns"]) - due
    # UE journals changed packets only. An absent record proves neither loss nor rejection.
    if entry is None:
        return dict(timing, ingress_status="unrecorded")
    at, original, accepted = entry
    require(original == packets[:3] + [packets[-1]] and at >= arrival,
            "UE ingress disagrees with successor wire")
    return dict(timing, ingress_status="accepted" if accepted else "rejected",
                ingress_after_due_ns=at - due, wire_to_ingress_ns=at - arrival,
                ingress_before_selected_pump=at < int(receipt["wall_selected_pump_ns"]),
                ingress_before_stage_admission=at < int(receipt["wall_stage_admission_ns"]))


def audit(run, *, ingress=False):
    trial = run / "trial"
    binding = json.loads((trial / "result.json").read_text())["binding"]
    epoch = int(binding["application"])
    reserve = int(binding["wall_preview_reserve_ns"])
    mixed = {}
    receipts, timings = {}, []
    prior_cap = normal = 0
    for row in rows(trial / "trace.jsonl"):
        receipt = row["receipt"]
        actual = receipt["original_actual"]
        if actual["admitted_actual"]["normal"]:
            normal += 1
            native = actual["native"]
            packets = native["actual"] + native["commands"]
            ids = parents(packets, epoch)
            if len(set(ids)) > 1:
                observed = int(native["observed_ns"])
                require(observed not in mixed, "reused mixed proof")
                if ingress:
                    receipts[observed] = receipt
                mixed[observed] = (int(receipt["wall_release_ns"]), prior_cap, packets)
        prior_cap = min(int(receipt.get("clock_applied_cap_ns", 0)), int(receipt["wall_applied_ns"]) + 25_000_000)

    pending = []
    delays, margins = [], []
    unmatched = set(mixed)
    if mixed:
        if ingress:
            from release_windows import changed_ingress
            entries = changed_ingress(run / "engine-spool")
        for (kind, _), arrival, raw in records(trial / "native-wire.bin", binding):
            if kind != 4:
                continue
            observed, flags, packets, _ = proof_bytes(raw)
            if not flags[1]:
                pending.clear()
            elif observed in unmatched:
                due, cap, originals = mixed[observed]
                require(packets[:6] == originals, "different physical and wire proof")
                unmatched.remove(observed)
                pending.append((observed, due, cap))
            elif pending and len(set(parents(packets, epoch))) == 1:
                for prior, due, cap in pending:
                    if ingress:
                        timings.append(successor_timing(receipts[prior], arrival, observed,
                                                       packets, entries.get(observed)))
                    delays.append(arrival - due)
                    margins.append(cap - arrival)
                pending.clear()
            if not unmatched and not pending:
                break
    require(not unmatched, "missing original wire proof")
    return dict(normal_frames=normal, different_parent_frames=len(mixed),
                missing_successor=len(mixed) - len(delays),
                arrival_minus_due_ms=milliseconds(delays),
                within_window_and_cap=sum(d < 2_500_000 and m > 0 for d, m in zip(delays, margins)),
                preview_reserve_ns=reserve,
                full_window_fits=sum(d + m > 2_500_000 + reserve for d, m in zip(delays, margins)),
                fits_remaining_window=sum(d < 2_500_000 and m > reserve for d, m in zip(delays, margins)),
                minimum_prior_margin_ns=min(margins, default=None),
                **({"successor_timing": timings} if ingress else {}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--ingress", action="store_true",
                        help="match successor Actuals and permission to the UE ingress journal")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, ingress=args.ingress), indent=2))
