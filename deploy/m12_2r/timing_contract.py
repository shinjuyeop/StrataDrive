"""Replay NX whole-interval authority at Host capture times. Input files are read-only."""

import argparse
from functools import lru_cache
from collections import Counter, defaultdict
from bisect import bisect_right
import csv
import json
from pathlib import Path
import statistics
import struct

from clock_profile import Profile
from audit_integrated import (
    HEADER,
    admitted,
    drive_fault,
    frame,
    nx_wire,
    proof_bytes,
    records,
    sent_observations,
)

MS = 1_000_000
PERIOD = 10 * MS
LEAVES = ("front-1-steering", "front-1-brake", "rear-1-drive")


def read_csv(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    with path.open("x") as stream:
        if rows:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)


@lru_cache(maxsize=256)
def packet_limits(packets):
    """All times NX monotonic. Convert inclusive integer-ns limits to exclusive."""
    limits, commands = {}, []
    for i, leaf in enumerate(LEAVES):
        actual = frame(nx_wire(packets[i], int(i == 2), 7, 9), i, True)
        cmd = nx_wire(packets[3 + i], int(i == 2), i + 2, 5)
        _, token, sent, transport_due, _ = cmd.get("IQQQI")
        actuator = frame(cmd, i, False)
        cmd.get("B")
        _, parent_seq, parent, parent_expiry, *_ = cmd.get("IIQQdddB")
        dep, expiry = cmd.get("QQ")
        for name, at in (
            ("actual", actual["source"] + 30 * MS + 1),
            ("command", expiry),
            ("root", parent_expiry),
            ("root_age", parent + 30 * MS + 1),
            ("command_age", actuator["source"] + 30 * MS + 1),
            ("input", dep + 70 * MS + 1),
        ):
            limits[leaf + "." + name] = at
        commands.append(
            dict(
                leaf=leaf,
                sequence=actuator["seq"],
                root_sequence=parent_seq,
                root_nx=parent,
                root_expiry_nx=parent_expiry,
                command_nx=actuator["source"],
                expiry_nx=expiry,
                dependency_nx=dep,
                token=token,
                command_envelope_sent_nx=sent,
                transport_deadline_nx=transport_due,
                actual_nx=actual["source"],
                actual_sequence=actual["seq"],
                actual_causal=actual["causal"],
            )
        )
    limits.update(
        wheel=actual["wheel_source"] + 30 * MS + 1,
        capability=actual["capability_source"] + 30 * MS + 1,
        capability_dependency=actual["oldest"] + 70 * MS + 1,
    )
    grant = nx_wire(packets[-1], 1, 4, 5)
    grant.get("IQQQI")
    grant.get("B")
    grant.get("IBBB")
    data = grant.take(64)
    power, dependency, expiry = struct.unpack_from("<3Q", data, 36)
    (source,) = struct.unpack_from("<Q", data, 12)
    grant.get("BB")
    _, _, parent, parent_end = grant.get("IIQQ")
    limits.update(
        grant=expiry,
        grant_source=source + 50 * MS + 1,
        grant_root=parent_end,
        grant_root_age=parent + 50 * MS + 1,
        grant_dependency=dependency + 70 * MS + 1,
    )
    for i, raw in enumerate(packets[14:21]):
        cred = nx_wire(raw, 7, i, 2)
        cred.get("IQQQQ")
        limits["credit" + str(i)] = cred.get("IQQ")[2]
    return commands, limits, power, actual["wheel_source"]


def phase_replay(rows, delay):
    # Apply a counterfactual delay to an unchanged sequence of genuine proofs.
    # Never extrapolate new wheels from a counterfactual physical trajectory.
    if not rows:
        return {}
    arrivals = [r["arrival_host"] + delay for r in rows]
    start, stop = arrivals[0], arrivals[-1]
    result = {}
    for phase in range(10):
        hits = total = 0
        for t in range(start + phase * MS, stop, PERIOD):
            i = bisect_right(arrivals, t) - 1
            r = rows[i]
            total += 1
            hits += r["shape_valid"] and t < r["last_start_exclusive_host"]
        result[phase] = [hits, total]
    return result


