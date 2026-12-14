"""Join speed-controller requests, grant readiness, original wheels and accepted allocation slots."""
import argparse
from bisect import bisect_left
from collections import defaultdict
import json
from pathlib import Path

from audit_integrated import frame, nx_wire, proof_bytes, records, sent_observations
from clock_profile import Profile
from command_supply import distribution
from controller_releases import WAIT_NS, issued, period_ns, rows, wait_mode
from timing_contract import MS


def acquisitions(run):
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    clock = Profile(run)
    wheels = {}
    previous = None
    for (kind, _), at, raw in records(run / "nx/carla-wire.bin", binding):
        if kind != 3:
            continue
        physical_frame, samples, _ = sent_observations(raw)
        physical = samples[3][0]
        if (physical_frame, physical) != previous:
            source = clock.source(physical)
            if source in wheels:
                raise ValueError("ambiguous wheel acquisition")
            wheels[source] = dict(frame=physical_frame, host_ns=physical, nx_source_ns=source, nx_wire_ns=at)
            previous = (physical_frame, physical)
    for row in rows(run / "nx/rear-1-drive.carla-input.csv"):
        source = int(row["wheel"] or 0)
        if source in wheels:
            wheels[source].setdefault("drive_release_ns", int(row["release_ns"]))
    return wheels


def focus_wheel(run, wheels, slot):
    start = next(r["at_nx_ns"] for r in slot["readiness"] if r["reason"] == 5)
    ready = slot["readiness"][-1]["at_nx_ns"]
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    previous = None
    for (kind, sequence), at, raw in records(run / "nx/carla-wire.bin", binding):
        if at >= start:
            break
        if kind == 4 and at >= start-10*MS:
            observed, flags, packets, _ = proof_bytes(raw)
            if flags[1]:
                drive = frame(nx_wire(packets[2], 1, 7, 9), 2, True)
                previous = dict(sequence=sequence, observed_ns=observed, sent_ns=at,
                                wheel=wheels[drive["wheel_source"]])
    if previous is None:
        raise ValueError("no recent normal NX Outputs before focused wait")
    new = [w for w in wheels.values() if start < w["nx_wire_ns"] <= ready and
           w.get("drive_release_ns", ready+1) <= ready and w["nx_source_ns"] > previous["wheel"]["nx_source_ns"]]
    return dict(slot=slot, published_before_wait=previous, delivered_during_wait=new)


def active_parents(run, events, wheels):
    """Join the 100 Hz Active callback to its own plan, release and physical inputs."""
    from audit_active_boundary import central_requests
    from audit_route import active_sources

    mode = (run / "planner-authority-profile.txt").read_text().strip()
    if mode not in ("classical", "learned") or period_ns(run) != 10*MS or wait_mode(run) != "0":
        raise ValueError("expected the 100 Hz Active profile")
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    roots = central_requests(run, binding)
    poses = active_sources(events)
    if not roots or len(poses) != len(roots):
        raise ValueError("incomplete Active pose ledger")
    parents = {}
    # The Active adapter timestamps every control turn (including a turn
    # exactly on its slot). Its own 4.5 ms window runs with generic wait off.
    release = callback = None
    for row in events:
        if row["event"] == "carla-controller-late-root":
            release = row
            callback = None
        elif row["event"] == "carla-speed-request":
            callback = row
        elif row["event"] == "carla-ai-request":
            root = int(row["value"])
            if not release or not callback or int(release["deadline"]) != root:
                raise ValueError("missing Active Controller release")
            slot, source = int(release["value"]), int(callback["value"])
            end = roots[root]["deadline_ns"]
            frame_id, pose = poses[len(parents)]
            if not (slot <= root <= slot + WAIT_NS["2"] and source in wheels and
                    root <= int(release["ns"]) <= int(callback["ns"]) <= int(row["ns"]) < end and
                    int(callback["deadline"]) == end and source <= pose <= root and
                    pose in wheels and wheels[pose]["frame"] == frame_id and
                    all(int(r["epoch"]) == int(binding["application"]) for r in (release, callback))):
                raise ValueError("Active callback, clock or original input mismatch")
            parents[root] = (source, end)
            release = callback = None
    return parents


