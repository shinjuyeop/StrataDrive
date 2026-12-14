"""Compare recorded Central authority with wall planner wait limits and possible release grids."""
import argparse
from bisect import bisect_left, bisect_right
import csv
import json
from pathlib import Path

from audit_active_plan import AuthorityChanges, milliseconds, rows, wait_limits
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
    later = dict(receipt=0, push=0, simultaneous=0)
    by_classical = by_cutoff = 0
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
        last = "simultaneous" if nxt["receipt"] == nxt["push"] else max(
            ("receipt", "push"), key=nxt.get)
        later[last] += 1
        by_classical += joined <= row["classical_ready"]
        by_cutoff += joined <= imu + 19 * MS
        age.append(slot - imu)
        remaining.append(imu + 19 * MS - row["classical_ready"])
        source.append(nxt["source"] - slot)
        observed.append(joined - slot)
        after_read.append(joined - row["received"])
    return dict(imu_age_at_slot_ms=milliseconds(age), wait_left_after_classical_ms=milliseconds(remaining),
                next_source_by_slot=sum(t <= 0 for t in source),
                next_both_by_slot=sum(t <= 0 for t in observed),
                next_both_by_read=sum(t <= 0 for t in after_read),
                next_last_event=later, next_both_by_classical_ready=by_classical,
                next_both_by_selected_imu_cutoff=by_cutoff,
                next_source_minus_slot_ms=milliseconds(source),
                next_both_minus_slot_ms=milliseconds(observed),
                next_both_minus_read_ms=milliseconds(after_read))


def controller_timing(frames, selections, plans):
    """Join by original request time, never by a delayed log timestamp.

    A snapshot is an observed native PLAN return, not a backdated LOC finish.
    Only a matching Central pose event proves which frame the request used.
    """
    changes = AuthorityChanges()
    clock = [e["request_ns"] for e in selections]
    first_request = {}
    for choice in selections:
        first_request.setdefault((choice["plan"], choice["model"]), choice["request_ns"])
    samples = []
    for row in plans:
        if changes.observe_slot(row) != "imu":
            continue
        n, slot = row["pose"][2]+1, row["slot"]
        f = frames.get(n, {})
        require("receipt" in f and "push" in f and
                row["pose_sources_ns"][0] < f["receipt"]["source_ns"] <= f["receipt"]["end_ns"],
                "missing adjacent physical input")
        times = {k: f[k]["end_ns"]-slot for k in ("receipt", "push", "first_snapshot", "sent") if k in f}
        if "rx" in f:
            times["rx"] = f["rx"]-slot
        require(row.get("dispatch_ns") and slot <= row["native_decision"] <= row["dispatch_ns"],
                "missing or premature timeout dispatch")
        sequence, model = row["active_reference"][6:8]
        root = first_request.get((sequence, model))
        require(model == 0 and (root is None or row["native_decision"] <= root),
                "timeout did not export a causal Classical plan")
        sample = dict(slot_ns=slot, next_frame=n, offsets_ns=times, timeout_sequence=sequence,
                      decision_ns=row["native_decision"]-slot, dispatch_ns=row["dispatch_ns"]-slot,
                      timeout_request_ns=None if root is None else root-slot)
        j = bisect_left(clock, slot)
        if j < len(clock) and clock[j] < slot+10*MS:
            choice = selections[j]
            sample.update(selection_ns=choice["selected_ns"]-slot, request_ns=clock[j]-slot,
                          selected_frame=choice["frame"], selected_plan=[choice["plan"], choice["model"]])
        samples.append(sample)

    paired = [s for s in samples if "selection_ns" in s]
    issued = [s["timeout_request_ns"] for s in samples if s["timeout_request_ns"] is not None]
    return dict(total=len(samples), with_selection=len(paired),
                slot_to_timeout_request_ms=milliseconds(issued),
                next_pose_selected=sum(s["selected_frame"] == s["next_frame"] for s in paired),
                next_snapshot_by_selection=sum("first_snapshot" in s["offsets_ns"] and
                                               s["offsets_ns"]["first_snapshot"] <= s["selection_ns"]
                                               for s in paired),
                selection_before_decision=sum(s["selection_ns"] < s["decision_ns"] for s in paired),
                slot_to_selection_ms=milliseconds([s["selection_ns"] for s in paired]),
                slot_to_decision_ms=milliseconds([s["decision_ns"] for s in paired]),
                slot_to_dispatch_ms=milliseconds([s["dispatch_ns"] for s in paired]), samples=samples)


