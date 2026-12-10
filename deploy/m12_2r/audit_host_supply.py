"""Join CARLA receipts, original Plant wire and Orin releases by frame and clock."""
import argparse
import csv
import hashlib
import json
import re
import struct
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from audit_camera_shadow import distribution
from audit_integrated import HEADER, records
from bounded_clock import ClockError
from clock_profile import Profile


def load(path):
    return json.loads(path.read_bytes())


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def rows(path):
    with path.open() as stream:
        yield from csv.DictReader(stream)


def summary(ns):
    return {"count": len(ns), **(distribution([x / 1e6 for x in ns]) or {})}


def first_protection(run):
    events = []
    for name in ("front-1", "rear-1", "central-1"):
        for r in rows(run / f"nx/{name}.events.csv"):
            if r["event"] in ("local-protection-service", "central-protection", "leaf-first-fault"):
                events.append((int(r["ns"]), name, r))
    if events:
        ns, name, event = min(events, key=lambda x: x[0])
        return {"ns": ns, "owner": name, "event": event["event"], "value": event["value"]}


def camera_timing(run, late_pumps, physical_frames):
    times = defaultdict(list)
    losses = Counter()
    waits = []
    marker = re.compile(r"M12_CAPTURE (rgb|depth) (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)")
    with (run / "runtime/server.log").open(errors="replace") as stream:
        for line in stream:
            match = marker.search(line)
            if match:
                kind, frame, capture, render, copy, submitted, ready = match.groups()
                if int(frame) not in physical_frames:
                    continue
                stamps = list(map(int, (capture, render, copy, submitted, ready)))
                if not all(x <= y for x, y in zip(stamps, stamps[1:])):
                    raise ValueError(f"unordered {kind} capture {frame}")
                waits.append((int(frame), kind, stamps[2], stamps[3]))
                for stage, start, end in zip(("enqueue_to_render", "enqueue_copy", "submit", "worker_to_ready"),
                                             stamps, stamps[1:]):
                    times[kind + "_" + stage].append(end - start)
            elif "M12_CAPTURE_DROP " in line or "M12_CAPTURE_FORMAT " in line:
                reason, kind, frame = line.split("M12_CAPTURE_")[-1].split()[:3]
                if int(frame) in physical_frames:
                    losses[kind + "_" + reason] += 1
    # The render thread processes these waits serially. Only count their
    # actual intersection with a missed game-thread release.
    overlaps = []
    for frame, release, pump in late_pumps:
        blocked = sum(max(0, min(pump, end) - max(release, begin)) for _, _, begin, end in waits)
        overlaps.append(dict(frame=frame, late_ms=(pump-release)/1e6, in_submit_ms=blocked/1e6))
    return {"stages_ms": {k: summary(v) for k, v in times.items()}, "losses": dict(losses),
            "late_pumps": sorted(overlaps, key=lambda v: -v["late_ms"])[:5]}


def host_counters(run, at):
    """One-second cumulative counters bracketing the worst sample, if covered."""
    result = {}
    previous = {}
    for row in rows(run / "disk-writes.csv"):
        name, stamp = row["device"], int(row["ns"])
        if name in previous and int(previous[name]["ns"]) <= at <= stamp:
            prev = previous[name]
            result[name] = {k: int(row[k])-int(prev[k]) for k in ("writes", "sectors_written", "io_busy_ms")}
            result[name]["observation_ms"] = (stamp-int(prev["ns"]))/1e6
        previous[name] = row
    prev = None
    for row in rows(run / "thread-scheduling.csv"):
        if row["pid"] != row["tid"] or row["role"] != "UE4Editor":
            continue
        if prev and int(prev["ns"]) <= at <= int(row["ns"]):
            result["game_thread"] = {k: int(row[k])-int(prev[k]) for k in (
                "major_faults", "voluntary_switches", "involuntary_switches", "runtime_ns", "runqueue_wait_ns")
                if row[k] and prev[k]}
            result["game_thread"]["observation_ms"] = (int(row["ns"])-int(prev["ns"]))/1e6
            break
        prev = row
    return result


