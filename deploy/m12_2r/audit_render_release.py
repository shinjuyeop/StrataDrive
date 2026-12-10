"""Join missed CARLA releases, render waits and byte-matched NX Outputs."""
import argparse
import json
import re
from itertools import pairwise
from pathlib import Path

from audit_host_supply import calls_within, file_hash, load, read_engine_calls
from audit_integrated import proof_bytes, records
from clock_profile import Profile
from command_supply import distribution, receipts
from frame_authority import stages
from timing_contract import MS, PERIOD, packet_limits


def overlaps(start, end, lower, upper):
    return start < upper and lower < end


def render_events(path):
    capture = re.compile(r"M12_CAPTURE (rgb|depth) (\d+) ((?:\d+ ){4}\d+)")
    vulkan = re.compile(r"M12_VULKAN (\w+) (\d+) (\d+) (\d+) (\d+)")
    flush = re.compile(r"M12_FLUSH_CALLER (\d+) (\d+) ([01]) (.+) ([0-9a-f]+) (\S+)")
    with path.open(errors="replace") as stream:
        for line in stream:
            if match := capture.fullmatch(line.strip()):
                kind, frame, stamps = match.groups()
                timing = list(map(int, stamps.split()))
                if timing != sorted(timing):
                    raise ValueError(f"camera trace clock order at {frame}")
                yield dict(phase=kind, frame=int(frame), begin_ns=timing[0], end_ns=timing[-1],
                           render_ns=timing[1], copy_ns=timing[2], submitted_ns=timing[3])
            elif match := vulkan.fullmatch(line.strip()):
                phase, tid, start, end, cpu = match.groups()
                tid, start, end, cpu = map(int, (tid, start, end, cpu))
                if not start < end:
                    raise ValueError("invalid Vulkan timing")
                yield dict(phase=phase, tid=tid, begin_ns=start, end_ns=end, cpu_ns=cpu)
            elif match := flush.fullmatch(line.strip()):
                start, end, drain, binary, offset, symbol = match.groups()
                start, end = int(start), int(end)
                if not start < end:
                    raise ValueError("invalid render flush timing")
                yield dict(phase="flush_caller", begin_ns=start, end_ns=end, drain=bool(int(drain)),
                           binary=binary, offset_hex=offset, symbol=symbol)