def completion_timing(plans):
    """Match discarded work to its original release, without granting it authority."""
    changes = AuthorityChanges()
    originals, discarded, limited, skipped, closed = {}, {}, [], [], []
    for row in plans:
        seq = row.get("learned_sequence")
        require(seq == len(originals)+1 and row["slot"] <= row["classical_ready"] <=
                row["release_return_ns"] <= row["native_decision"], "invalid native release evidence")
        if changes.observe_slot(row) == "imu":
            limited.append(row)
        if "skipped_submit_ns" in row:
            at = row["skipped_submit_ns"]
            limits = wait_limits(row)
            cutoff = min(limits.values())
            require(row["classical_ready"] <= at <= row["release_return_ns"] <= row["admission_ns"]
                    and at >= cutoff and row["learned_status"] in (3, 4) and
                    not row["inference_wall_ns"] and not row.get("moving_timeout") and
                    not row.get("learned_raw"), "unjustified inference skip")
            ref = row.get("active_reference") if row.get("active_offered") else None
            require(not ref or ref[7] == 0, "skipped inference exported a Learned plan")
            skipped.append(dict(sequence=seq, slot_ns=row["slot"], late_by_ns=at-cutoff,
                                classical_offer=ref[6] if ref else None,
                                limits=[k for k, v in limits.items() if v == cutoff]))
        late = row.get("discarded_completion")
        if late is not None:
            key = late["sequence"]
            prior = originals.get(key)
            require(prior and key not in discarded and prior["learned_status"] in (3, 4) and
                    "skipped_submit_ns" not in prior and not prior.get("moving_timeout") and
                    not prior["inference_wall_ns"] and
                    0 <= late["wall_ns"] <= late["enqueue_to_finish_ns"] and
                    prior["classical_ready"] + late["enqueue_to_finish_ns"] <= row["release_return_ns"],
                    "unmatched or inconsistent discarded completion")
            discarded[key] = late
            # Classical readiness is a lower bound on tensor submission.
            # Count only work proven to have started after the window closed.
            limits = wait_limits(prior)
            cutoff = min(limits.values())
            if prior["classical_ready"] >= cutoff:
                earliest_finish = prior["classical_ready"] + late["enqueue_to_finish_ns"]
                closed.append(dict(sequence=key, slot_ns=prior["slot"], inference_ns=late["wall_ns"],
                                   limits=[k for k, v in limits.items() if v == cutoff],
                                   reaches_next_slot=earliest_finish >= prior["slot"]+10*MS))
        originals[seq] = row

    samples = []
    for row in limited:
        seq = row["learned_sequence"]
        late = discarded.get(seq)
        wall = late["wall_ns"] if late else row["inference_wall_ns"]
        # The worker can start only after Classical preparation. Even if
        # enqueued immediately, a call longer than this cannot meet the cutoff.
        remaining = row["pose_sources_ns"][0] + 19*MS - row["classical_ready"]
        samples.append(dict(slot_ns=row["slot"], learned_sequence=seq,
                            timeout_sequence=row["active_reference"][6], remaining_ns=remaining,
                            inference_ns=wall or None, discarded=late, skipped="skipped_submit_ns" in row))
    known = [s for s in samples if s["inference_ns"] is not None]
    return dict(discarded_total=len(discarded), discarded_after_closed_window=closed,
                skipped_submissions=skipped, imu_limited=len(samples),
                imu_with_inference=len(known), imu_with_discarded=sum(bool(s["discarded"]) for s in samples),
                exceeds_remaining=sum(s["inference_ns"] > s["remaining_ns"] for s in known),
                inference_ms=milliseconds([s["inference_ns"] for s in known]),
                samples=samples)


