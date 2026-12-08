"""Join retained NX Outputs, Host publications and UE receipts around a physical frame."""
import argparse
import csv
import json
from pathlib import Path
import struct

from audit_integrated import admitted, proof_bytes, records, sent_observations
from clock_profile import Profile
from release_windows import changed_ingress
from timing_contract import MS, PERIOD, packet_limits


def read_frames(spool, binding, first, last):
    base = int(binding["frame"])
    if not base < first <= last:
        raise ValueError("window must start after the binding frame")
    rows = []
    with (spool / "receipt.idx").open("rb") as index, (spool / "receipt").open("rb") as data:
        index.seek((first - base - 1) * 16)
        for frame in range(first, last + 1):
            offset, size = struct.unpack("=QQ", index.read(16))
            if not 0 < size <= 1048576:
                raise ValueError("invalid receipt size")
            data.seek(offset)
            row = json.loads(data.read(size))
            if (int(row["frame"]) != frame or row["physics_generation"] != binding["physics"]["generation"]
                    or any(row[k] != binding[k] for k in ("session", "actor", "run"))):
                raise ValueError("receipt identity mismatch")
            rows.append(row)
    return rows


def stages(clock, expiry, observed, at, span, generation=None):
    generation = clock.count(at) if generation is None else generation
    upper = clock.bounds(at, generation)[1]
    # ReceiverNow adds positive clock-uncertainty growth across the preview.
    end = max(upper + span, clock.bounds(at + span, generation)[1])
    return dict(at_host_ns=at, clock_generation=generation, preview_slack_ns=expiry - 1 - end,
                observation_slack_ns=observed + 4 * MS - upper)


