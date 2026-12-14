"""Compare recorded Central authority with wall planner wait limits and possible release grids."""
import argparse
from bisect import bisect_right
import csv
import json
from pathlib import Path

from audit_active_plan import AuthorityChanges, milliseconds, rows
from audit_integrated import require

MS = 1_000_000


def grid(approvals, start, end, origin, period, cost):
    """Use only approved scenes known by each slot. No new inputs or inferred successes."""
    times = sorted(approvals)
    first = start + (origin - start) % period
    prior_expiry = None
    examined = superseded = short = 0
    for slot in range(first, end, period):
        pos = bisect_right(times, slot)
        if not pos or pos == len(times):
            continue
        if prior_expiry is not None:
            examined += 1
            short += prior_expiry - slot < cost + 20 * MS
        if times[pos] < slot + cost:
            superseded += 1
            continue
        expiry = min(approvals[times[pos-1]], slot + 80 * MS)
        if expiry >= slot + cost + 10 * MS:
            prior_expiry = expiry
    return dict(period_ns=period, cost_ns=cost, comparisons=examined,
                handover_budget_short=short, superseded_during_calculation=superseded)


def central_requests(path, offers):
    requests = []
    selected = None
    with path.open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] == "carla-ai-plan":
                require(selected is None, "overlapping references")
                selected = int(row["value"]), int(row["deadline"])
            if row["event"] == "carla-ai-request":
                issued, expiry, logged = int(row["value"]), int(row["deadline"]), int(row["ns"])
                ref = offers.get(selected)
                require(ref and ref[5] <= issued <= logged < expiry <= ref[4] and
                        (not requests or logged > requests[-1][0]), "unmatched Central request")
                requests.append((logged, expiry))
                selected = None
    require(requests and selected is None, "incomplete Central request evidence")
    return requests


def imu_timing(path, plans):
    """Compare the selected IMU and the next recorded frame, without backdating either input."""
    frames = {}
    with path.open() as stream:
        for row in csv.DictReader(stream):
            event = row["event"]
            if event not in ("receipt", "push"):
                continue
            record = frames.setdefault(int(row["frame"]), {})
            require(event not in record, "duplicate pose timing event")
            record[event] = int(row["end_ns"])
            if event == "receipt":
                record["source"] = int(row["source_ns"])
    changes = AuthorityChanges()
    age, remaining, source, observed, after_read = [], [], [], [], []
    for row in plans:
        if changes.observe_slot(row) != "imu":
            continue
        frame, slot, imu = row["pose"][2], row["slot"], row["pose_sources_ns"][0]
        nxt = frames.get(frame + 1, {})
        require(frames.get(frame, {}).get("source") == imu and
                "push" in nxt and "receipt" in nxt and imu < nxt["source"] <= nxt["receipt"],
                "missing or mismatched adjacent IMU evidence")
        # Both events are necessary. Further localization work may still be pending.
        joined = max(nxt["receipt"], nxt["push"])
        age.append(slot - imu)
        remaining.append(imu + 19 * MS - row["classical_ready"])
        source.append(nxt["source"] - slot)
        observed.append(joined - slot)
        after_read.append(joined - row["received"])
    return dict(imu_age_at_slot_ms=milliseconds(age), wait_left_after_classical_ms=milliseconds(remaining),
                next_source_by_slot=sum(t <= 0 for t in source),
                next_both_by_slot=sum(t <= 0 for t in observed),
                next_both_by_read=sum(t <= 0 for t in after_read),
                next_source_minus_slot_ms=milliseconds(source),
                next_both_minus_slot_ms=milliseconds(observed),
                next_both_minus_read_ms=milliseconds(after_read))


def replay(run, *, pose_timing=False):
    plans = list(rows(run / "nx/live-plan.jsonl"))
    offers, approvals = {}, {}
    for row in plans:
        require(row.get("fixed_live_decision"), "expected fixed wall Learned decisions")
        ref = row.get("active_reference")
        if not ref or not row["active_offered"]:
            continue
        key = ref[6], ref[7]
        frame, _, accepted, at = row["native_metric_ack"]
        require(key not in offers and frame == row["scene"][2] and accepted and
                at <= ref[3] == row["slot"] and ref[9] == ref[8] + 200 * MS and
                approvals.setdefault(at, ref[9]) == ref[9], "unverified scene or offer")
        offers[key] = ref
    requests = central_requests(run / "nx/central-1.events.csv", offers)
    times = [r[0] for r in requests]
    prior, actual = [], []
    for row in plans:
        slot = row["slot"]
        if not (times[0] <= slot <= times[-1] and row.get("active_offered") and
                row.get("active_reference") and row["learned_status"] == 4 and not row.get("moving_timeout")):
            continue
        prior.append(row["prior_offer_expiry_ns"] - slot)
        actual.append(requests[bisect_right(times, slot)-1][1] - slot)
    result = dict(central_requests=len(requests), observed_approvals=len(approvals),
                timeout_offer_remaining_ms=milliseconds(prior),
                timeout_request_remaining_ms=milliseconds(actual),
                equal_expiries=sum(a == b for a, b in zip(prior, actual)),
                request_expires_earlier=sum(a > b for a, b in zip(prior, actual)),
                grid=[grid(approvals, times[0], times[-1], plans[0]["slot"], period, cost)
                      for period in (25 * MS, 10 * MS) for cost in (6 * MS, 9 * MS)])
    if pose_timing:
        result["imu_timing"] = imu_timing(run / "nx/pose-pipeline.csv", plans)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--pose-timing", action="store_true", help="require adjacent Plant and pose observations")
    args = parser.parse_args()
    print(json.dumps(replay(args.run, pose_timing=args.pose_timing), indent=2))
