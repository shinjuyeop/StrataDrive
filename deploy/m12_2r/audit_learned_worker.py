"""Attribute fixed-grid worker time to the first physically applied Classical plan."""
import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path

from audit_active_plan import audit, milliseconds, rows, wait_limits
from audit_integrated import require
from replay_learned_handover import completion_timing


def measure(row, late):
    """Use the original cutoff, even if the result first appeared in a later slot."""
    submitted = row.get("submitted_ns")
    timing = row.get("worker_timing")
    require(not (late and timing), "duplicate worker completion")
    if late:
        timing = late.get("worker_timing")
    if submitted is None:
        require(not timing and not late and not row["inference_wall_ns"] and
                row["learned_status"] != 10, "worker result without submission")
        if row.get("moving_timeout"):
            return dict(outcome="injected")
        return dict(outcome="skipped" if "skipped_submit_ns" in row else "not_submitted")

    cutoff = min(wait_limits(row).values())
    require("skipped_submit_ns" not in row and not row.get("moving_timeout") and
            row["classical_ready"] <= submitted <= row["release_return_ns"] and submitted < cutoff,
            "invalid worker submission")
    if timing is None:
        return dict(outcome="unmeasured")
    require(all(type(timing.get(k)) is int and timing[k] >= 0 for k in
                ("started_ns", "finished_ns", "cpu_ns", "voluntary_switches", "involuntary_switches")),
            "invalid worker counter")
    start, end, cpu = timing["started_ns"], timing["finished_ns"], timing["cpu_ns"]
    wall = late["wall_ns"] if late else row["inference_wall_ns"]
    require(submitted <= start <= end and 0 <= wall <= end-start, "invalid worker interval")
    if late:
        require(end-submitted == late["enqueue_to_finish_ns"], "discarded interval mismatch")
    else:
        require(end <= row["admission_ns"], "completion after admission")
    require(row["learned_status"] != 10 or end <= cutoff, "late worker accepted")
    if end <= cutoff:
        outcome = "finished_in_window"
    elif start >= cutoff:
        outcome = "late_start"
    elif cpu > cutoff-start:
        outcome = "cpu_exceeds_window"
    else:
        outcome = "elapsed_only_exceeds_window"
    return dict(outcome=outcome, discarded=bool(late), slot_to_submit_ns=submitted-row["slot"],
                queue_ns=start-submitted, remaining_ns=cutoff-start, elapsed_ns=end-start, cpu_ns=cpu,
                residual_ns=end-start-cpu, voluntary=timing["voluntary_switches"],
                involuntary=timing["involuntary_switches"])


def distribution(samples):
    measured = [s for s in samples if "cpu_ns" in s]
    return dict(total=len(samples), measured=len(measured),
                outcomes=dict(Counter(s["outcome"] for s in samples)),
                discarded=sum(s["discarded"] for s in measured),
                with_involuntary=sum(s["involuntary"] > 0 for s in measured),
                with_voluntary=sum(s["voluntary"] > 0 for s in measured),
                negative_residuals=sum(s["residual_ns"] < 0 for s in measured),
                **{k+"_ms": milliseconds([s[k+"_ns"] for s in measured])
                   for k in ("slot_to_submit", "queue", "remaining", "elapsed", "cpu", "residual")})


def worker_timing(plans, transitions, camera=()):
    # Also validates skipped jobs, late identities and native time order.
    completion_timing(plans)
    late = {}
    for row in plans:
        item = row.get("discarded_completion")
        if item:
            prior = plans[item["sequence"]-1]
            require("submitted_ns" in prior and prior["submitted_ns"] + item["enqueue_to_finish_ns"]
                    <= row["release_return_ns"], "discarded completion after collection")
            late[item["sequence"]] = item
    offers, submitted, accepted, timeouts, physical = {}, [], [], [], []
    last_end, last_sequence = 0, None
    starts, ends, during, outside = [], [], [], []
    for wire in camera:
        start, duration = wire["nx_begin_ns"], wire["rx_to_pair_ns"]
        require(duration > 0 and (not ends or start >= ends[-1]), "invalid NX camera interval")
        starts.append(start)
        ends.append(start+duration)
    for row in plans:
        seq = row["learned_sequence"]
        sample = measure(row, late.get(seq))
        if "submitted_ns" in row:
            require(row["submitted_ns"] >= last_end, "overlapping single-worker submissions")
            timing = late.get(seq, row).get("worker_timing")
            if timing:
                last_end, last_sequence = timing["finished_ns"], seq
                if starts:
                    # Group by start only. A slow job is more likely to cross
                    # a boundary even when camera processing has no effect.
                    pos = bisect_right(starts, timing["started_ns"])-1
                    sample["during_restore"] = pos >= 0 and timing["started_ns"] < ends[pos]
                    (during if sample["during_restore"] else outside).append(sample)
            submitted.append(sample)
        if row["learned_status"] == 10:
            accepted.append(sample)
        if row["learned_status"] == 4 and not row.get("moving_timeout"):
            if sample["outcome"] == "not_submitted" and last_end > row["release_return_ns"]:
                sample.update(outcome="prior_still_running", prior_sequence=last_sequence,
                              overlap_ns=last_end-row["release_return_ns"])
            timeouts.append(sample)
        ref = row.get("active_reference") if row.get("active_offered") else None
        if ref and ref[7] == 0:
            require(ref[6] not in offers, "duplicate Classical offer")
            offers[ref[6]] = (seq, sample)
    require(submitted, "missing worker submission evidence")
    for event in transitions:
        require(event["sequence"] in offers, "unmatched physical transition")
        seq, sample = offers[event["sequence"]]
        physical.append(dict(event, learned_sequence=seq, **sample))
    return dict(submitted=distribution(submitted), accepted=distribution(accepted),
                started_during_restore=distribution(during), started_outside_restore=distribution(outside),
                timeouts=distribution(timeouts),
                moving_timeouts=distribution([s for s in physical if s["cause"] == "timeout"]),
                moving_transitions=physical)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    run = parser.parse_args().run
    result = audit(run, transition_details=True)
    require(result["mode"] == "learned", "requires Learned authority")
    camera = json.loads((run / "trial/shadow-transport.json").read_text())
    evidence = worker_timing(list(rows(run / "nx/live-plan.jsonl")), result["moving_transitions"], camera)
    print(json.dumps(evidence, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
