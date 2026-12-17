"""Join Host pose submissions, NX localization, and Central's observed inputs.

UDP times are user-space receive completions. A send or a successful join
alone never grants control. Keep peer-clock uncertainty in the result.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import json
from pathlib import Path

from audit_active_plan import milliseconds, rows as json_lines
from audit_integrated import require
from clock_profile import Profile
from controller_releases import WAIT_NS, rows


def stages(path):
    events = defaultdict(dict)
    counts = Counter()
    planners = []
    for row in rows(path):
        event = row.pop("event")
        n = int(row.pop("frame"))
        values = {k: int(v) for k, v in row.items()}
        begin, end = values["begin_ns"], values["end_ns"]
        require(0 < begin <= end and n > 0, "invalid pipeline time or frame")
        counts[event] += 1
        if event == "planner":
            planners.append((begin, end))
            continue
        require(event in ("udp", "push", "receipt", "tap_dequeue", "snapshot", "loc_plan", "loc_pair", "joined", "unmatched",
                          "blocked", "cached", "sent"), "unknown pose stage")
        frame = events[n]
        if event == "tap_dequeue":
            receipt = frame.get("receipt")
            require(receipt and event not in frame and "sent" not in frame and
                    receipt["end_ns"] == begin and receipt["source_ns"] == values["source_ns"],
                    "unbound planning tap dequeue")
        if event in ("loc_plan", "loc_pair"):
            snap = frame.get("snapshot")
            require("loc_plan" not in frame and "loc_pair" not in frame and snap and snap["source_ns"] == values["source_ns"]
                    and begin <= snap["begin_ns"] and end == snap["end_ns"],
                    "invalid LOC PLAN timing")
        if event in ("sent", "receipt"):
            require(event not in frame and 0 < values["source_ns"] <= begin, "duplicate or future pose")
        if event == "sent":
            receipt = frame.get("receipt")
            taken = frame.get("tap_dequeue", receipt)
            require(receipt and receipt["source_ns"] == values["source_ns"] and
                    taken["end_ns"] <= begin, "pose sent without original receipt")
            require(all(0 < values[k] <= values["source_ns"] for k in ("imu_ns", "wheel_ns", "gnss_ns")),
                    "invalid pose sensor sources")
            if "cached" in frame:
                join, snap = frame["cached"], frame.get("snapshot")
                require(snap and snap["source_ns"] == join["source_ns"] and
                        max(snap["end_ns"], taken["end_ns"]) <= join["begin_ns"] <= join["end_ns"] <= begin,
                        "cached pose used before both inputs")
        if event in ("udp", "push"):
            frame.setdefault(event, values)
        else:
            frame[event] = values
        if event == "snapshot":
            frame.setdefault("first_snapshot", values)
    require(counts["tap_dequeue"] in (0, counts["receipt"]), "partial planning tap evidence")
    return events, counts, planners


def controller(stream, frames, epoch, *, selections=None):
    counts = Counter()
    ages, held, issued = [], set(), {}
    it = iter(stream)

    def fields(row):
        require(int(row["epoch"]) == epoch and int(row["role"]) == 7, "wrong Controller owner")
        return tuple(int(row[k]) for k in ("ns", "value", "deadline"))

    def paired(kind):
        r = next(it, None)
        require(r and r["event"] == kind, "incomplete pose age witness")
        return fields(r)

    for row in it:
        event = row["event"]
        if event not in ("carla-ai-not-ready", "carla-ai-pose-rx", "carla-ai-pose-drop",
                         "carla-controller-held", "carla-ai-pose"):
            continue
        at, value, deadline = fields(row)
        counts[event] += 1
        if event == "carla-controller-held":
            held.add(value)
        elif event == "carla-ai-not-ready":
            if value != 5:
                continue
            _, used, check = paired("carla-ai-age-check")
            _, imu, wheel = paired("carla-ai-age-imu")
            _, gnss, source = paired("carla-ai-age-gnss")
            _, slot, old_end = paired("carla-ai-controller-wait")
            frame = frames.get(used, {})
            sent = frame.get("sent")
            require(sent and frame.get("rx", at + 1) <= at and used <= deadline and
                    (source, imu, gnss, wheel) == tuple(sent[k] for k in (
                        "source_ns", "imu_ns", "gnss_ns", "wheel_ns")), "unbound pose age witness")
            require(slot <= check <= at and source <= check < old_end, "wrong pose check time")
            stale = [k for k, stamp, limit in (("imu", imu, 20_000_000), ("wheel", wheel, 30_000_000),
                                                ("gnss", gnss, 149_999_999)) if check - stamp > limit]
            require(stale, "age rejection with fresh sources")
            ages.append(dict(slot_ns=slot, check_ns=check, used_frame=used, physical_frame=deadline,
                             stale=stale, imu_age_ns=check-imu, wheel_age_ns=check-wheel,
                             gnss_age_ns=check-gnss, previous_request_end_ns=old_end))
        else:
            frame = frames.get(value, {})
            sent = frame.get("sent")
            require(sent and sent["source_ns"] == deadline and sent["begin_ns"] <= at,
                    "Central pose has no matching submission")
            if event == "carla-ai-pose":
                require(frame.get("rx", at + 1) <= at, "used before Central ingestion")
                selected, plan, model = paired("carla-ai-plan")
                recorded, root, expiry = paired("carla-ai-request")
                require(root not in issued and root <= at <= recorded < expiry, "invalid Controller request")
                issued[root] = dict(frame=value, plan=plan, model=model, request_ns=root)
                if selections is not None:
                    require(at <= selected <= recorded and (not selections or root > selections[-1]["request_ns"]),
                            "unordered Central plan selection")
                    selections.append(dict(**issued[root], selected_ns=selected))
            else:
                require("rx" not in frame and "drop" not in frame, "duplicate Central pose")
                frame["rx" if event.endswith("-rx") else "drop"] = at
    for age in ages:
        slot = age["slot_ns"]
        age["held"] = slot in held
        # A missing hold alone says nothing about recovery. Bind the next
        # issued root to this slot, not its later event logging time.
        matches = [v for root, v in issued.items() if age["check_ns"] <= root <= slot + WAIT_NS["2"]]
        require(len(matches) <= 1 and not (age["held"] and matches), "ambiguous Controller release")
        age["same_slot_request"] = matches[0] if matches else None
        other = frames.get(age["physical_frame"], {})
        age["physical_pose"] = {k: other[k] for k in ("udp", "push", "receipt", "snapshot",
                                                      "joined", "cached", "sent", "rx") if k in other}
    return counts, ages


def replay_pending(trial, frames, ages, executable, binding):
    """Check input availability at measured instants, never credit a hypothetical send."""
    from live_planning import PendingPoses
    from nx_metric_shadow import NativeMetricShadow

    candidates = {}
    for case in ages:
        for n in range(case["used_frame"] + 1, case["physical_frame"] + 1):
            f = frames.get(n, {})
            snap, receipt = f.get("first_snapshot"), f.get("receipt")
            if snap and receipt and max(snap["end_ns"], receipt["end_ns"]) <= case["check_ns"]:
                candidates[n] = case
    if not candidates:
        return []
    results = []
    native = NativeMetricShadow(executable)
    try:
        for meta in json_lines(trial / "localization-sensors.jsonl"):
            require(meta["run"] == binding["run"] and int(meta["ego"]) == int(binding["actor"]) and
                    int(meta["session"]) == int(binding["session"]), "wrong localization owner")
            for sample in meta["poses"]:
                n, stamp = sample[:2]
                if n <= native.last_pose:
                    continue
                native.push(dict(meta, poses=[sample]))
                if n not in candidates:
                    continue
                snapshot = native.snapshot()
                case = candidates[n]
                f = frames[n]
                require(snapshot and snapshot[0]["pose"] and snapshot[0]["pose"]["stamp"][2:] == [n, stamp]
                        and stamp == f["first_snapshot"]["source_ns"], "replayed pose identity")
                epoch = int(binding["application"])
                evidence = {k: (v["receipt"]["source_ns"], meta["run"], int(meta["session"]), epoch,
                                int(meta["ego"]), v["receipt"]["end_ns"])
                            for k, v in frames.items() if "receipt" in v and k <= n}
                pending = PendingPoses()
                pending.remember(snapshot)
                check = case["check_ns"]
                pose = pending.ready(evidence, epoch, check, case["used_frame"])
                ready = max(f["receipt"]["end_ns"], f["first_snapshot"]["end_ns"])
                results.append(dict(frame=n, original_check_ns=check, inputs_available_ns=ready,
                                    margin_ns=check-ready, eligible=bool(pose),
                                    sources_ns=pose["sources"] if pose else None,
                                    actual_offer_end_ns=f.get("sent", {}).get("end_ns")))
            if native.last_pose >= max(candidates):
                break
    finally:
        native.close()
    require(len(results) == len(candidates), "incomplete native replay")
    return results


def plant_receipts(sensors, frames):
    """Bound the remaining 10 ms plan slot from the original 20 ms IMU budget.

    Both observation points are on NX. The difference includes validation,
    publication, queueing and reader work. It is not kernel wait time alone.
    """
    observed = {}
    for row in sensors:
        n = int(row["frame"])
        require(n not in observed, "duplicate Plant frame")
        observed[n] = int(row["received_ns"])
    delays, ages, late, queue, overlaps = [], [], [], [], []
    for n in sorted(frames):
        receipt = frames[n].get("receipt")
        if not receipt:
            continue
        at, source = receipt["end_ns"], receipt["source_ns"]
        require(n in observed and 0 < source <= observed[n] <= at, "unbound Plant receipt")
        delays.append(at - observed[n])
        ages.append(at - source)
        if "tap_dequeue" in frames[n]:
            taken = frames[n]["tap_dequeue"]["end_ns"]
            queue.append(taken - at)
            snap = frames[n].get("first_snapshot")
            if snap and snap["begin_ns"] <= at < snap["end_ns"]:
                overlaps.append(n)
        if at - source > 10_000_000:
            late.append(dict(frame=n, source_ns=source, plant_ns=observed[n], receipt_ns=at))
    require(delays, "no Plant receipts")
    result = dict(plant_to_reader_ms=milliseconds(delays), source_to_reader_ms=milliseconds(ages),
                  past_full_slot_start=late)
    if queue:
        result.update(reader_to_planner_ms=milliseconds(queue), received_during_snapshot=len(overlaps))
    return result


def check_late_grid_pose(prior, plan, frames):
    """A missing release stays empty. Bind the next input to the original publication."""
    pose, scene = plan["pose"], plan["scene"]
    original, raw = plan.get("original_pose"), plan.get("raw_scene")
    evidence = frames.get(pose[2], {})
    receipt, sent, udp = (evidence.get(k) for k in ("receipt", "sent", "udp"))
    ack, times = plan.get("native_metric_ack"), plan.get("raw_scene_times")
    require(prior.get("active_offered") is False and not prior.get("grid_successor") and
            all(k in prior and prior[k] is None for k in ("pose", "scene", "active_reference", "supervisor")) and
            prior.get("latest_loc_frame") == pose[2] and
            receipt and sent and udp and pose[3] <= prior["slot"] < receipt["end_ns"] <=
            sent["end_ns"] <= prior["received"] and
            original and raw and original[:2] == raw[:2] and original[0] == pose[0] and
            original[2:] == [pose[2], udp["source_ns"]] and pose[:2] == scene[:2] and
            scene[2] == raw[2] <= pose[2] and scene == plan.get("capture_pose") and
            ack and ack[2] and ack[:2] == raw[2:] and ack[3] <= prior["slot"] and
            times and raw[3] <= times[0] <= original[3] < times[1] and
            plan["slot"] < plan["scene_expiry"] == scene[3] + times[1] - raw[3] and
            plan.get("raw_pose_sources") and all(prior.get(k) == plan[k] for k in
                ("original_pose", "raw_pose_sources", "raw_scene", "raw_scene_times", "native_metric_ack")),
            "unbound ordered pose after late receipt")


def fixed_slot_receipts(plans, frames):
    """Verify the original cutoff separately from when the planner consumed the queue."""
    checked = offered = 0
    across = []
    ordered = []
    previous = None
    for plan in plans:
        prior, previous = previous, plan
        pose = plan.get("pose")
        successor = plan.get("grid_successor")
        if successor is not None:
            require(pose and prior and plan.get("scene") and prior["slot"] + 10_000_000 == plan["slot"] and
                    pose[2] == successor - 1 and
                    plan.get("latest_loc_frame") == successor and not plan.get("pose_deferral") and
                    plan.get("pair_input_frame", successor) == successor, "invalid ordered grid pose")
            raw = plan.get("raw_scene")
            scene = plan["scene"]
            if prior.get("pose") is None:
                check_late_grid_pose(prior, plan, frames)
            else:
                require(prior.get("scene") and prior["pose"][:2] == pose[:2] and
                        prior["pose"][2] + 1 == pose[2], "invalid ordered grid predecessor")
            if prior.get("scene") and prior["scene"] != scene:
                ack = plan.get("native_metric_ack")
                times = plan.get("raw_scene_times")
                original = plan.get("original_pose")
                require(scene[:2] == prior["scene"][:2] == pose[:2] and
                        prior["scene"][2] < scene[2] <= pose[2] and scene[3] <= pose[3] and
                        plan.get("capture_pose") == scene and raw and raw[2] == scene[2] and
                        ack and ack[2] and ack[:2] == raw[2:] and ack[3] <= plan["slot"] and
                        times and original and original[:2] == raw[:2] and original[2] == pose[2] and
                        raw[3] <= times[0] <= original[3] < times[1] and
                        plan["slot"] < plan["scene_expiry"] == scene[3] + times[1] - raw[3],
                        "unbound ordered scene advance")
            if raw and raw[2] != plan["scene"][2]:
                # Metric stamps are in simulation time. Compare them with
                # the Metric acknowledgement, not with projected wall time.
                ack = plan.get("native_metric_ack")
                old = prior.get("raw_scene")
                require(ack and ack == prior.get("native_metric_ack") and ack[2] and
                        ack[3] <= plan["slot"] and ack[0] == plan["scene"][2] and
                        old and old[:2] == raw[:2] and old[2:] == ack[:2] and
                        raw[2] > ack[0] and raw[3] > ack[1] and
                        plan.get("capture_pose") and plan["capture_pose"] == prior.get("capture_pose") and
                        plan["slot"] < plan["scene_expiry"] == prior.get("scene_expiry") and
                        not (plan["active_offered"] and plan["active_reference"]),
                        "unbound ordered release scene")
            if "pair_input_frame" in plan:
                udp = frames.get(pose[2], {}).get("udp")
                require(udp and plan.get("original_pose") and plan["original_pose"][2] == pose[2] and
                        plan["original_pose"][3] == udp["source_ns"],
                        "wrong original ordered PAIR pose")
            published = frames.get(pose[2], {}).get("sent")
            later = frames.get(successor, {})
            require(published and later.get("receipt") and later.get("udp") and later.get("sent") and
                    published["end_ns"] <= plan["slot"] and later["sent"]["end_ns"] <= plan["received"] and
                    (plan["slot"] < later["sent"]["end_ns"] or
                     (prior.get("grid_successor") == pose[2] and prior["slot"] < published["end_ns"])) and
                    published["end_ns"] <= later["udp"]["begin_ns"] <= later["sent"]["begin_ns"] and
                    later["sent"]["source_ns"] == later["receipt"]["source_ns"] and
                    later["receipt"]["end_ns"] <= plan["slot"] and
                    published["source_ns"] == published["imu_ns"] == published["wheel_ns"] == pose[3] and
                    plan.get("pose_sources_ns") == [pose[3], published["gnss_ns"], pose[3]],
                    "unbound ordered grid pose")
            ordered.append(dict(slot=plan["slot"], frame=pose[2], successor=successor))
        if not pose:
            continue
        n, source = pose[2:]
        frame = frames.get(n, {})
        receipt = frame.get("receipt")
        taken = frame.get("tap_dequeue")
        slot = plan["slot"]
        require(receipt and taken and source == receipt["source_ns"] and
                receipt["end_ns"] <= slot <= plan["received"] and taken["end_ns"] <= plan["received"],
                "pose outside original receipt cutoff")
        checked += 1
        if taken["end_ns"] > slot:
            offered += bool(plan["active_offered"])
            across.append(dict(frame=n, slot_ns=slot, source_ns=source,
                               received_ns=receipt["end_ns"], taken_ns=taken["end_ns"],
                               offered=plan["active_offered"]))
    require(checked, "no fixed-slot poses")
    result = dict(checked=checked, taken_after_slot=len(across), offered=offered, examples=across[:8])
    if ordered:
        result.update(ordered_poses=len(ordered), ordered_examples=ordered[:8])
    return result


def joint_lookups(plans, frames):
    """The lookup itself must start the budget for a shared pose and plan."""
    lookup_to_decision, after_offer = [], []
    worker, concurrent, pose_start, after_decision = [], [], [], []
    publications = None
    advanced = 0
    attempts, late = 0, []
    for plan in plans:
        window = plan.get("request_before_pose_ns")
        if window is not None:
            require(plan.get("joint_snapshot") and plan.get("reactive_release") and
                    len(window) == 2 and plan.get("classical_input_ns") is not None,
                    "unbound concurrent Classical input")
        if not plan.get("joint_snapshot"):
            continue
        attempts += 1
        ref = plan.get("active_reference")
        # A successful socket write may be a withdrawal, not a reference.
        # Keep late decisions visible even when the supervisor latched protection.
        start = plan["slot"]
        decision = plan["native_decision"]
        require(start <= decision, "decision before joint lookup")
        if decision > start + 10_000_000:
            require(not ref and not plan.get("active_stop"), "late joint authority")
            n = plan["latest_loc_frame"]
            f = frames.get(n, {})
            snap, receipt = f.get("snapshot"), f.get("receipt")
            require(snap and receipt and snap["begin_ns"] == start and
                    max(receipt["end_ns"], plan["provider"], plan["native_metric_ack"][3]) <= start and
                    snap["end_ns"] <= plan["received"] <= plan["classical_ready"] <= decision,
                    "unbound late joint lookup")
            dispatched = plan["dispatch_ns"]
            require(plan["active_offered"] == (dispatched is not None) and
                    (dispatched is None or (plan["supervisor"] and plan["supervisor"][0] == 3
                                            and decision <= dispatched)), "invalid late withdrawal")
            late.append(dict(frame=n, lookup_ns=start, snapshot_end_ns=snap["end_ns"],
                             inputs_joined_ns=plan["received"], classical_ready_ns=plan["classical_ready"],
                             decision_ns=decision, overrun_ns=decision-start-10_000_000,
                             supervisor=plan["supervisor"], withdrawal_sent_ns=dispatched))
        if not (ref and plan["active_offered"]):
            continue
        f = frames.get(ref[1], {})
        require(all(k in f for k in ("snapshot", "receipt", "sent")), "missing joint lookup")
        snap, sent = f["snapshot"], f["sent"]
        start = snap["begin_ns"]
        require(start == plan["slot"] == ref[3] and decision == ref[5] and
                plan["latest_loc_frame"] == plan["original_pose"][2] == ref[1] and
                plan["original_pose"][3] == snap["source_ns"] and
                max(f["receipt"]["end_ns"], plan["provider"], plan["native_metric_ack"][3]) <= start and
                ref[2] == sent["source_ns"] and start <= snap["end_ns"] <= decision <= start+10_000_000 and
                snap["end_ns"] <= sent["begin_ns"] <= sent["end_ns"],
                "joint lookup outside original decision window")
        lookup_to_decision.append(ref[5]-start)
        if window is None:
            require(sent["end_ns"] <= decision, "serial decision before pose publication")
        else:
            # The other process may read the complete atomic message before
            # write() returns. Both branches must finish before publication.
            begin, end = window
            read, ready = plan["classical_input_ns"], plan["classical_ready"]
            require(snap["end_ns"] <= plan["received"] <= begin <= end <= sent["begin_ns"] and
                    begin <= read <= ready <= decision and
                    max(sent["end_ns"], decision) <= plan["observed"] <= plan["dispatch_ns"] < ref[4] and
                    plan["active_pose_ordered"],
                    "concurrent Classical publication order")
            # finish_slot records the latest successful pose under the send lock.
            # A non-blocking reader can advance it while the original plan runs.
            # Bind that claim to independent send records, keeping the original
            # lookup, decision budget and reference expiry checked above.
            if publications is None:
                publications = sorted((f["sent"]["end_ns"], n) for n, f in frames.items() if "sent" in f)
            last = plan["active_pose_frame"]
            anchor = bisect_left(publications, (sent["end_ns"], ref[1]))
            stop = bisect_right(publications, plan["dispatch_ns"], key=lambda p: p[0])
            require(anchor < stop and publications[stop-1][1] == last, "unbound dispatch pose")
            previous = sent
            for expected, (_, n) in enumerate(publications[anchor+1:stop], ref[1]+1):
                later = frames[n]
                receipt, offered = later.get("receipt"), later.get("sent")
                require(n == expected and receipt and offered and
                        previous["source_ns"] < receipt["source_ns"] == offered["source_ns"] and
                        max(previous["end_ns"], receipt["end_ns"]) <= offered["begin_ns"] <=
                        offered["end_ns"] <= plan["dispatch_ns"], "unordered dispatch successor")
                previous = offered
            advanced += last > ref[1]
            worker.append(ready-read)
            pose_start.append(sent["begin_ns"]-snap["end_ns"])
            concurrent.append(max(0, min(ready, sent["end_ns"])-max(read, sent["begin_ns"])))
            if sent["end_ns"] > decision:
                after_decision.append(sent["end_ns"]-decision)
        if sent["end_ns"] <= decision:
            after_offer.append(decision-sent["end_ns"])
    if attempts:
        result = dict(attempts=attempts, late_decisions=late,
                      lookup_to_decision_ms=milliseconds(lookup_to_decision),
                      pose_offer_end_to_decision_ms=milliseconds(after_offer))
        if worker:
            result["concurrent"] = dict(requests=len(worker), overlapping=sum(t > 0 for t in concurrent),
                                        advanced_at_dispatch=advanced,
                                        worker_ms=milliseconds(worker), overlap_ms=milliseconds(concurrent),
                                        lookup_end_to_pose_start_ms=milliseconds(pose_start),
                                        decision_to_later_pose_end_ms=milliseconds(after_decision))
        return result


def active_observations(stream, epoch):
    """Check the 100 Hz Active observation window on the actual issued roots.

    The startup speed loop can also record a late root. Only count an
    observation when its original time is used by a real AI request.
    """
    roots, delays = {}, []
    last = None
    for row in stream:
        if row["event"] not in ("carla-controller-late-root", "carla-ai-request"):
            continue
        at, source, deadline = (int(row[k]) for k in ("ns", "value", "deadline"))
        require(int(row["epoch"]) == epoch and int(row["role"]) == 7, "wrong observation owner")
        if row["event"] == "carla-controller-late-root":
            require(deadline not in roots and source <= deadline <= at, "invalid observed root")
            roots[deadline] = source
            continue
        slot = roots.pop(source, None)
        require(slot is not None and slot <= source <= slot + WAIT_NS["2"] and source <= at < deadline,
                "Active request outside observation window")
        require(last is None or slot > last, "repeated Active Controller slot")
        delays.append(source-slot)
        last = slot
    require(delays, "missing Active requests")
    return dict(slot_to_root_ms=milliseconds(delays), minimum_remaining_ns=WAIT_NS["2"]-max(delays))


def audit(run, executable=None):
    trial = run / "trial"
    nx = run / "nx"
    binding = json.loads((trial / "result.json").read_text())["binding"]
    clock = Profile(run)
    require(clock.dynamic, "paired clock evidence required")
    frames, events, plans = stages(nx / "pose-pipeline.csv")
    counts, ages = controller(rows(nx / "central-1.events.csv"), frames, int(binding["application"]))
    host = {}
    for row in rows(trial / "pose-timing.csv"):
        if row["event"] == "sent":
            n = int(row["frame"])
            require(n not in host, "duplicate Host pose send")
            host[n] = int(row["source_ns"]), int(row["end_ns"])
    samples = defaultdict(list)
    after_snapshot = 0
    for n, f in frames.items():
        if "sent" not in f or "rx" not in f:
            continue
        sent = f["sent"]
        samples["offer_begin_to_central"].append(f["rx"] - sent["begin_ns"])
        samples["pose_source_to_offer_end"].append(sent["end_ns"] - sent["source_ns"])
        if "udp" not in f or n not in host:
            continue
        stamp, end = host[n]
        udp, push = f["udp"], f["push"]
        require(udp["source_ns"] == stamp == push["source_ns"] and
                udp["end_ns"] == push["begin_ns"], "UDP source mismatch")
        lo, hi = clock.bounds(end)
        # recvfrom can return before the sender has returned from sendto.
        received = udp["begin_ns"]
        samples["send_end_to_recv_lower"].append(received - hi)
        samples["send_end_to_recv_upper"].append(received - lo)
        samples["push"].append(push["end_ns"] - push["begin_ns"])
        if ("joined" not in f and "cached" not in f) or sent["begin_ns"] < received:
            continue
        snap, join = f["snapshot"], f.get("cached") or f["joined"]
        require(snap["source_ns"] == join["source_ns"] == stamp and
                snap["end_ns"] <= join["begin_ns"] <= join["end_ns"] <= sent["begin_ns"],
                "invalid localization join")
        if "cached" in f:
            samples["cached_receipt_to_offer_end"].append(sent["end_ns"] - f["receipt"]["end_ns"])
        if f["first_snapshot"]["end_ns"] <= f["receipt"]["end_ns"]:
            after_snapshot += 1
            samples["receipt_after_snapshot_to_offer_end"].append(sent["end_ns"] - f["receipt"]["end_ns"])
        samples["snapshot"].append(snap["end_ns"] - snap["begin_ns"])
        for event in ("loc_plan", "loc_pair"):
            if event in f:
                query = f[event]
                samples[event].append(query["end_ns"] - query["begin_ns"])
        samples["recv_to_offer_end"].append(sent["end_ns"] - received)
        samples["both_inputs_to_offer_end"].append(sent["end_ns"] - max(received, f["receipt"]["end_ns"]))
    samples["planner_iteration"] = [end - start for start, end in plans]
    require(samples["recv_to_offer_end"] and counts["carla-ai-pose"], "no joined Controller samples")
    result = dict(run=binding["run"], events=events, controller=counts,
                  receipts_after_snapshot=after_snapshot,
                  plant=plant_receipts(rows(nx / "carla-sensors.csv"), frames),
                  latency_ms={k: milliseconds(v) for k, v in samples.items()},
                  pose_age_checks=len(ages), pose_age_holds=sum(a["held"] for a in ages),
                  same_slot_recoveries=sum(bool(a["same_slot_request"]) for a in ages), age_cases=ages)
    if events["tap_dequeue"]:
        result["fixed_slot_receipts"] = fixed_slot_receipts(json_lines(nx / "live-plan.jsonl"), frames)
    shared = joint_lookups(json_lines(nx / "live-plan.jsonl"), frames)
    if shared:
        result["joint_snapshot"] = shared
        if "concurrent" in shared:
            result["active_observations"] = active_observations(
                rows(nx / "central-1.events.csv"), int(binding["application"]))
    if executable:
        result["offline_replay"] = replay_pending(trial, frames, ages, executable, binding)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--metric-executable", type=Path, help="replay intermediate native poses offline")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.metric_executable), indent=2, allow_nan=False))