def receipt_publication(row, acquired_end, published):
    """The following receipt carries the publication phases of its predecessor."""
    total = {"acquire_end_to_publish": published - acquired_end}
    if not int(row.get("previous_receipt_queued_ns", 0)):
        return total
    phases = ("acquire_end", "proof", "work", "encode_begin", "encode_end", "queued", "publish")
    times = [acquired_end, *(int(row[f"previous_receipt_{name}_ns"]) for name in phases[1:-1]), published]
    if times != sorted(times):
        raise ValueError("unordered receipt publication phases")
    return total | {f"{begin}_to_{end}": after - before
                    for begin, end, before, after in zip(phases, phases[1:], times, times[1:])}


def state_path_delta(path, applied, acquired_begin, postphysics=None):
    marks = path["scheduling"]
    begin, end = marks["before_tick"], marks["after_tick"]
    if not (int(begin["valid"]) and int(end["valid"])):
        raise ValueError("invalid UE game-thread timing")
    wall_start, wall_end = int(begin["wall_ns"]), int(end["wall_ns"])
    if (not wall_start <= applied <= wall_end <= acquired_begin
            or (postphysics is not None and not applied <= postphysics <= wall_end)):
        raise ValueError("UE game-thread timing differs from physical receipt")
    keys = ("cpu_ns", "voluntary", "involuntary", "minor_faults", "major_faults")
    delta = {key: int(end[key]) - int(begin[key]) for key in keys}
    elapsed = wall_end - wall_start
    if any(value < 0 for value in delta.values()):
        raise ValueError("regressed UE game-thread counters")
    return dict(wall_ns=elapsed, wall_minus_thread_cpu_ns=max(0, elapsed-delta["cpu_ns"]),
                start_cpu=int(begin["processor"]), end_cpu=int(end["processor"]), **delta)


ENGINE_PHASES = ("frame_sync", "collision_tree", "physics_start", "physics_end", "world_gc", "gc_purge",
                 "vehicle_update", "flush_streaming", "frame_fence_begin", "frame_fence_wait",
                 "other_render_fence_wait", "flush_rendering", "viewport_draw")


def read_engine_calls(path):
    if not path.is_file():
        return {}
    header = struct.Struct("=3Q")
    with path.open("rb") as stream:
        version, count, omitted = header.unpack(stream.read(header.size))
        if version not in (1, 2, 3, 4) or omitted or not 0 < count <= 120000:
            raise ValueError("invalid or incomplete UE game-thread call trace")
        row = struct.Struct("=9Q" if version == 1 else "=10Q")
        calls = defaultdict(list)
        previous_end = 0
        for _ in range(count):
            start, cpu, voluntary, involuntary, end, cpu_end, vol_end, invol_end, *tag = row.unpack(stream.read(row.size))
            phase, flag = (0, tag[0]) if version == 1 else tag
            phase_count = {1: 1, 2: 8, 3: 10, 4: len(ENGINE_PHASES)}[version]
            if phase >= phase_count or flag not in (0, 1) or (flag and phase not in (0, 5)):
                raise ValueError("invalid UE game-thread call tag")
            name = ENGINE_PHASES[phase]
            if (not 0 < start <= end or end < previous_end or cpu > cpu_end
                    or voluntary > vol_end or involuntary > invol_end):
                raise ValueError(f"invalid stamps for UE {name}")
            previous_end = end
            record = dict(begin_ns=start, end_ns=end, wall_ns=end-start, cpu_ns=cpu_end-cpu,
                          voluntary=vol_end-voluntary, involuntary=invol_end-involuntary)
            if name == "frame_sync":
                record["one_frame_lag"] = bool(flag)
            if name == "gc_purge":
                record["time_limited"] = bool(flag)
            calls[name].append(record)
    for phase_calls in calls.values():
        phase_calls.sort(key=lambda r: r["begin_ns"])
    return {name: ([r["begin_ns"] for r in phase_calls], phase_calls) for name, phase_calls in calls.items()}