def inspect(run, first, last):
    trial, spool = run / "trial", run / "engine-spool"
    result = json.loads((trial / "result.json").read_text())
    binding = result["binding"]
    reserve = int(binding["wall_preview_reserve_ns"])
    if int(binding["model_step_ns"]) != PERIOD or reserve != 2 * MS:
        raise ValueError("unexpected timing contract")
    span = PERIOD + reserve
    receipts = read_frames(spool, binding, first, last)
    start = int(receipts[0]["wall_release_ns"]) - PERIOD
    end = int(receipts[-1]["wall_applied_ns"])
    clock = Profile(run)
    ingress = changed_ingress(spool)
    wheels, outputs, by_observed, host_bytes = {}, {}, {}, {}
    for (kind, seq), stamp, raw in records(trial / "native-wire.bin", binding):
        if stamp > end:
            break
        if kind == 3:
            _, samples, _ = sent_observations(raw)
            source, value = samples[3]
            wheels[clock.source(source)] = value
            continue
        if stamp < start:
            continue
        observed, flags, packets, _ = proof_bytes(raw)
        if observed in by_observed:
            raise ValueError("ambiguous output observation")
        by_observed[observed] = seq
        host_bytes[seq] = raw
        row = outputs[seq] = dict(sequence=seq, observed_nx_ns=observed, normal=bool(flags[1]),
                                  wire_host_ns=stamp, publications=[])
        if not row["normal"]:
            continue
        commands, limits, _, _ = packet_limits(tuple(packets))
        expiry = min(limits.values())
        proof = dict(actual=packets[:3], commands=packets[3:6], release=packets[6:14],
                     credit=packets[14:21], permission=packets[-1])
        low, high = clock.bounds(stamp)
        witness = max(observed, low)
        try:
            if observed > high:
                raise ValueError("observation after clock upper bound")
            admitted(proof, flags, witness, witness, int(binding["application"]), wheels)
            reason = None
        except ValueError as error:
            reason = str(error)
        row.update(expiry_nx_ns=expiry, limiting=[k for k, v in limits.items() if v == expiry],
                   commands=commands, wire_shape_error=reason, wire=stages(clock, expiry, observed, stamp, span))
        if observed in ingress:
            at, joined, accepted = ingress[observed]
            if at < stamp or joined != packets[:3] + [packets[-1]]:
                raise ValueError("ingress packet mismatch")
            row["ingress"] = dict(**stages(clock, expiry, observed, at, span), accepted=bool(accepted))
    if not outputs:
        raise ValueError("no Outputs in physical window")
    last_seq = max(outputs)
    for (kind, seq), sent, raw in records(run / "nx/carla-wire.bin", binding):
        if kind != 4:
            continue
        if seq > last_seq:
            break
        if seq not in outputs:
            continue
        if raw != host_bytes[seq]:
            raise ValueError("NX and Host wire bytes differ")
        row = outputs[seq]
        low, high = clock.bounds(row["wire_host_ns"])
        if high < sent:
            raise ValueError("wire capture violates causal order")
        row.update(wire_nx_ns=sent, wire_transit_bounds_ns=[max(0, low - sent), high - sent])
        if row["normal"]:
            row["nx_preview_slack_ns"] = row["expiry_nx_ns"] - 1 - sent - span
    if any("wire_nx_ns" not in row for row in outputs.values()):
        raise ValueError("missing NX output")
    with (trial / "native-publication.csv").open() as stream:
        for item in csv.DictReader(stream):
            seq = int(item["sequence"])
            if seq not in outputs:
                continue
            row = outputs[seq]
            observed = row["observed_nx_ns"]
            received, begin, finish = (int(item[k]) for k in ("received_host", "publish_begin_host", "publish_end_host"))
            if int(item["observed_nx"]) != observed or not received <= row["wire_host_ns"] <= begin <= finish:
                raise ValueError("Host publication identity or ordering")
            publication = dict(received_host_ns=received, begin_host_ns=begin, end_host_ns=finish)
            if row["normal"]:
                for label, at in (("received", received), ("publish_begin", begin), ("published", finish)):
                    publication[label] = stages(clock, row["expiry_nx_ns"], observed, at, span)
            row["publications"].append(publication)

    frames = []
    with (trial / "native-brake.csv").open() as stream:
        brake = next(csv.DictReader(stream), None)
    for receipt in receipts:
        state = receipt["original_actual"]
        frame = int(receipt["frame"])
        due, applied = (int(receipt[k]) for k in ("wall_release_ns", "wall_applied_ns"))
        first_obs = int(receipt["wall_first_due_observed_nx"])
        pump = int(receipt["wall_first_due_pump_ns"])
        first_seq = by_observed.get(first_obs)
        if pump and (first_seq is None or not due <= pump <= applied):
            raise ValueError("first due pump not reconciled")
        out = dict(frame=frame, due_host_ns=due, first_pump_host_ns=pump, first_pump_sequence=first_seq,
                   applied_host_ns=applied, velocity_mps=receipt["physics"]["body_forward_velocity_m_s"])
        if pump and outputs[first_seq]["normal"]:
            out["first_pump"] = stages(clock, outputs[first_seq]["expiry_nx_ns"], first_obs, pump, span)
        if state["admitted_actual"]["normal"]:
            proof = state["native"]
            observed = int(proof["observed_ns"])
            seq = by_observed[observed]
            row = outputs[seq]
            _, flags, packets, _ = proof_bytes(host_bytes[seq])
            actual_packets = [*proof["actual"], *proof["commands"], *proof["release"], *proof["credit"], proof["permission"]]
            if (flags != tuple(map(int, (proof["enable_ns"], proof["normal"], proof["service_mask"],
                                         proof["credit_mask"], proof["release_mask"]))) or packets != actual_packets
                    or row["expiry_nx_ns"] != int(receipt["original_nx_expiry"])):
                raise ValueError("physical proof or original expiry mismatch")
            selected, admission, staged = (int(receipt[k]) for k in
                                          ("wall_selected_pump_ns", "wall_stage_admission_ns", "wall_staged_ns"))
            cap = int(receipt["clock_applied_cap_ns"])
            stage_gen, apply_gen, cap_gen = (int(receipt[k]) for k in
                                            ("clock_stage_generation", "clock_generation", "clock_cap_generation"))
            if (not 0 < stage_gen <= apply_gen <= clock.count(applied) or stage_gen > clock.count(admission)
                    or not 0 < cap_gen <= apply_gen or cap != clock.first(row["expiry_nx_ns"], cap_gen)
                    or clock.bounds(applied, apply_gen) != (int(receipt["nx_apply_earliest_ns"]),
                                                           int(receipt["nx_apply_latest_ns"]))):
                raise ValueError("physical clock certificate mismatch")
            if not row["publications"] or not pump <= selected <= admission <= staged <= applied < cap - PERIOD:
                raise ValueError("selected physical chronology")
            out.update(selected_sequence=seq, selected_pump_host_ns=selected, staged_host_ns=staged,
                       admission=stages(clock, row["expiry_nx_ns"], observed, admission, span, stage_gen),
                       applied_cap_host_ns=cap, physical_step_slack_ns=cap - 1 - applied - PERIOD)
            if out["admission"]["preview_slack_ns"] < 0 or out["admission"]["observation_slack_ns"] < 0:
                raise ValueError("negative normal admission slack")
        elif "host_protection_selected_ns" in state:
            trip = int(state["host_protection_selected_ns"])
            if not brake or int(brake["selected"]) != trip or trip > applied:
                raise ValueError("first Host brake and UE receipt disagree")
            out["host_brake_ns"] = trip
        frames.append(out)
    return dict(run=run.name, binding=binding["run"], span_ns=span, wire_window_host_ns=[start, end],
                frames=frames, outputs=list(outputs.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("first_frame", type=int)
    parser.add_argument("last_frame", type=int)
    args = parser.parse_args()
    print(json.dumps(inspect(args.run, args.first_frame, args.last_frame), indent=2))
