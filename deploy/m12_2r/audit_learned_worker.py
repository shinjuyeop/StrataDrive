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
    result = dict(outcome=outcome, discarded=bool(late), slot_to_submit_ns=submitted-row["slot"],
                  queue_ns=start-submitted, remaining_ns=cutoff-start, elapsed_ns=end-start, cpu_ns=cpu,
                  residual_ns=end-start-cpu, voluntary=timing["voluntary_switches"],
                  involuntary=timing["involuntary_switches"])
    if "runqueue_ns" in timing:
        wait = timing["runqueue_ns"]
        require(type(wait) is int and wait >= 0, "invalid scheduler delay")
        result.update(runqueue_ns=wait, unaccounted_ns=end-start-cpu-wait)
    return result


def distribution(samples):
    measured = [s for s in samples if "cpu_ns" in s]
    return dict(total=len(samples), measured=len(measured),
                outcomes=dict(Counter(s["outcome"] for s in samples)),
                discarded=sum(s["discarded"] for s in measured),
                with_involuntary=sum(s["involuntary"] > 0 for s in measured),
                with_voluntary=sum(s["voluntary"] > 0 for s in measured),
                negative_residuals=sum(s["residual_ns"] < 0 for s in measured),
                runqueue_ms=milliseconds([s["runqueue_ns"] for s in measured if "runqueue_ns" in s]),
                unaccounted_ms=milliseconds([s["unaccounted_ns"] for s in measured if "runqueue_ns" in s]),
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


def preparation_timing(row):
    """Partition reader time without treating time blocked on a pipe as runnable delay."""
    trace = row["preparation_timing"]
    require(isinstance(trace, dict) and isinstance(trace.get("samples"), dict), "missing reader samples")
    samples = trace["samples"]
    stages = ["begin", "sampled", "joined", "lookup"]
    source = "pair"
    if "pair_input_frame" not in row:
        stages.extend(("lock", "locked"))
        source = "cached" if row.get("latest_loc_frame") else "empty"
        if "plan_sent" in samples:
            stages.extend(("plan_sent", "plan_read"))
            source = "native"
        elif "pose_read" in samples:
            stages.append("pose_read")
            source = "pose"
        elif "prefetched" in samples:
            stages.append("prefetched")
            source = "prefetched"
        elif "reused" in samples:
            # The optional S01 reader explicitly stamps the cached path.
            require(source == "cached", "reused lookup without a localization frame")
            stages.append("reused")
    stages.extend(("snapshot", "fixed", "projected", "serialized", "end"))
    require(set(samples) == set(stages), "inconsistent reader stages")
    require(all(isinstance(v, (list, tuple)) and len(v) == 2 and
                all(type(t) is int and t >= 0 for t in v) for v in samples.values()),
            "invalid reader counter")
    require(row["received"] <= samples["begin"][0] and samples["end"][0] <= row["native_submit_ns"],
            "reader outside submission interval")
    wall, cpu = {}, {}
    for left, right in zip(stages, stages[1:]):
        elapsed, used = (b-a for a, b in zip(samples[left], samples[right]))
        require(elapsed >= 0 and used >= 0, "reversed reader samples")
        wall[right], cpu[right] = elapsed, used
    result = dict(source=source, elapsed_ns=wall, cpu_ns=cpu,
                  outside_samples_ns=row["native_submit_ns"]-row["received"]-sum(wall.values()))
    if "runqueue_ns" in trace:
        wait = trace["runqueue_ns"]
        require(type(wait) is int and wait >= 0, "invalid reader scheduler delay")
        result.update(runqueue_ns=wait, residual_ns=sum(wall.values())-sum(cpu.values())-wait)
    return result


def reader_distribution(paths):
    readers = [p["reader"] for p in paths if "reader" in p]
    require(not readers or len(readers) == len(paths), "partial reader timing")
    stages = sorted({key for r in readers for key in r["elapsed_ns"]})
    sources = Counter(r["source"] for r in readers)

    def by_stage(counter):
        return {key: milliseconds([r[counter][key] for r in readers if key in r[counter]])
                for key in stages}

    return dict(measured=len(readers), sources=dict(sources),
                by_source_ms={key: milliseconds([p["receive_to_native_ns"] for p in paths
                                                 if p["reader"]["source"] == key]) for key in sources},
                runqueue_ms=milliseconds([r["runqueue_ns"] for r in readers if "runqueue_ns" in r]),
                residual_ms=milliseconds([r["residual_ns"] for r in readers if "residual_ns" in r]),
                stages_ms=by_stage("elapsed_ns"), stage_cpu_ms=by_stage("cpu_ns"),
                slowest=max(paths, key=lambda p: p["receive_to_native_ns"]) if readers else None)


def release_path(plans):
    """Separate Central release timing from the two actual NX reader timestamps."""
    samples = []
    deferred = []
    previous = None
    for row in plans:
        if "tap_release_ns" not in row:
            require("pose_deferral" not in row, "pose deferral without release")
            continue
        slot, provider = row["slot"], row["provider"]
        got, taken = row["tap_release_ns"]
        require(slot <= provider <= got <= taken <= row["received"] <= row["native_submit_ns"],
                "invalid tap release order")
        samples.append((provider-slot, got-provider, taken-got, row["received"]-taken,
                        row["native_submit_ns"]-slot))
        if "pose_deferral" in row:
            item = row["pose_deferral"]
            due, start = item["expected_slot_ns"], item["start_ns"]
            require(previous is not None and previous + 10_000_000 == due == slot and
                    due <= start < due + 10_000_000 and start <= taken and item["frame"] > 0 and
                    (not row.get("pose") or row["pose"][2] == item["frame"]),
                    "invalid deferred pose window")
            deferred.append(taken-start)
        previous = slot
    if not samples:
        return {}
    require(len(samples) == len(plans), "partial tap release timing")
    names = ("provider", "to_inbox", "to_planner", "before_preparation", "slot_to_native")
    return dict(tap_release_ms={k: milliseconds(v) for k, v in zip(names, zip(*samples))},
                deferred_pose_ms=milliseconds(deferred))


def submission_path(plans, transitions, camera):
    """Match input preparation against NX Metric intervals on the same monotonic clock."""
    ends = [wire["nx_metric_end_ns"] for wire in camera]
    receipts = {wire["frame"]: (wire["source_ns"], at) for wire, at in zip(camera, ends)}
    require(len(receipts) == len(ends) and all(wire["nx_metric_ns"] > 0 for wire in camera)
            and all(a <= b["nx_metric_end_ns"]-b["nx_metric_ns"] for a, b in zip(ends, camera[1:])),
            "unordered Metric evidence")
    overlap, reused, offsets = [], [], {}
    for index, row in enumerate(plans, 1):
        slot, receive, write = row["slot"], row["received"], row["native_submit_ns"]
        require(row["learned_sequence"] == index and slot <= receive <= write <= row["classical_ready"],
                "invalid native submission order")
        i = bisect_right(ends, receive)
        pair = camera[i] if i < len(ends) and ends[i]-camera[i]["nx_metric_ns"] <= write else None
        path = dict(learned_sequence=row["learned_sequence"], status=row["learned_status"],
                    slot_to_receive_ns=receive-slot, receive_to_native_ns=write-receive,
                    native_to_classical_ns=row["classical_ready"]-write,
                    metric_overlap=pair["frame"] if pair else None)
        offsets[row["learned_sequence"]] = path
        if "preparation_timing" in row:
            path["reader"] = preparation_timing(row)
        if pair:
            overlap.append(path)
        if "pair_input_frame" in row:
            frame, ack = row["pair_input_frame"], row["native_metric_ack"]
            selected = frame
            if "grid_successor" in row:
                require(row["grid_successor"] == frame and row.get("pose") and
                        row["pose"][2] == frame - 1 and not row.get("pose_deferral"),
                        "invalid ordered PAIR input")
                selected = frame - 1
            require(pair and ack and len(ack) == 4 and ack[2] is True and ack[3] <= slot and
                    receipts.get(ack[0]) == (ack[1], ack[3]) and
                    row.get("raw_scene") and row["raw_scene"][2:] == ack[:2] and ack[0] < pair["frame"] and
                    ack[1] < pair["source_ns"] and
                    row.get("original_pose") and row["latest_loc_frame"] == frame and
                    row["original_pose"][2] == selected,
                    "invalid overlapping Metric input")
            if row["active_offered"]:
                require(row.get("pose") and row["pose"][2] == selected and row.get("scene") and
                        row["scene"][2] == ack[0] and row.get("dispatch_check") and
                        row["dispatch_check"][1] == ack, "unverified overlapping Metric dispatch")
            reused.append(path)
    for event in transitions:
        seq = event["learned_sequence"]
        event["preparation"] = offsets[seq]
        # The first physically observed fallback can already be in recovery.
        # Record the preceding interruption only across consecutive slots.
        if event["cause"] == "recovery":
            while seq > 1 and plans[seq-1]["learned_status"] == 10:
                if plans[seq-1]["slot"]-plans[seq-2]["slot"] != 10_000_000:
                    break
                seq -= 1
            if plans[seq-1]["learned_status"] not in (10, 11):
                event["preceding_interruption"] = offsets[seq]
    # Observation-only and post-stop slots do not submit to the worker.
    submitted = [offsets[r["learned_sequence"]] for r in plans if r.get("submitted_ns") is not None]
    return dict(**release_path(plans), metric_overlap=len(overlap), pair_inputs=len(reused), reader=reader_distribution(offsets.values()),
                submitted_reader=reader_distribution(submitted),
                receive_to_native_ms=milliseconds([x["receive_to_native_ns"] for x in offsets.values()]),
                overlap_receive_to_native_ms=milliseconds([x["receive_to_native_ns"] for x in overlap]),
                pair_receive_to_native_ms=milliseconds([x["receive_to_native_ns"] for x in reused]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    run = parser.parse_args().run
    result = audit(run, transition_details=True)
    require(result["mode"] == "learned", "requires Learned authority")
    camera = json.loads((run / "trial/shadow-transport.json").read_text())
    plans = list(rows(run / "nx/live-plan.jsonl"))
    evidence = worker_timing(plans, result["moving_transitions"], camera)
    evidence["submission"] = submission_path(plans, evidence["moving_transitions"], camera)
    print(json.dumps(evidence, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