def measure(run, focus):
    trial = run / "trial"
    result = load(trial / "result.json")
    binding = result["binding"]
    span = int(binding["model_step_ns"]) + int(binding["wall_preview_reserve_ns"])
    if span != 12 * MS or (run / "hv-profile.txt").read_text().strip() != "m12-wall10-joint50-hv70-v1":
        raise ValueError("expected joint 50/70ms qualification with 10ms physics and 2ms reserve")

    receipt_rows = list(receipts(run, binding))
    engine = read_engine_calls(run / "runtime/frame-sync.bin")
    provided = {int(row["frame"]) for row in receipt_rows[1:]}
    if not set(focus) <= provided:
        raise ValueError(f"requested frames missing: {sorted(set(focus) - provided)}")
    focus = set(focus)
    windows = []
    missed = []
    normal = [row for row in receipt_rows if row["original_actual"]["admitted_actual"]["normal"]]
    first_protected_frame = None
    seen_normal = False
    clock = Profile(run)
    for prev, row in pairwise(receipt_rows):
        frame = int(row["frame"])
        prev_frame = int(prev["frame"])
        release = int(row["wall_release_ns"])
        previous = int(prev["wall_release_ns"])
        skipped = max(0, (release - previous) // PERIOD - 1)
        if skipped:
            missed.append(dict(previous_frame=prev_frame, frame=frame, skipped=skipped))
        protected = "host_protection_selected_ns" in row["original_actual"]
        seen_normal = seen_normal or prev["original_actual"]["admitted_actual"]["normal"]
        if first_protected_frame is None and protected and seen_normal:
            first_protected_frame = frame
            focus.add(frame)
        if frame not in focus:
            continue
        start, end = (int(item["physics_acquisition_end_ns"]) for item in (prev, row))
        due_pump = int(row["wall_first_due_pump_ns"])
        stage = int(row.get("wall_stage_admission_ns", 0))
        rejection = next((check for check in row["normal_gate_checks"] if check["reason"]), None)
        nx_times = dict(due_pump=clock.bounds(due_pump))
        if stage:
            nx_times["stage"] = clock.bounds(stage, int(row["clock_stage_generation"]))
        if rejection:
            nx_times["rejection"] = clock.bounds(int(rejection["first"]), int(rejection["generation"]))
        window = dict(frame=frame, previous_frame=prev_frame, skipped_since_previous=skipped,
                      scheduled_release_ns=release, previous_release_ns=previous, first_due_pump_ns=due_pump,
                      stage_ns=stage or None, applied_ns=int(row["wall_applied_ns"]),
                      previous_acquisition_end_ns=start, acquisition_end_ns=end,
                      acquisition_gap_ns=end-start, rejection=rejection,
                      certified_nx_bounds_ns=nx_times,
                      previous_expiry_nx_ns=int(prev.get("original_nx_expiry", 0)) or None,
                      selected_outputs_observation_nx_ns=int(row["original_actual"].get("native", {}).get("observed_ns", 0)) or None,
                      outputs=[], render={})
        for name, index in engine.items():
            calls = calls_within(index, start, end)
            if calls:
                window["render"][name] = calls
        window["render"]["vulkan_and_capture"] = [
            event for event in render_events(run / "runtime/server.log")
            if overlaps(event["begin_ns"], event["end_ns"], start, end)
        ]
        windows.append(window)

    nx_wire = run / "nx/carla-wire.bin"
    host_wire = trial / "native-wire.bin"
    board = (entry for entry in records(nx_wire, binding) if entry[0][0] == 4)
    for (kind, seq), arrival, raw in records(host_wire, binding):
        if kind != 4:
            continue
        peer = next(board, None)
        if peer is None or peer[0] != (kind, seq) or peer[2] != raw:
            raise ValueError(f"Host and NX Outputs differ at {seq}")
        _, sent, _ = peer
        matching = [window for window in windows
                    if window["previous_acquisition_end_ns"] - PERIOD <= arrival < window["acquisition_end_ns"] + PERIOD]
        if not matching:
            continue
        observed, flags, packets, _ = proof_bytes(raw)
        if not flags[1]:
            continue
        commands, limits, _, wheel = packet_limits(tuple(packets))
        expiry = min(limits.values())
        wire_margin = stages(clock, expiry, observed, arrival, span)["preview_slack_ns"]
        for window in matching:
            window["outputs"].append(dict(sequence=seq, observed_nx_ns=observed, sent_nx_ns=sent,
                                         host_arrival_ns=arrival, wheel_source_nx_ns=wheel,
                                         command_sequences=[cmd["sequence"] for cmd in commands],
                                         command_sources_nx_ns=[cmd["command_nx"] for cmd in commands],
                                         command_expiries_nx_ns=[cmd["expiry_nx"] for cmd in commands],
                                         wheel_expiry_nx_ns=limits["wheel"], bms_expiry_nx_ns=limits["grant"],
                                         expiry_nx_ns=expiry, nx_dispatch_margin_ns=expiry-1-sent-span,
                                         host_arrival_margin_ns=wire_margin))
    unmatched_nx_tail = sum(1 for _ in board)
    active_sync = []
    if normal:
        through = int(normal[-1]["physics_acquisition_end_ns"])
        active_sync = calls_within(engine["frame_sync"], int(normal[0]["wall_applied_ns"]), through)
    return dict(run=run.name, frames=len(receipt_rows), normal_frames=len(normal),
                first_protected_frame=first_protected_frame, unmatched_nx_tail=unmatched_nx_tail,
                skipped_wall_releases=result["skipped_wall_releases"], missed_between_receipts=missed,
                normal_render_sync_ms=distribution([call["wall_ns"] for call in active_sync]), windows=windows,
                trace_sha256={"host_wire": file_hash(host_wire), "nx_wire": file_hash(nx_wire),
                              "engine_calls": file_hash(run / "runtime/frame-sync.bin")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--frame", action="append", type=int, default=[])
    args = parser.parse_args()
    print(json.dumps(measure(args.run, args.frame), indent=2))