def reply_timing(path, plans, first, last):
    """Count actual ingress completions during native work and reply handling on the NX clock."""
    arrivals = {"receipt": [], "push": [], "sent": []}
    finishes = {}
    with path.open() as stream:
        for item in csv.DictReader(stream):
            event, end = item["event"], int(item["end_ns"])
            if event in arrivals:
                arrivals[event].append(end)
            if event == "planner":
                slot = int(item["begin_ns"])
                require(slot not in finishes, "duplicate planner finish")
                finishes[slot] = int(item["frame"]), end
    for times in arrivals.values():
        times.sort()

    active = [p for p in plans if first <= p["slot"] <= last]
    intervals, durations = [], []
    for p in active:
        slot = p["slot"]
        require(slot <= p["received"] <= p.get("native_submit_ns", p["classical_ready"]) <=
                p["classical_ready"] <= p["native_decision"] <= p["observed"], "invalid reply order")
        if not p["pose"]:
            continue
        frame, end = finishes[slot]
        require(frame == p["pose"][2] and p["observed"] <= end and
                (not intervals or intervals[-1][-1] <= p["classical_ready"]), "overlapping native replies")
        intervals.append((p["classical_ready"], p["native_decision"], p["observed"], end))
        durations.append(end - slot)

    def count(times, a, b):
        return sum(bisect_right(times, limits[b]) - bisect_right(times, limits[a]) for limits in intervals)

    return dict(slots=len(active), with_pose=len(intervals), iteration_ms=milliseconds(durations),
                iteration_over_period=sum(d > 10 * MS for d in durations),
                slot_to_classical_ms=milliseconds([p["classical_ready"]-p["slot"] for p in active]),
                late_decisions=sum(p["native_decision"] > p["slot"] + 10 * MS for p in active),
                decision_to_finish_ms=milliseconds([end-decision for _, decision, _, end in intervals]),
                during_native={k: count(v, 0, 1) for k, v in arrivals.items()},
                during_reply={k: count(v, 1, 3) for k, v in arrivals.items()})


def scene_windows(path, offers, dispatched):
    """Distinguish a possible later dispatch from a replacement actually issued by Central."""
    by_time = sorted((at, key) for key, at in dispatched.items())
    times = [at for at, _ in by_time]
    previous = choice = release = waiting = refresh = None
    opportunities, observed = [], []

    def equivalent(key, end):
        old, expiry = previous
        a, b = offers[old], offers[key]
        return (key != old and key[1] == old[1] and expiry == end == b[4] == b[9] == a[9] and
                a[8] == b[8] and a[16:18] == b[16:18])

    with path.open() as stream:
        for row in csv.DictReader(stream):
            event = row["event"]
            if event not in ("carla-ai-controller-wait", "carla-ai-scene-refresh", "carla-controller-held",
                             "carla-controller-late-root", "carla-ai-plan", "carla-ai-request"):
                continue
            value, end = int(row["value"]), int(row["deadline"])
            if event == "carla-ai-controller-wait":
                waiting = value, end
            elif event == "carla-ai-scene-refresh":
                require(previous and waiting and waiting[1] == end and not refresh, "unbound scene wait")
                key = value, previous[0][1]
                require(key in offers and equivalent(key, end), "scene wait changed model or limits")
                refresh = dict(slot_ns=waiting[0], prior=previous[0], candidate=key, expires_ns=end)
            elif event == "carla-controller-held":
                if refresh:
                    require(value == refresh["slot_ns"], "held a different slot")
                    observed.append(dict(**refresh, held=True))
                    refresh = None
                waiting = None
            elif event == "carla-controller-late-root":
                release = value, end
            elif event == "carla-ai-plan":
                choice = value, end
            else:
                require(choice in offers and release and release[1] == value, "missing Controller release")
                slot = release[0]
                if refresh:
                    require(slot == refresh["slot_ns"] and slot <= value <= slot + 4_500_000 and
                            value < refresh["expires_ns"], "scene wait outlived original release")
                    observed.append(dict(**refresh, held=False, selected=choice, root_ns=value, new_expiry_ns=end))
                    refresh = None
                elif previous and equivalent(choice, end) and 0 < end-value <= 20*MS:
                    for at, key in by_time[bisect_right(times, value):bisect_right(times, slot + 4_500_000)]:
                        if offers[key][4] > end and at < end:
                            opportunities.append(dict(slot_ns=slot, root_ns=value, prior=previous[0],
                                                      candidate=choice, expires_ns=end, alternative=key,
                                                      dispatch_ns=at, offered_expiry_ns=offers[key][4]))
                            break
                previous = choice, end
                choice = waiting = release = None
    return dict(later_offers=opportunities, observed_waits=observed, unresolved_wait=refresh)