def calls_within(index, start, end):
    starts, records = index
    return [r for r in records[bisect_left(starts, start):bisect_right(starts, end)] if r["end_ns"] <= end]


def interframe_delta(path, sync_starts, sync_rows):
    names = ("complete", "snapshot_done", "sensors_done", "carla_post_tick_done",
             "engine_end_frame", "engine_begin_frame", "carla_pre_tick", "next_pump")
    marks = {"complete": path["scheduling"]["complete"], **path["interframe"]}
    keys = ("wall_ns", "cpu_ns", "voluntary", "involuntary")
    # The terminal frame may have no successor. Retain available adjacent
    # boundaries and count complete chains separately.
    events = {name: {k: int(marks[name][k]) for k in keys} for name in names if name in marks}
    segments = {}
    for start, end in zip(names, names[1:]):
        if start not in events or end not in events:
            continue
        delta = {k: events[end][k]-events[start][k] for k in keys}
        if any(value < 0 for value in delta.values()):
            raise ValueError(f"regressing interframe timing at {start} to {end}")
        segments[f"{start}_to_{end}"] = delta | {
            "wall_minus_thread_cpu_ns": max(0, delta["wall_ns"]-delta["cpu_ns"])}
    elapsed = None
    if "next_pump" in events:
        elapsed = events["next_pump"]["wall_ns"]-events["complete"]["wall_ns"]
        if elapsed < 0:
            raise ValueError("next pump occurred before interframe source")
    sync = []
    if sync_rows and "carla_post_tick_done" in events and "engine_end_frame" in events:
        start = events["carla_post_tick_done"]["wall_ns"]
        end = events["engine_end_frame"]["wall_ns"]
        sync = calls_within((sync_starts, sync_rows), start, end)
    return dict(complete=len(events)==len(names), elapsed_ns=elapsed, events=events, segments=segments, frame_sync=sync)