def analyze(run, out):
    trial, nx = run / "trial", run / "nx"
    meta = json.loads((trial / "result.json").read_text())
    bind = meta["binding"]
    traces = [json.loads(line)["receipt"] for line in (trial / "trace.jsonl").read_text().splitlines()]
    applied = {
        int(r["original_actual"]["native"]["observed_ns"]): r
        for r in traces
        if "native" in r["original_actual"]
    }
    local = [r for r in traces if "host_protection_selected_ns" in r["original_actual"]]
    host = list(records(trial / "native-wire.bin", bind))
    board = {k: (t, b) for k, t, b in records(nx / "carla-wire.bin", bind)}
    clock=Profile(run)
    wheel_originals={}
    wheels, sensor = {}, {}
    for key, t, b in host:
        if key[0] == 3:
            _, values, _ = sent_observations(b)
            at, value = values[3]
            projected=clock.source(at)
            wheels[projected] = value
            wheel_originals[projected]=at
            if key in board:
                nx_t, original = board[key]
                if original != b:
                    raise ValueError("sensor bytes")
                sensor.setdefault(projected, (t, nx_t))
    events = json.loads((trial / "events.json").read_text())
    reserve = next(
        int(x["response"]["wall_preview_reserve_ns"]) for x in events if x["op"] == "wall_status"
    )
    speed = {
        int(r["deadline"]): (int(r["ns"]), int(r["value"]))
        for r in read_csv(nx / "central-1.events.csv")
        if r["event"] == "carla-speed-request"
    }
    acceptance = {
        (leaf, int(r["source"])): (int(r["value"]), int(r["ns"]))
        for leaf in LEAVES
        for r in read_csv(nx / (leaf + ".leaf-events.csv"))
        if r["event"] == "valid-input" and r["detail"] == "1"
    }
    zone = {
        (z, int(r["payload_source"])): int(r["ns"])
        for z in ("front-1", "rear-1")
        for r in read_csv(nx / (z + ".transport.csv"))
        if r["event"] == "zone-received" and r["operation"] == "3"
    }
    leaf_inputs = {
        int(r["wheel"]): int(r["release_ns"])
        for r in reversed(read_csv(nx / "rear-1-drive.carla-input.csv"))
    }
    zone_tx = {}
    can_rx = {}
    output = defaultdict(list)
    for leaf in LEAVES:
        slot = LEAVES.index(leaf) + 2
        zone_file = nx / (leaf.rsplit("-", 1)[0] + ".transport.csv")
        for r in read_csv(zone_file):
            if r["event"] == "socketcan-command-sent" and int(r["peer"]) == slot:
                zone_tx[leaf, int(r["token"]), int(r["payload_source"])] = int(r["ns"])
        for r in read_csv(nx / (leaf + ".transport.csv")):
            key = leaf, int(r["token"]), int(r["payload_source"])
            if r["event"] == "socketcan-command-received":
                can_rx[key] = int(r["ns"])
            elif r["event"] == "leaf-output-published" and r["decision"] == "1":
                output[key].append(int(r["ns"]))
    sdk = defaultdict(list)
    for name in ("central-1", "rear-1", "front-1"):
        for r in read_csv(nx / (name + ".sdk-api.csv")):
            if r["event"] not in ("send-begin", "rx-queued"):
                continue
            sdk[name, r["event"], int(r["bytes"]), int(r["crc"])].append(int(r["ns"]))

    def sdk_event(owner, event, packet, source, observed):
        data = bytes.fromhex(packet)
        candidates = [
            t
            for t in sdk[owner, event, len(data), int.from_bytes(data[-4:], "little")]
            if source <= t <= observed
        ]
        return candidates[0] if len(candidates) == 1 else None

    rows, paths, ideal = [], [], []
    seen_commands = set()
    for key, arrival, b in host:
        if key[0] != 4:
            continue
        sent, original = board[key]
        if original != b:
            raise ValueError("NX proof bytes")
        observed, flags, packets, _ = proof_bytes(b)
        if not flags[1]:
            continue
        cmds, limits, power, wheel = packet_limits(tuple(packets))
        limiting = min(limits.values())
        proof = dict(
            actual=packets[:3],
            commands=packets[3:6],
            release=packets[6:14],
            credit=packets[14:21],
            permission=packets[-1],
        )
        n=clock.count(arrival)
        lower,upper=clock.bounds(arrival,n)
        low,high=lower-arrival,upper-arrival
        future_upper=clock.bounds(arrival+PERIOD+reserve,n)[1]
        now = max(observed, lower)
        # A zero-length probe isolates non-time prerequisites. Missing validity
        # at capture conservatively remains ineligible in the phase replay.
        try:
            admitted(proof, flags, now, now, int(bind["application"]), wheels)
            valid = observed <= arrival + high
        except ValueError:
            valid = False
        applied_row = applied.get(observed, {})
        gate_nx = stage_first = stage_last = None
        if applied_row:
            admission = applied_row["original_actual"]["admitted_actual"]
            gate_nx = int(admission["command_checked_through_ns"]) - PERIOD
            # received_clock clamps the lower endpoint at the NX assembly stamp.
            # Once clamped, the original Host stage time is only an interval.
            stage_first = max(arrival, gate_nx - (high if gate_nx == observed else low))
            stage_last = min(int(applied_row["wall_applied_ns"]), gate_nx - low)
            if clock.dynamic:
                stage_first=stage_last=int(applied_row["wall_stage_admission_ns"])
                generation=int(applied_row["clock_stage_generation"])
                start,finish=clock.bounds(stage_first,generation)
                if not (arrival<=stage_first<=int(applied_row["wall_applied_ns"]) and observed<=finish and
                        gate_nx==max(start,observed) and 0<generation<=clock.count(stage_first)):
                    raise ValueError("stage generation or causal receiver bound")
            if gate_nx < observed or stage_first > stage_last:
                raise ValueError("stage clock disagrees with received proof or physical apply")
        rows.append(
            dict(
                proof=key[1],
                assembled_nx=observed,
                published_nx=sent,
                accepted_gate_nx=gate_nx,
                stage_earliest_host=stage_first,
                stage_latest_host=stage_last,
                arrival_host=arrival,
                nx_lower=arrival + low,
                nx_upper=arrival + high,
                conservative_end_nx=future_upper,
                limiting="|".join(k for k, v in limits.items() if v == limiting),
                margin_ns=limiting - 1 - future_upper,
                selected_margin_ns=(limiting-1-clock.bounds(stage_last+PERIOD+reserve, int(applied_row.get("clock_stage_generation",0)))[1]) if applied_row else None,
                shape_valid=valid,
                last_start_exclusive_host=min(
                    clock.first(limiting,n)-PERIOD-reserve, clock.first(observed+4*MS+1,n)
                ),
                frame=applied_row.get("frame"),
                apply_host=applied_row.get("wall_applied_ns"),
                **limits,
            )
        )
        ideal.append(
            dict(
                arrival_host=sent,
                shape_valid=valid,
                last_start_exclusive_host=min(limiting - PERIOD - reserve, observed + 4 * MS + 1),
            )
        )
        for i, c in enumerate(cmds):
            seen_commands.add((c["leaf"], c["sequence"]))
            zone_name = c["leaf"].rsplit("-", 1)[0]
            emitted = sdk_event(zone_name, "send-begin", packets[i], c["actual_nx"], observed)
            arrived = sdk_event("central-1", "rx-queued", packets[i], c["actual_nx"], observed)
            identity = c["leaf"], c["token"], c["command_nx"]
            outputs = [t for t in output[identity] if c["actual_nx"] <= t <= (emitted or observed)]
            execution, root_wheel = speed.get(c["root_expiry_nx"], (None, None))
            begin, accept = acceptance.get((c["leaf"], c["command_nx"]), (None, None))
            paths.append(
                dict(
                    proof=key[1],
                    **c,
                    wheel_acquired_host=wheel_originals[wheel],
                    actual_sent_host=sensor[wheel][0],
                    actual_received_nx=sensor[wheel][1],
                    wheel_leaf_release_nx=leaf_inputs.get(wheel),
                    zone_can_command_tx_nx=zone_tx.get(identity),
                    leaf_can_command_rx_nx=can_rx.get(identity),
                    unique_leaf_output_publish_nx=outputs[0] if len(outputs) == 1 else None,
                    zone_actual_send_nx=emitted,
                    central_sdk_rx_nx=arrived,
                    central_accept_by_nx=observed,
                    power_source_nx=power,
                    root_emit_nx=execution,
                    root_input_wheel_nx=root_wheel,
                    zone_received_nx=zone.get((c["leaf"].rsplit("-", 1)[0], c["command_nx"])),
                    leaf_receive_begin_nx=begin,
                    leaf_accept_nx=accept,
                    command_valid_ns=c["expiry_nx"] - c["command_nx"],
                    remaining_at_host_ns=c["expiry_nx"] - arrival - high,
                    proof_assembled_nx=observed,
                    proof_received_host=arrival,
                    frame=applied_row.get("frame"),
                    apply_host=applied_row.get("wall_applied_ns"),
                )
            )
    write_csv(out / "proof.csv", rows)
    write_csv(out / "commands.csv", paths)
    # Include batches that never made a complete normal proof on the Host.
    latest = {}
    for c in paths:
        latest.setdefault((c["command_nx"], c["leaf"]), c)
    dispatched = []
    for row in read_csv(nx / "central-1.transport.csv"):
        if row["event"] != "central-enqueued" or row["operation"] != "3":
            continue
        command = int(row["payload_source"])
        for leaf in LEAVES[:2] if row["peer"] == "0" else LEAVES[2:]:
            matched = latest.get((command, leaf), {})
            dispatched.append(
                dict(
                    leaf=leaf,
                    token=row["token"],
                    root_nx=row["original_source"],
                    command_nx=command,
                    expiry_nx=row["inner_deadline"],
                    dispatch_nx=row["ns"],
                    zone_received_nx=zone.get((leaf.rsplit("-", 1)[0], command)),
                    leaf_accepted_nx=acceptance.get((leaf, command), (None, None))[1],
                    first_host_proof=matched.get("proof"),
                )
            )
    write_csv(out / "dispatched.csv", dispatched)
    faults = sorted(
        (int(r["ns"]), z, r["event"], r["decision"])
        for z in ("rear-1", "front-1")
        for r in read_csv(nx / (z + ".transport.csv"))
        if r["event"] == "gateway-protection"
    )
    t = [e["wall_ns"] for e in events]
    normal = [r for r in traces if r["original_actual"]["admitted_actual"]["normal"]]
    ages = [(r["nx_upper"] - r["assembled_nx"]) / MS for r in rows]
    margins = [r["margin_ns"] / MS for r in rows]
    figrows = [
        ((r["arrival_host"] - rows[0]["arrival_host"]) / MS, r["margin_ns"] / MS, bool(r["frame"]))
        for r in rows
    ]
    local_first = local[0] if local else {}
    pressure_at = next(
        (
            int(r["wall_applied_ns"])
            for r in local
            if r["original_actual"]["admitted_actual"]["pressure_pa"] >= 1_000_000
        ),
        None,
    )
    selected = int(local_first.get("original_actual", {}).get("host_protection_selected_ns", 0))
    band_begin = None
    longest_band = 0
    for r in normal:
        applied_at = int(r["wall_applied_ns"])
        if 0.45 <= r["physics"]["body_forward_velocity_m_s"] <= 0.55:
            band_begin = band_begin or applied_at
            longest_band = max(longest_band, applied_at - band_begin)
        else:
            band_begin = None
    actual_ages = [
        (int(r["wall_applied_ns"]) - int(r["original_actual"]["admitted_actual"]["oldest_actuator_ns"]))
        / MS
        for r in normal
    ]
    pressure = [r["original_actual"]["admitted_actual"]["pressure_pa"] for r in normal]
    gate_events = read_csv(nx / "central-1.events.csv")
    stop_at = next((int(e["ns"]) for e in gate_events if e["event"] == "normal-stop-requested"), None)
    tail = normal[-1] if normal else None
    motion = dict(
        peak_forward_mps=max((r["physics"]["body_forward_velocity_m_s"] for r in normal), default=0),
        last_normal_forward_mps=tail["physics"]["body_forward_velocity_m_s"] if tail else None,
        longest_normal_body_band_ms=longest_band / MS,
        peak_normal_pressure_pa=max(pressure, default=0),
        normal_actual_age_upper_max_ms=max(actual_ages, default=None),
        normal_stop_request_nx=stop_at,
        last_normal_after_stop_lower_ms=(clock.bounds(int(tail["wall_applied_ns"]))[0] - stop_at) / MS
        if tail and stop_at
        else None,
        last_normal_after_stop_upper_ms=(clock.bounds(int(tail["wall_applied_ns"]))[1] - stop_at) / MS
        if tail and stop_at
        else None,
    )
    summary = dict(
        motion=motion,
        normal_commands_seen=len(seen_commands),
        brake_selected_host=selected or None,
        first_brake_apply_host=local_first.get("wall_applied_ns"),
        first_1mpa_host=pressure_at,
        first_1mpa_after_selection_ms=(pressure_at - selected) / MS if pressure_at else None,
        ideal_zero_bridge_transfer_phase_replay=phase_replay(ideal, 0),
        frames=len(traces),
        normal=len(normal),
        host_brake=len(local),
        clock_width_ns=max((r["nx_upper"]-r["nx_lower"] for r in rows),default=None),
        full_bind_close_ratio=len(traces) * PERIOD / (max(t) - min(t)),
        first_gateway_events=faults[:2],
        drive_fault=drive_fault(nx),
        proofs=len(rows),
        positive_span=sum(r["margin_ns"] >= 0 for r in rows),
        median_margin_ms=statistics.median(margins) if margins else None,
        median_assembly_age_upper_ms=statistics.median(ages) if ages else None,
        limits=Counter(r["limiting"] for r in rows),
        original_sequence_phase_replay={str(d): phase_replay(rows, d * MS) for d in (0, 1, 2)},
    )
    (out / "timing.json").write_text(json.dumps(summary, indent=2) + "\n")
    return figrows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    args.output.mkdir(parents=True, exist_ok=False)
    fig, axes = plt.subplots(len(args.runs), 1, figsize=(10, 2.6 * len(args.runs)), squeeze=False)
    zoom, panels = plt.subplots(len(args.runs), 1, figsize=(10, 2.6 * len(args.runs)), squeeze=False)
    for ax, panel, run in zip(axes[:, 0], panels[:, 0], args.runs):
        directory = args.output / run.name
        directory.mkdir()
        points = analyze(run, directory)
        if points:
            x, y, used = zip(*points)
            ax.plot(x, y, lw=0.8, label="NX proof at Host")
            ax.scatter(
                [a for a, b, c in points if c],
                [b for a, b, c in points if c],
                s=12,
                color="darkgreen",
                label="Later applied",
            )
            last_used = max((a for a, b, c in points if c), default=x[0])
            close = [(a - last_used, b, c) for a, b, c in points if last_used - 35 <= a <= last_used + 35]
            panel.plot([a for a, b, c in close], [b for a, b, c in close], lw=0.8)
            panel.scatter(
                [a for a, b, c in close if c], [b for a, b, c in close if c], s=14, color="darkgreen"
            )
        panel.axhline(0, color="darkred", lw=0.7)
        panel.set_title(run.name, loc="left")
        panel.set_ylabel("Margin (ms)")
        ax.axhline(0, color="darkred", lw=0.7)
        ax.set_title(run.name, loc="left")
        ax.set_ylabel("Margin (ms)")
        if points:
            ax.legend(loc="lower left", fontsize=8)
    axes[-1, 0].set_xlabel("Host time since first normal candidate (ms)")
    panels[-1, 0].set_xlabel("Host ms from last applied candidate (first candidate when none applied)")
    zoom.tight_layout()
    zoom.savefig(args.output / "last-admission.png", dpi=155)
    fig.tight_layout()
    fig.savefig(args.output / "admission-margin.png", dpi=155)