def physical_refreshes(run, observed):
    """Find the first three-role physical echo for each request issued after a scene wait."""
    from audit_active_boundary import central_requests as accepted_roots, command_parent
    from audit_integrated import frame, nx_wire

    pending = {o["root_ns"]: o for o in observed if not o["held"]}
    if not pending:
        return
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    roots = accepted_roots(run, binding)
    for root, wait in pending.items():
        require(root in roots and roots[root]["plan"] == wait["selected"], "unmatched scene replacement")
        wait["first_applied_frame"] = None
    for item in rows(run / "trial/trace.jsonl"):
        receipt = item["receipt"]
        actual = receipt["original_actual"]
        if not actual["admitted_actual"]["normal"]:
            continue
        raw = actual["native"]["commands"]
        require(receipt["run"] == binding["run"] and len(raw) == 3, "wrong run or missing roles")
        first = nx_wire(raw[0], 0, 2, 5)
        first.get("IQQQI")
        frame(first, 0, False)
        if not first.get("B"):
            continue
        _, _, root, *_ = first.get("IIQQdddB")
        if root not in pending:
            continue
        parents = [command_parent(packet, role, int(binding["application"]), roots)
                   for role, packet in enumerate(raw)]
        if all(parent["request_ns"] == root for parent in parents):
            require(not receipt["wall_authority_expired_during_physics"] and
                    int(receipt["nx_apply_latest_ns"]) + 10*MS < roots[root]["deadline_ns"],
                    "expired replacement interval")
            pending.pop(root)["first_applied_frame"] = int(receipt["frame"])
            if not pending:
                break


def replay(run, *, pose_timing=False, physical=False, controller=False):
    plans = list(rows(run / "nx/live-plan.jsonl"))
    offers, approvals, dispatched = {}, {}, {}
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
        dispatched[key] = row.get("dispatch_ns")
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
    if all(dispatched.values()):
        result["scene_windows"] = scene_windows(run / "nx/central-1.events.csv", offers, dispatched)
    if physical:
        require(all(dispatched.values()), "recorded dispatch timestamps required")
        physical_refreshes(run, result["scene_windows"]["observed_waits"])
    if any("learned_sequence" in row or "discarded_completion" in row for row in plans):
        result["completion_timing"] = completion_timing(plans)
    if controller:
        from audit_pose_pipeline import controller as verify_controller, stages
        from controller_releases import rows as events
        frames, _, _ = stages(run / "nx/pose-pipeline.csv")
        epoch = int(json.loads((run / "trial/result.json").read_text())["binding"]["application"])
        selections = []
        verify_controller(events(run / "nx/central-1.events.csv"), frames, epoch, selections=selections)
        result["controller_timing"] = controller_timing(frames, selections, plans)
    if pose_timing:
        result["imu_timing"] = imu_timing(run / "nx/pose-pipeline.csv", plans)
        result["reply_timing"] = reply_timing(run / "nx/pose-pipeline.csv", plans, times[0], times[-1])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--pose-timing", action="store_true", help="require adjacent Plant and pose observations")
    parser.add_argument("--physical", action="store_true", help="join scene waits to three physical command parents")
    parser.add_argument("--controller", action="store_true", help="compare adjacent localization and Central selections")
    args = parser.parse_args()
    print(json.dumps(replay(args.run, pose_timing=args.pose_timing, physical=args.physical,
                            controller=args.controller), indent=2))