def measure_game_thread(run, focus=None):
    normal = []
    witness = None
    captured = 0
    last_normal = None
    first_protected = None
    interframes = []
    per_segment = defaultdict(list)
    engine_calls = read_engine_calls(run / "runtime/frame-sync.bin")
    sync_starts, sync_rows = engine_calls.pop("frame_sync", ([], []))
    normal_engine = defaultdict(list)
    engine_coverage = Counter()
    longest_interframe = None
    with (run / "trial/trace.jsonl").open() as stream:
        for line in stream:
            entry = json.loads(line)
            receipt = entry["receipt"]
            frame = int(receipt["frame"])
            if "state_path" not in entry:
                raise ValueError(f"missing UE game-thread path at frame {frame}")
            captured += 1
            post = receipt.get("wall_postphysics_ns")
            sample = dict(frame=frame, **state_path_delta(
                entry["state_path"], int(receipt["wall_applied_ns"]),
                int(receipt["physics_acquisition_begin_ns"]), int(post) if post is not None else None))
            if engine_calls:
                begin = int(entry["state_path"]["scheduling"]["before_tick"]["wall_ns"])
                sample["tick_calls"] = {name: calls_within(index, begin, begin + sample["wall_ns"])
                                        for name, index in engine_calls.items()}
                engine_coverage.update(name for name, matched in sample["tick_calls"].items() if matched)
            if "interframe" in entry["state_path"]:
                sample["interframe"] = interframe_delta(entry["state_path"], sync_starts, sync_rows)
                timing = sample["interframe"]
                if timing["complete"] and (longest_interframe is None or
                                           timing["elapsed_ns"] > longest_interframe["interframe"]["elapsed_ns"]):
                    longest_interframe = dict(sample, normal=bool(receipt["original_actual"]["admitted_actual"]["normal"]))
            outside = entry["state_path"]["owner_wait"]["outside"]
            begin, end = outside["longest_begin"], outside["longest_end"]
            if int(begin["valid"]) and int(end["valid"]):
                elapsed = int(end["wall_ns"]) - int(begin["wall_ns"])
                cpu = int(end["cpu_ns"]) - int(begin["cpu_ns"])
                sample["longest_outside_pump"] = dict(
                    begin_ns=int(begin["wall_ns"]), end_ns=int(end["wall_ns"]),
                    wall_ns=elapsed, cpu_ns=cpu, wall_minus_thread_cpu_ns=max(0, elapsed-cpu),
                    voluntary=int(end["voluntary"])-int(begin["voluntary"]),
                    involuntary=int(end["involuntary"])-int(begin["involuntary"]))
            if receipt["original_actual"]["admitted_actual"]["normal"]:
                normal.append(sample)
                last_normal = sample
                for name, calls in sample.get("tick_calls", {}).items():
                    if calls:
                        normal_engine[name].append(sum(call["wall_ns"] for call in calls))
                if "interframe" in sample:
                    interframes.append(sample)
                    for stage, value in sample["interframe"]["segments"].items():
                        per_segment[stage].append(value["wall_ns"])
            if first_protected is None and "host_protection_selected_ns" in receipt["original_actual"]:
                first_protected = sample
            if frame == focus:
                witness = sample
    if not captured or (focus is not None and witness is None):
        raise ValueError("UE game-thread trace is empty or misses the requested frame")
    complete_interframes = [r for r in interframes if r["interframe"]["complete"]]
    complete_interframes.sort(key=lambda r: -r["interframe"]["elapsed_ns"])
    frame_sync = [row["wall_ns"] for sample in interframes for row in sample["interframe"]["frame_sync"]]
    return dict(run=run.name, frames=captured, last_normal=last_normal, first_protected=first_protected, focus=witness,
                elapsed_ms=summary([r["wall_ns"] for r in normal]),
                cpu_ms=summary([r["cpu_ns"] for r in normal]),
                wall_minus_thread_cpu_ms=summary([r["wall_minus_thread_cpu_ns"] for r in normal]),
                slowest=sorted(normal, key=lambda r: -r["wall_ns"])[:5],
                normal_interframe_complete=len(complete_interframes),
                normal_interframe_observations=len(interframes),
                interframe_segments_ms={name: summary(values) for name, values in per_segment.items()},
                normal_frame_sync_ms=summary(frame_sync),
                captured_frame_sync_calls=len(sync_rows),
                captured_tick_calls={name: len(index[1]) for name, index in engine_calls.items()},
                tick_call_frames=dict(engine_coverage),
                normal_tick_calls_ms={name: summary(values) for name, values in normal_engine.items()},
                longest_interframe=longest_interframe,
                slowest_interframes=complete_interframes[:5])