def audit(run, out, focus=None, *, active=False):
    period = period_ns(run)
    events = list(rows(run / "nx/central-1.events.csv"))
    wheels = acquisitions(run)
    if active:
        parents, held = active_parents(run, events, wheels), {}
    else:
        parents, held = issued(run)
    controllers = [r for r in events if r["event"] == "carla-speed-request"]
    poses = [r for r in events if r["event"] == "carla-route-source"]
    if any(source not in wheels for source, _ in parents.values()) or any(source not in wheels for source in held.values()):
        raise ValueError("Controller input absent from original physical sensor stream")
    if poses:
        if len(poses) != len(controllers):
            raise ValueError("Controller and route input counts differ")
        last_frame = -1
        for pose, request in zip(poses, controllers):
            frame, source = int(pose["value"]), int(pose["deadline"])
            if (source not in wheels or wheels[source]["frame"] != frame or frame <= last_frame
                    or int(request["value"]) > source or int(pose["ns"]) > int(request["ns"])):
                raise ValueError("Controller pose differs from original frame/source")
            last_frame = frame
    callbacks = [int(r["ns"]) for r in controllers]
    trace = list(rows(run / "nx/central-1.transport.csv"))
    samples = {int(r["ns"]): r for r in trace if r["event"] == "allocation-wheel"}
    grants = {int(r["peer"]): r for r in trace if r["event"] == "permission-issued"}
    pending = defaultdict(list)
    last_due = None
    previous_root = None
    metrics = defaultdict(list)
    bridge_batches = wheel_waits = count = 0
    longest = focused = None
    for row in trace:
        event = row["event"]
        if event == "allocation-readiness":
            last_due = int(row["source"])
            pending[last_due].append(row)
        if event != "central-enqueued" or (row["operation"], row["peer"], row["decision"]) != ("3", "0", "1"):
            continue
        root, batch = int(row["original_source"]), int(row["payload_source"])
        if root not in parents:
            continue  # pre-controller or NormalStop
        i = bisect_left(callbacks, root)
        if i == len(controllers) or callbacks[i] > batch or callbacks[i] >= root + period:
            raise ValueError(f"missing Controller callback for {root}")
        changes = pending.pop(last_due, [])
        if not changes or changes[-1]["decision"] != "0":
            raise ValueError(f"no ready job for {batch}")
        last = changes[-1]
        ready = int(last["ns"])
        grant = grants[int(last["peer"])]
        if (int(grant["original_source"]) != int(last["original_source"]) or
                not last_due <= int(grant["original_source"]) <= ready <= batch):
            raise ValueError(f"grant/release order for {batch}")
        reply = int(controllers[i]["ns"])
        controller_input = int(controllers[i]["value"])  # oldest wheel/pose dependency
        if active and parents[root] != (controller_input, int(controllers[i]["deadline"])):
            raise ValueError("Active request bound to wrong Controller callback")
        intervals = defaultdict(int)
        wheel_wait_after_root = 0
        evidence = []
        for j, change in enumerate(changes):
            at = int(change["ns"])
            reason = int(change["decision"])
            end = int(changes[j+1]["ns"]) if j+1 < len(changes) else batch
            if end < at:
                raise ValueError("regressing readiness time")
            intervals[reason] += end-at
            if reason == 5:
                wheel_wait_after_root += max(0, end-max(at, root))
            sample = samples.get(at)
            source = int(sample["original_source"]) if sample else None
            evidence.append(dict(reason=reason, at_nx_ns=at, wheel=wheels.get(source),
                                 wheel_source_ns=source, central_actual_rx_ns=int(sample["token"]) if sample else None,
                                 next_controller_release_ns=int(sample["inner_deadline"]) if sample else None,
                                 parent_expiry_ns=int(sample["payload_source"]) if sample else None))
        source = evidence[-1]["wheel_source_ns"]
        if source and source not in wheels:
            raise ValueError("ready wheel not present on NX wire")
        short = bool(source and ready-source > 10*MS and int(last["deadline"])-ready > 5*MS)
        second = root == previous_root
        previous_root = root
        row_out = dict(root_ns=root, controller_accepted_ns=reply, controller_input_ns=controller_input,
                       due_ns=last_due, grant_sequence=int(last["peer"]), grant_source_ns=int(grant["original_source"]),
                       grant_issued_ns=int(grant["ns"]), grant_expiry_ns=int(grant["inner_deadline"]),
                       batch_ns=batch, command_expiry_ns=int(row["inner_deadline"]), previous_expiry_ns=int(last["deadline"]),
                       subsequent_allocation=second, wheel_wait_ns=intervals[5], wheel_wait_after_root_ns=wheel_wait_after_root,
                       readiness=evidence)
        if longest is None or intervals[5] > longest["wheel_wait_ns"]:
            longest = row_out
        if batch == focus:
            focused = focus_wheel(run, wheels, row_out)
        if out is not None:
            out.write(json.dumps(row_out) + "\n")
        matched = next(int(c["ns"]) for c in changes if c["peer"] == last["peer"] and int(c["decision"]) in (0,5,6,7,8,9))
        count += 1
        bridge_batches += short
        wheel_waits += intervals[5] > 0
        for name, value in (("root_to_allocation", batch-root),
                            ("controller_release_to_accepted", reply-root), ("accepted_to_allocation", batch-reply),
                            ("controller_input_to_release", root-controller_input),
                            ("controller_input_to_allocation", batch-controller_input),
                            ("controller_phase_on_grid", (root-last_due) % (10*MS)),
                            ("grant_issued_to_matching_poll", matched-int(grant["ns"])),
                            ("slot_to_grant_issued", int(grant["ns"])-last_due),
                            ("slot_to_allocation", batch-last_due), ("grant_issued_to_allocation", batch-int(grant["ns"])),
                            ("first_slot_controller_phase" if not second else "subsequent_slot_controller_phase", root-last_due),
                            ("wheel_wait_all", intervals[5]), ("wheel_wait_after_root", wheel_wait_after_root),
                            ("request_to_first_allocation" if not second else "request_to_subsequent_allocation", batch-root)):
            metrics[name].append(value)
        if intervals[5]:
            metrics["wheel_wait_when_deferred"].append(intervals[5])
        if wheel_wait_after_root:
            metrics["wheel_wait_after_root_when_deferred"].append(wheel_wait_after_root)
        if source:
            metrics["wheel_age_at_ready"].append(ready-source)
            metrics["wheel_source_to_allocation"].append(batch-source)
            wheel = wheels[source]
            metrics["wheel_source_to_nx_wire"].append(wheel["nx_wire_ns"]-source)
            rx = evidence[-1]["central_actual_rx_ns"]
            if rx:
                if not wheel["nx_wire_ns"] <= rx <= ready:
                    raise ValueError("wheel delivery and Central receiver order")
                metrics["nx_wire_to_central_actual_rx"].append(rx-wheel["nx_wire_ns"])
                metrics["central_actual_rx_to_allocation"].append(batch-rx)
        for reason, duration in intervals.items():
            if duration:
                metrics[f"reason_{reason}_when_observed"].append(duration)
    if focus is not None and focused is None:
        raise ValueError("focused batch not found")
    return dict(run=run.name, focused=focused, controller_allocations=count, wheel_wait_slots=wheel_waits,
                wheel_observations_available=bool(samples), ready_over_10ms_with_held_cover=bridge_batches if samples else None,
                distributions_ms={k: distribution(v) for k,v in sorted(metrics.items())}, longest_wait=longest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("slots_jsonl", type=Path)
    parser.add_argument("--focus", type=int, help="NX allocation timestamp of a wheel-deferred batch")
    parser.add_argument("--active", action="store_true", help="only callbacks backed by 100 Hz Active plan requests")
    args = parser.parse_args()
    with args.slots_jsonl.open("x") as output:
        report = audit(args.run, output, args.focus, active=args.active)
    print(json.dumps(report, indent=2))
