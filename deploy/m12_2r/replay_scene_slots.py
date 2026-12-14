"""Compare release grids using original NX approvals from offered Active references."""
import argparse
from bisect import bisect_right
import json
from pathlib import Path

from audit_active_plan import rows
from audit_integrated import require


def replay(approvals, origin, period):
    """Use only approvals already known at each slot. No extrapolation at the end."""
    ordered = sorted(approvals)
    require(len(ordered) >= 2, "need two different approvals")
    start = ordered[0] + (origin - ordered[0]) % period
    margins = []
    for slot in range(start, ordered[-1], period):
        latest = ordered[bisect_right(ordered, slot) - 1]
        margins.append(approvals[latest] - slot - period)
    require(margins, "no releases")
    return dict(slots=len(margins), expired_by_next=sum(x <= 0 for x in margins),
                minimum_remaining_ns=min(margins))


def compare(run):
    approvals = {}
    for row in rows(run / "nx/live-plan.jsonl"):
        ref = row["active_reference"]
        if not ref or not row["active_offered"]:
            continue
        frame, _, admitted, at = row["native_metric_ack"]
        require(admitted and frame == row["scene"][2] and at <= ref[3] and
                ref[9] == ref[8] + 200_000_000 and approvals.setdefault(at, ref[9]) == ref[9],
                "inconsistent original scene")
        origin = row["force_observation_slot"]
    require(approvals, "no offered scenes")
    return {str(period): [dict(offset_ms=offset, **replay(approvals, origin + offset * 1_000_000,
                                                        period * 1_000_000))
                          for offset in range(0, 25, 5)] for period in (50, 25)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(compare(parser.parse_args().run), indent=2))