def measure(run, focus=None):
    trial = run / "trial"
    result = load(trial / "result.json")
    verdict = load(run / "runtime-verdict.json")
    clock = Profile(run)
    fault = first_protection(run)
    stages, gaps, ages = defaultdict(list), [], defaultdict(list)
    normal_supply, focused = defaultdict(list), {}
    receipt_bytes = []
    normal_frames = set()
    physical, published, normal_ranges = {}, {}, []
    first_host, late_pumps = None, []
    publication_overlaps = 0
    skips, modes, solver_counts = [], Counter(), Counter()
    first, longest, previous = None, 0, None
    fault_window, source_frames = [], {}
    physical_by_source = {}
    exposures = set()
    image_hashes = {"rgb": set(), "depth": set()}
    pair_path = trial / "shadow-pairs.jsonl"
    if pair_path.is_file():
        with pair_path.open() as stream:
            for line in stream:
                image = json.loads(line)
                exposures.add(image["frame"])
                for kind, hashes in image_hashes.items():
                    hashes.add(image[kind + "_sha256"])
    with (trial / "trace.jsonl").open() as stream:
        for line in stream:
            r = json.loads(line)["receipt"]
            frame = int(r["frame"])
            actual = r["original_actual"]["admitted_actual"]
            mode = next((k for k in ("normal", "normal_stop", "protection", "empty_init") if actual[k]), "other")
            modes[mode] += 1
            if not first_host and "host_protection_selected_ns" in r["original_actual"]:
                selected = int(r["original_actual"]["host_protection_selected_ns"])
                first_host = dict(frame=frame, selected_ns=selected)
                if fault:
                    try:
                        low, high = clock.bounds(selected)
                    except ClockError as error:
                        first_host["clock_error"] = str(error)
                    else:
                        first_host["nx_first_event_minus_selected_ms"] = [
                            (fault["ns"]-high)/1e6, (fault["ns"]-low)/1e6]
            solver_counts[int(r["solver_work"]["count"])] += 1
            rel, due, apply, begin, end = (int(r[k]) for k in (
                "wall_release_ns", "wall_first_due_pump_ns", "wall_applied_ns",
                "physics_acquisition_begin_ns", "physics_acquisition_end_ns"))
            physical[frame] = begin, end
            if not (rel <= apply <= begin <= end) or (due and not rel <= due <= apply):
                raise ValueError(f"unordered physics at {frame}")
            parts = dict(release_to_apply=apply-rel, apply_to_acquire=begin-apply, acquire=end-begin)
            if due > rel + 5_000_000:
                late_pumps.append((frame, rel, due))
            if due:
                parts.update(release_to_pump=due-rel, pump_to_apply=apply-due)
            if "wall_postphysics_ns" in r:
                post = int(r["wall_postphysics_ns"])
                parts.update(apply_to_postphysics=post-apply, postphysics_to_acquire=begin-post)
            if "previous_published_frame" in r:
                parent = int(r["previous_published_frame"])
                if previous is None or parent != previous[0]:
                    raise ValueError("publication without matching receipt")
                published[parent] = int(r["previous_receipt_published_ns"])
                for key, value in receipt_publication(r, previous[1], published[parent]).items():
                    stages[key].append(value)
                    if parent in normal_frames:
                        normal_supply[key].append(value)
                    if parent == focus:
                        focused[key] = value
                if parent in normal_frames and int(r.get("previous_receipt_bytes", 0)):
                    receipt_bytes.append(int(r["previous_receipt_bytes"]))
            for key, val in parts.items():
                stages[key].append(val)
            if previous:
                gap = end - previous[1]
                if frame != previous[0] + 1:
                    skips.append([previous[0], frame])
                entry = dict(frame=frame, gap_ms=gap / 1e6, mode=mode, previous_mode=previous[2],
                             **{k: v / 1e6 for k, v in parts.items()})
                gaps.append(entry)
                if fault:
                    try:
                        low, high = clock.bounds(end)
                        if high >= fault["ns"] - 100_000_000 and low <= fault["ns"] + 50_000_000:
                            fault_window.append(dict(entry, nx_end_minus_fault_ms=[
                                (n - fault["ns"]) / 1e6 for n in (low, high)]))
                    except ClockError:
                        pass  # Never extend a clock certificate beyond its observed interval.
            if mode == "normal":
                normal_frames.add(frame)
                if previous is None or previous[2] != mode:
                    first = apply
                    normal_ranges.append([int(r["nx_apply_latest_ns"]), int(r["nx_apply_earliest_ns"])])
                normal_ranges[-1][1] = int(r["nx_apply_earliest_ns"])
                longest = max(longest, end - first)
            previous = frame, end, mode

    if focus is not None and focus not in physical:
        raise ValueError(f"physical frame {focus} absent from run")
    sent = {}
    for (kind, seq), stamp, raw in records(trial / "native-wire.bin", result["binding"]):
        if kind == 3:
            frame = struct.unpack_from(">Q", raw, HEADER.size)[0]
            if frame in physical and frame not in sent:
                sent[frame] = stamp
                stages["acquire_end_to_first_host_wire"].append(stamp - physical[frame][1])
                if frame in published:
                    stages["publish_to_first_host_wire"].append(stamp - published[frame])
                if frame in normal_frames:
                    normal_supply["acquire_end_to_first_host_wire"].append(stamp - physical[frame][1])
                if frame == focus:
                    focused["host_wire_ns"] = stamp
                    focused["acquire_end_to_first_host_wire"] = stamp - physical[frame][1]
    receipt_times = trial / "native-receipt-timing.csv"
    if receipt_times.exists():
        for row in rows(receipt_times):
            frame, read, settle, settled = (int(row[k]) for k in ("frame", "read_ns", "settle_begin_ns", "settle_end_ns"))
            if frame in published:
                # The store can become visible on another core before UE reads
                # the clock following its publish. Retain that overlap explicitly.
                if read >= published[frame]:
                    stages["publish_to_host_read"].append(read - published[frame])
                    if frame in normal_frames:
                        normal_supply["publish_to_host_read"].append(read - published[frame])
                else:
                    publication_overlaps += 1
                if frame == focus:
                    focused.update(host_read_ns=read, publish_to_host_read=read - published[frame],
                                   host_settle_ns=settled-settle)
            stages["read_to_settle_begin"].append(settle - read)
            stages["settle_receipt"].append(settled - settle)
            if frame in sent:
                stages["settled_to_first_host_wire"].append(sent[frame] - settled)
    seen = set()
    final_nx_bus = None
    for row in rows(run / "nx/carla-sensors.csv"):
        frame = int(row["frame"])
        final_nx_bus = float(row["bus_v"])
        if frame in seen:
            continue
        seen.add(frame)
        arrived = int(row["received_ns"])
        low, high = clock.bounds(sent[frame])
        stages["host_wire_to_nx_decode_upper"].append(arrived - low)
        stages["host_wire_to_nx_decode_lower"].append(max(0, arrived - high))
        if frame in normal_frames:
            normal_supply["acquire_end_to_nx_decode_upper"].append(arrived-clock.bounds(physical[frame][1])[0])
            normal_supply["host_wire_to_nx_decode_upper"].append(arrived-low)
        if frame == focus:
            focused.update(nx_received_ns=arrived, host_wire_to_nx_decode_bounds_ns=[max(0, arrived-high), arrived-low])
        source = clock.source(physical[frame][0])
        source_frames[source] = arrived
        physical_by_source[source] = frame

    starts = [lo for lo, _ in normal_ranges]
    missing = Counter()
    for role, key in (("drive", "wheel"), ("power", "hv"), ("bms", "battery")):
        consumed = set()
        for row in rows(run / f"nx/rear-1-{role}.carla-input.csv"):
            release, source = int(row["release_ns"]), int(row[key])
            if source in source_frames and source not in consumed:
                consumed.add(source)
                decode_to_release = release - source_frames[source]
                stages["nx_decode_to_first_" + role].append(decode_to_release)
                if role == "drive":
                    frame = physical_by_source[source]
                    low, high = clock.bounds(physical[frame][1])
                    if frame in normal_frames:
                        normal_supply["nx_decode_to_first_drive"].append(decode_to_release)
                        normal_supply["acquire_end_to_first_drive_upper"].append(release-low)
                    if frame == focus:
                        focused.update(first_drive_release_ns=release, nx_decode_to_first_drive=decode_to_release,
                                       acquire_end_to_first_drive_bounds_ns=[release-high, release-low])
            if role == "drive":
                i = bisect_right(starts, release) - 1
                for signal in ("wheel", "hv", "dependency"):
                    stamp = int(row[signal])
                    if not stamp:
                        missing[signal] += 1
                    else:
                        ages["all_" + signal].append(release - stamp)
                        if i >= 0 and release <= normal_ranges[i][1]:
                            ages["normal_" + signal].append(release - stamp)
    for key, samples in {**stages, **ages}.items():
        if samples and min(samples) < 0:
            raise ValueError(f"negative {key} duration {min(samples)} in {run.name}")

    shadow = run / "shadow-delivery.json"
    integrity = load(run / "journal-audit.json")
    audit = load(run / "integrated-audit.json")
    worst = max(gaps, key=lambda g: g["gap_ms"])
    power = trial / "native-terminal-power.csv"
    power_end = None
    if power.is_file():
        for decision in rows(power):
            power_end = decision
    hashes = {}
    for name in ("trial/trace.jsonl", "trial/native-ev.sqlite", "trial/native-wire.bin",
                 "trial/native-clock.csv", "trial/native-receipt-timing.csv", "trial/native-first-boundary.csv",
                 "trial/shadow-pairs.jsonl", "trial/shadow-observations.jsonl", "runtime/server.log",
                 "nx/carla-wire.bin", "nx/carla-clock.csv", "nx/carla-sensors.csv", "nx/rear-1-drive.carla-input.csv"):
        if (run / name).is_file():
            hashes[name] = file_hash(run / name)
    artifacts = {}
    for name in ("install", "restore"):
        path = run.parent / (run.name + "." + name)
        if path.exists():
            artifacts[name] = load(path)["sha256"]
    for name in ("host-sha256", "nx-sha256"):
        path = run.parent / (run.name + "." + name)
        if path.exists():
            artifacts[name] = path.read_text().split()[0]
    return dict(run=run.name, raw_sha256=hashes, binaries=artifacts, step_ns=result["model_step_ns"], hv_dependency_ns=result["hv_dependency_ns"],
                frames=result["completed_physics"], solver_sample_counts=solver_counts, modes=modes,
                skipped_releases=result["skipped_wall_releases"], frame_discontinuities=skips,
                acquire_end_gap_ms=distribution([g["gap_ms"] for g in gaps]),
                normal_pair_gap_ms=distribution([g["gap_ms"] for g in gaps if g["mode"] == g["previous_mode"] == "normal"]),
                gaps_over_ms={str(limit): sum(g["gap_ms"] > limit for g in gaps) for limit in (15, 20, 30)},
                post_exposure_offset_for_gaps_over_20=dict(Counter(
                    str((g["frame"]-min(exposures)) % 10) for g in gaps if exposures and g["gap_ms"] > 20)),
                worst_gap=worst, host_counters_at_worst=host_counters(run, physical[worst["frame"]][1]),
                publication_read_stamp_overlaps=publication_overlaps, terminal_power_last=power_end, first_nx_protection=fault,
                nearby_physics=fault_window, first_drive_fault=audit.get("first_drive_fault"),
                stage_ms={k: summary(v) for k, v in stages.items()}, drive_age_ms={k: summary(v) for k, v in ages.items()},
                normal_supply_ms={k: summary(v) for k, v in normal_supply.items()},
                normal_receipt_bytes=distribution(receipt_bytes),
                compact_wall_receipt=result["binding"].get("compact_wall_receipt"),
                focused_frame=dict(frame=focus, **focused) if focus is not None else None,
                drive_missing_stamp=missing, longest_normal_ms=longest / 1e6, band_ms=verdict["band_ms"],
                route=load(run / "route-audit.json"), native_exit=result["native_exit"], normal_stop=verdict["stop"], joint=verdict["joint"], exit=load(run / "exits.json"),
                end_ack="matching final settlement and EndAck" not in verdict["errors"],
                journal=integrity["journal"], expired=integrity["expired"], wal=verdict["wal"],
                outcomes=verdict["outcomes"], errors=verdict["errors"],
                final_nx_bus_v=final_nx_bus, first_host_protection=first_host,
                first_host_predicate=next(rows(trial / "native-first-boundary.csv"), None)
                    if (trial / "native-first-boundary.csv").exists() else None,
                distinct_image_hashes={k: len(v) for k, v in image_hashes.items()},
                camera=camera_timing(run, late_pumps, physical), shadow=load(shadow) if shadow.exists() else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--frame", type=int)
    parser.add_argument("--game-thread-only", action="store_true", help="read retained UE traces without an integrated verdict")
    args = parser.parse_args()
    audit = measure_game_thread if args.game_thread_only else measure
    print(json.dumps([audit(run, args.frame) for run in args.runs], indent=2))
