"""Compare original ARM64 Plant records to Host physics, solver work and settlement."""
import argparse
import binascii
import csv
import json
import math
import os
from pathlib import Path
import struct
import sys

from clock_profile import Profile
from audit_wall import audit, require
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests/integration/carla"))
from audit_m7_1q_native import frame, wire
from m8_stop_wire import stop_selection

DOMAIN = 0x53444D4F4E4F
HEADER = struct.Struct(">7Q36Q")


def trace_rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def wire_records(stream, binding):
    last = {}
    while head := stream.read(16):
        require(len(head) == 16, "truncated capture time or size")
        stamp, size = struct.unpack("=QQ", head)
        require(HEADER.size <= size <= 16384, "Plant record size")
        offset = stream.tell()
        raw = stream.read(size)
        require(len(raw) == size, "truncated Plant record")
        magic, kind, seq, session, actor, generation, epoch, *uuid = HEADER.unpack_from(raw)
        require(magic == 0x4D313257414C4C01 and kind in (3, 4) and
                (session, actor, generation, epoch) == (int(binding["session"]), int(binding["actor"]),
                int(binding["physics"]["generation"]), int(binding["application"])) and
                bytes(uuid).decode("ascii") == binding["run"], "Plant session scope")
        require(seq > last.get(kind, 0), "Plant sequence regression")
        last[kind] = seq
        yield (kind, seq), stamp, offset, raw


def records(path, binding):
    with path.open("rb") as stream:
        for key, stamp, _, raw in wire_records(stream, binding):
            yield key, stamp, raw


def proof_bytes(raw):
    offset = HEADER.size
    observed, enable, normal, service, credit, release = struct.unpack_from(">6Q", raw, offset)
    offset += 48
    packets = []
    for _ in range(22):
        size, = struct.unpack_from(">Q", raw, offset)
        offset += 8
        require(size <= 512 and offset + size <= len(raw), "owner proof size")
        packets.append(raw[offset:offset + size].hex() or None)
        offset += size
    return observed, (enable, normal, service, credit, release), packets, offset


def sent_observations(raw):
    frame_no, low, _, _ = struct.unpack_from(">QqqQ", raw, HEADER.size)
    offset = HEADER.size + 40  # includes original Plant service timestamp
    samples = []
    for _ in range(3):
        present, = struct.unpack_from(">Q", raw, offset)
        require(present in (0, 1), "sensor optional")
        if present:
            epoch, _, source, measured = struct.unpack_from(">QQQd", raw, offset+8)
            require(epoch == 7, "Host actuator model epoch")
            samples.append((source, measured))
        else:
            samples.append(None)
        offset += 8 + 32*present
    present, value, epoch, sequence, source, dependency = struct.unpack_from(">Qd4Q", raw, offset)
    require(present == 1 and epoch == 7 and sequence == frame_no and source == dependency,
            "outbound physical wheel identity")
    samples.append((source, value))
    offset += 48
    hv_present, = struct.unpack_from(">Q", raw, offset)
    hv = None
    if hv_present:
        _, _, _, epoch, _, acquired, oldest = struct.unpack_from(">d6Q", raw, offset+8)
        require(epoch == 7 and oldest <= acquired, "HV original identity")
        hv = acquired, oldest
    return frame_no, samples, hv


def coil_output(raw, offset):
    words = iter(n for (n,) in struct.iter_unpack(">Q", raw[offset:]))
    coil = None
    for role in range(5):
        if not next(words):
            continue
        epoch, source = next(words), next(words)
        for actuator in range(4):
            present = next(words)
            require(present in (0, 1), "actuator optional")
            if not present:
                continue
            if actuator in (0, 1):
                for _ in range(3):
                    next(words)
            elif actuator == 2:
                next(words)
                next(words)
                if next(words):
                    next(words)
                    next(words)
                next(words)
            else:
                bits = [next(words) for _ in range(4)]
                require(role == 4 and all(b in (0, 1) for b in bits), "NX Power coil output")
                coil = epoch, source, sum(b << i for i, b in enumerate(bits))
    require(next(words, None) is None, "unconsumed NX output")
    return coil


def nx_wire(data, source, target, tag):
    return wire(data, source, target, tag, DOMAIN)


def admitted(proof, original, stamp, end, epoch, wheel_history):
    enable, normal, service, credit, release = original
    require(service == 255 and credit == 255 and release == 255, "live eight-role selection")
    plan = None
    for role, packet in enumerate(proof["release"]):
        r = nx_wire(packet, role, 7, 1)
        who, phase = r.get("II")
        candidate = r.get("IQQQQ")
        ack, accepted = r.get("QB")
        require((who, phase, accepted) == (role, 2, 1) and candidate[0] == epoch and
                candidate[2] == candidate[1] + 2_000_000_000 and candidate[3] == enable and
                candidate[4] == enable + 20_000_000 and enable <= ack < candidate[4] and
                ack <= stamp and candidate[4] <= candidate[2] and plan in (None, candidate), "Release ACK")
        plan = candidate
    cohort = None
    for role, packet in enumerate(proof["credit"]):
        r = nx_wire(packet, 7, role, 2)
        require(r.get("IQQQQ") == plan, "credit plan")
        current = r.get("IQQ")
        require(current[1] <= stamp and current[2] == current[1] + 60_000_000 and
                current[2] > end and cohort in (None, current), "credit span")
        cohort = current
    actuals = []
    for role, packet in enumerate(proof["actual"]):
        r = nx_wire(packet, int(role == 2), 7, 9)
        a = frame(r, role, True)
        require(a["epoch"] == epoch and enable <= a["source"] <= stamp and
                end - a["source"] <= 30_000_000, "P05 Actual span")
        actuals.append(a)
    drive = actuals[2]
    require(drive["wheel_source"] in wheel_history and end - drive["wheel_source"] <= 30_000_000 and
            abs(wheel_history[drive["wheel_source"]] - drive["wheel"]) <= .005000001, "physical wheel lineage")
    if normal:
        require(enable <= drive["capability_source"] <= stamp and
                0 < drive["oldest"] <= drive["capability_source"] and
                end - drive["capability_source"] <= 30_000_000 and end - drive["oldest"] <= 70_000_000,
                "Drive capability interval")
        q = nx_wire(proof["permission"], 1, 4, 5)
        ep, _, _, _, op = q.get("IQQQI")
        require((ep, op, q.get("B")) == (epoch, 0, 3), "grant route")
        can_id, fd, flags, length = q.get("IBBB")
        require((can_id, fd, length) == (0x194, 1, 64) and flags in (0, 4), "grant CAN FD envelope")
        p = q.take(64)
        require(binascii.crc_hqx(p[:29] + p[31:] + struct.pack("<H", 0x1204), 0xffff) ==
                int.from_bytes(p[29:31], "little") and p[:4] == b'\x01\x00\x01\x01', "AllowNormal P05")
        grant_epoch, source, causal = struct.unpack_from("<IQI", p, 8)
        power, oldest, expiry = struct.unpack_from("<QQQ", p, 36)
        require(q.get("BB") == (0, 1), "grant parent missing")
        ep, seq, parent, parent_end = q.get("IIQQ")
        require(ep == grant_epoch == epoch and seq == causal and parent <= source <= stamp and
                oldest <= power <= source and end < min(expiry, parent_end) and end - source <= 50_000_000 and
                end - parent <= 50_000_000 and end - oldest <= 70_000_000, "grant interval")
        for role, a in enumerate(actuals):
            r = nx_wire(proof["commands"][role], int(role == 2), role + 2, 5)
            ep, _, _, _, op = r.get("IQQQI")
            command = frame(r, role, False)
            require(ep == epoch and op == 0 and r.get("B") == 1, "command context")
            pe, seq, parent, deadline, *_ = r.get("IIQQdddB")
            oldest, expiry = r.get("QQ")
            require(a["state"] in (1, 2) and a["origin"] == 1 and a["causal"] == command["seq"] and
                    command["causal"] == seq and pe == command["epoch"] == epoch and
                    oldest <= parent <= command["source"] <= a["source"] and
                    end < expiry <= min(deadline, parent + 30_000_001, command["source"] + 30_000_001,
                                          oldest + 70_000_001), "command parent, P05 or expiry")
    elif proof.get("stop_requests"):
        stop_selection(proof, actuals, stamp, application=epoch, end=end, decode=nx_wire)
    else:
        require(all(a["origin"] == 0 and a["state"] == 0 for a in actuals) and drive["value"] == 0,
                "non-driving INIT Actual")
    return [a["value"] for a in actuals]


def deadlines(folder, first, last):
    result = {}
    for path in sorted(folder.glob("*.watch.csv")):
        counts = {}
        with path.open() as stream:
            for row in csv.DictReader(stream):
                role, release, deadline, start, end = map(int, (row[k] for k in
                    ("owner", "release", "deadline", "start", "end")))
                if release < first or deadline > last:
                    continue
                require(deadline - release == 4_000_000, "watch deadline changed")
                counts.setdefault(role, [0, 0])
                counts[role][0] += 1
                counts[role][1] += not (release <= start <= end <= deadline)
        result[path.name] = counts
    return result


def drive_fault(folder):
    path = folder / "rear-1-drive.carla-drive-fault.json"
    if not path.is_file():
        return None
    fault = json.loads(path.read_text())
    if not fault or not fault["held_hv"]:
        return fault
    hv = fault["held_hv"]
    return dict(code=fault["fault"], observed_ns=fault["observed_ns"], held_hv=hv,
                source_age_ms=(fault["observed_ns"]-hv["source_ns"])/1e6,
                dependency_age_ms=(fault["observed_ns"]-hv["dependency_ns"])/1e6)


def evaluate(run):
    with (run / "trial/native-wire.bin").open("rb") as host_wire:
        return _evaluate_capture(run, host_wire)


def _evaluate_capture(run, host_wire):
    trial = run / "trial"
    journal = audit(trial)
    report = json.loads((trial / "result.json").read_text())
    binding = report["binding"]
    clock = Profile(run)
    host_index = {key: (offset, len(raw), stamp) for key, stamp, offset, raw in wire_records(host_wire, binding)}

    def host_payload(key):
        entry = host_index.get(key)
        return os.pread(host_wire.fileno(), entry[1], entry[0]) if entry else None

    unmatched_outputs = {key for key in host_index if key[0] == 4}
    nx_sensor_keys = set()
    # On peer shutdown there may be an in-flight tail. A received record always
    # needs a matching original; an unreceived output cannot justify a tick.
    for key, _, raw in records(run / "nx/carla-wire.bin", binding):
        if key[0] == 3:
            require(host_payload(key) == raw, "received Host sensor differs")
            nx_sensor_keys.add(key)
        elif key in unmatched_outputs:
            require(host_payload(key) == raw, "returned ARM64 output differs")
            unmatched_outputs.remove(key)
    require(not unmatched_outputs, "returned ARM64 output differs")
    wire_wheels = {}
    observations = [{} for _ in range(4)]
    hv_sources = {}
    provenance_path = trial / "native-ev-sources.csv"
    provenance = {}
    if provenance_path.is_file():
        with provenance_path.open() as stream:
            for row in csv.DictReader(stream):
                ident = int(row["frame"])
                require(ident not in provenance, "duplicate EV provenance")
                provenance[ident] = {k: int(v) for k,v in row.items()}
    by_observed = {}
    normal_records = []
    coils = {}
    adapter_inputs = {}
    widths = []
    identities = [{} for _ in range(4)]
    host_wire.seek(0)
    for key, received_at, _, raw in wire_records(host_wire, binding):
        if key[0] == 4:
            observed, flags, _, offset = proof_bytes(raw)
            coil = coil_output(raw, offset)
            if coil:
                epoch, source, bits = coil
                require(coils.setdefault((epoch, source), (bits, received_at))[0] == bits,
                        "mutated NX Power output")
            require(observed not in by_observed, "repeated proof assembly")
            by_observed[observed] = key
            if flags[1]:
                normal_records.append(key)
        else:
            _, low, high, at, host_source = struct.unpack_from(">QqqQQ", raw, HEADER.size)
            require(clock.bounds(host_source) == (host_source+low,host_source+high),"Host mapping differs from exchange")
            if clock.dynamic:
                require(at in clock.bridge.starts and at<=received_at,"unknown mapping generation")
            widths.append(high-low)
            frame_no, values, hv = sent_observations(raw)
            if key in nx_sensor_keys:
                adapter_inputs[frame_no,host_source]=(hv[1] if hv else 0,low,high)
            for role, sample in enumerate(values):
                if sample:
                    source, value = sample
                    mapped=clock.source(source)
                    require(identities[role].setdefault(mapped,source)==source,"ambiguous projected source")
                    first = observations[role].setdefault(source, (value, received_at))
                    require(first[0] == value, "held physical source changed value")
            source, value = values[3]
            if hv:
                require(hv_sources.setdefault(hv[0], hv[1]) == hv[1], "held HV dependency changed")
            require(wire_wheels.setdefault(frame_no, (source, value)) == (source, value), "mutated held Host wheel")
    seen_frames=set()
    with (run/"nx/carla-sensors.csv").open() as evidence:
        for row in csv.DictReader(evidence):
            frame_no,host_source,source,dep,mapped,when=(int(row[key]) for key in
                ("frame","host_source","nx_source","host_dependency","nx_dependency","received_ns"))
            lo,hi=(int(row[key]) for key in ("lower_bits","upper_bits"))
            signed=lambda value: value-(1<<64) if value>=1<<63 else value
            require(frame_no not in seen_frames and adapter_inputs.get((frame_no,host_source))==
                    (dep,signed(lo),signed(hi)) and source==clock.source(host_source)<=when and
                    mapped==(clock.source(dep) if dep else 0),"NX sensor or held HV dependency projection")
            seen_frames.add(frame_no)
    require(seen_frames=={key[0] for key in adapter_inputs},"missing NX acquisition evidence")
    require(bool(widths) and max(widths)<=4_000_000,"clock width")
    mapped_coils = {}
    for (epoch,nx_source),entry in coils.items():
        at=entry[1]
        host_source=clock.first(nx_source,clock.count(at))
        if host_source:
            require(mapped_coils.setdefault((epoch,host_source),entry)==entry,"ambiguous NX coil source")
    wheel_history = {}
    hardware = run / "nx"
    pids = {json.loads((hardware / (name + ".runtime.json")).read_text())["pid"] for name in ("central", "front", "rear")}
    for role in ("front-1-steering", "front-1-brake", "rear-1-drive", "rear-1-bms", "rear-1-power"):
        pids.add(json.loads((hardware / (role + ".pid.json")).read_text())["pid"])
    require(len(pids) == 8, "eight unique ECU processes")
    normal = nonempty = stationary = 0
    last_causal = last_lease = None
    first_apply = last_remote_end = None
    previous_wheel = matched_sources = 0
    peak_torque = peak_speed = peak_forward = 0.0
    normal_displacement = 0.0
    last = None
    local_frames = 0
    terminal_selection = None
    brake_samples = {}
    brake_path = trial / "native-brake.csv"
    if brake_path.exists():
        with brake_path.open() as stream:
            for sample in csv.DictReader(stream):
                source = int(sample["source"])
                require(source not in brake_samples, "duplicate local brake source")
                brake_samples[source] = sample
    for item in trace_rows(trial / "trace.jsonl"):
        receipt = item["receipt"]
        stamp = int(receipt["wall_applied_ns"])
        if first_apply is None:
            first_apply = stamp
        out = receipt["original_actual"]["admitted_actual"]
        if "host_protection_selected_ns" in receipt["original_actual"]:
            sample = brake_samples[int(out["oldest_actuator_ns"])]
            selection = int(sample["selected"])
            require(terminal_selection in (None, selection), "terminal selection changed")
            terminal_selection = selection
            require(int(sample["selected"]) == int(receipt["original_actual"]["host_protection_selected_ns"]) and
                    int(sample["application"]) == int(binding["application"]) and
                    (float(sample["angle"]), float(sample["pressure"]), int(sample["coils"]), int(sample["coil_source"])) ==
                    (out["angle_rad"], out["pressure_pa"], int(receipt["coil_bits"]), int(receipt["coil_source_ns"])),
                    "independent Host response differs")
            current = int(receipt["physics_acquisition_begin_ns"])
            row = provenance.pop(int(receipt["frame"]))
            require(row["matched_original"] == 0 and row["admitted_lower"] == int(sample["source"]) and
                    row["begin_wheel"] == previous_wheel and row["coil"] == int(sample["coil_source"]) and
                    row["ev_dependency"] == min(x for x in (row["admitted_lower"], row["begin_wheel"],
                    row["coil"] or int(receipt["wall_applied_ns"])) if x), "local brake EV ancestry")
            previous_wheel = current
            wheels = receipt["physics"]["wheels"]
            if int(receipt["frame"]) in wire_wheels:
                wheel_history[clock.source(current)] = sum(w["solver_omega_rad_s"] for w in wheels[2:])/2
                require(wire_wheels[int(receipt["frame"])] == (current, wheel_history[clock.source(current)]) and
                        hv_sources.get(current) == row["ev_dependency"], "local brake outbound Actual")
            last = receipt["frame"]
            local_frames += 1
            continue
        n=clock.count(stamp)
        if clock.dynamic:
            n=int(receipt["clock_generation"])
            require(0<n<=clock.count(stamp),"future clock generation at apply")
        apply_low,apply_high=clock.bounds(stamp,n)
        end_host=max(stamp+10_000_000,int(receipt["physics_acquisition_end_ns"]))
        end_nx=clock.bounds(end_host,n)[1]
        last_remote_end=int(receipt["physics_acquisition_end_ns"])
        require(not local_frames, "normal authority after terminal brake")
        state = receipt["original_actual"]["native"]
        observed = int(state["observed_ns"])
        _, flags, packets, _ = proof_bytes(host_payload(by_observed[observed]))
        require(flags == tuple(int(state[k]) for k in ("enable_ns", "normal", "service_mask", "credit_mask", "release_mask")) and
                packets == [*state["actual"], *state["commands"], *state["release"], *state["credit"], state["permission"]],
                "physics proof differs from ARM64 bytes")
        if "nx_apply_earliest_ns" in receipt:
            require((int(receipt["nx_apply_earliest_ns"]), int(receipt["nx_apply_latest_ns"])) ==
                    (apply_low,apply_high), "physics clock bounds")
        coil_source = int(receipt["coil_source_ns"])
        if coil_source:
            coil = mapped_coils.get((int(binding["application"]), coil_source))
            require(coil and coil[0] == int(receipt["coil_bits"]) and coil[1] <= stamp, "original NX coil selection")
        if provenance_path.is_file():
            row = provenance.pop(int(receipt["frame"]))
            original = row["matched_original"]
            admitted_lower = int(out["oldest_actuator_ns"]) or stamp
            require((row["admitted_lower"], row["coil"], row["begin_wheel"]) ==
                    (admitted_lower, coil_source, previous_wheel), "solver sensor or coil source")
            require(not clock.dynamic or not state["normal"] or original,"original normal EV source missing")
            if original:
                actuators = [frame(nx_wire(p, int(i==2), 7, 9), i, True) for i,p in enumerate(state["actual"])]
                measured=[(a["source"],a["value"]) for a in actuators]+[(actuators[2]["wheel_source"],actuators[2]["wheel"])]
                values=[(identities[role][t],value) for role,(t,value) in enumerate(measured)]
                require(original==min(t for t,_ in values) and
                        admitted_lower==clock.first(min(t for t,_ in measured),n),"round-trip source recovery")
                for role, (t, value) in enumerate(values):
                    measured, sent = observations[role][t]
                    require(sent <= stamp and abs(measured-value) <= (.0001,1000,.1,.01)[role]*.50000001,
                            "original Host measurement does not match NX P05")
                matched_sources += 1
            effective = min(x for x in (original or admitted_lower, previous_wheel, coil_source or stamp) if x)
            current_wheel = int(receipt["physics_acquisition_begin_ns"])
            require(effective == row["ev_dependency"] and (int(receipt["frame"]) not in wire_wheels or
                    hv_sources.get(current_wheel) == effective),
                    "EV settlement to outbound HV lineage")
            previous_wheel = current_wheel
        require(observed <= apply_high and apply_high - observed <= 4_000_000, "proof worst-case age")
        if not out["empty_init"]:
            values = admitted(state, flags, max(apply_low,observed),end_nx, int(binding["application"]), wheel_history)
            require(all(math.isclose(v, out[k], rel_tol=0, abs_tol=1e-10)
                        for v, k in zip(values, ("angle_rad", "pressure_pa", "torque_nm"))), "P05 actuator value")
            nonempty += 1
            normal += bool(state["normal"])
            holding = bool(state.get("stop_requests"))
            require(holding == out["normal_stop"], "stationary proof selection")
            if state["normal"] or holding:
                actuals = [frame(nx_wire(p, int(i==2), 7, 9), i, True) for i,p in enumerate(state["actual"])]
                if holding:
                    for slot, req, ack in zip(state["commands"], state["stop_requests"], state["stop_results"]):
                        q, a = bytes.fromhex(req), bytes.fromhex(ack)
                        require(bytes.fromhex(slot) == b"STP1"+struct.pack(">HH",len(q),len(a))+q+a,
                                "stationary selection differs from owner packets")
                    require(last_causal is not None, "no prior normal authority")
                    last_lease = stop_selection(state, actuals, max(apply_low,observed), last_lease, last_causal,
                                                application=int(binding["application"]),
                                                end=end_nx,
                                                decode=nx_wire)
                    stationary += 1
                else:
                    require(last_lease is None, "normal actuation after stationary selection")
                    last_causal = [a["causal"] for a in actuals]
        else:
            require(not state["normal"] and not any(state["actual"]) and not out["torque_nm"], "bootstrap effort")
        if state["normal"]:
            peak_torque = max(peak_torque, abs(out["torque_nm"]))
            peak_forward = max(peak_forward, abs(receipt["physics"]["body_forward_velocity_m_s"]))
            before = item["physics"]["body_world_position_m"]
            after = receipt["physics"]["body_world_position_m"]
            normal_displacement += math.hypot(after[0]-before[0], after[1]-before[1])
            peak_speed = max(peak_speed, math.sqrt(sum(v*v for v in receipt["physics"]["com_velocity_world_m_s"])))
        wheels = receipt["physics"]["wheels"]
        wheel_history[clock.source(int(receipt["physics_acquisition_begin_ns"]))] = sum(w["solver_omega_rad_s"] for w in wheels[2:]) / 2
        last = receipt["frame"]
        if int(last) in wire_wheels:
            require(wire_wheels[int(last)] == (int(receipt["physics_acquisition_begin_ns"]),
                    sum(w["solver_omega_rad_s"] for w in wheels[2:])/2), "Host wire wheel differs from CARLA")
    require(all(clock.source(source) in wheel_history for source, _ in wire_wheels.values()), "unknown outbound wheel source")
    require(not provenance, "unmatched EV provenance")
    # Counterfactual scheduling diagnostic at the Host receive timestamp. It
    # never counts as a physical application, even when all original spans fit.
    events = json.loads((trial / "events.json").read_text())
    reserve = next(int(e["response"]["wall_preview_reserve_ns"]) for e in events if e["op"] == "wall_status")
    first_candidate = None
    for key in normal_records:
        arrival = host_index[key][2]
        observed, flags, packets, _ = proof_bytes(host_payload(key))
        proof = dict(actual=packets[:3], commands=packets[3:6], release=packets[6:14],
                     credit=packets[14:21], permission=packets[21])
        try:
            admitted(proof, flags, max(observed,clock.source(arrival)), clock.bounds(arrival+10_000_000+reserve,clock.count(arrival))[1],
                     int(binding["application"]), wheel_history)
        except ValueError:
            continue
        first_candidate = arrival
        break
    return dict(physics=journal, host_brake_frames=local_frames, ecu_pids=sorted(pids), last_frame=last, nx_proofs_applied=nonempty, nx_normal_intervals=normal, nx_stationary_intervals=stationary,
                nx_received_sensor_records=len(nx_sensor_keys), host_received_output_records=len(by_observed),
                clock_width_ns=max(widths), original_packet_comparison="PASS",
                verified_source_recoveries=matched_sources, preview_reserve_ns=reserve, received_normal_cohorts=len(normal_records), first_candidate_host_receive_ns=first_candidate, max_normal_abs_torque_nm=peak_torque,
                max_normal_speed_mps=peak_speed, max_abs_normal_forward_speed_mps=peak_forward,
                normal_planar_distance_m=normal_displacement, first_drive_fault=drive_fault(run / "nx"),
                watch_slots_inside_physics=deadlines(run / "nx", clock.bounds(first_apply)[1],
                    clock.source(last_remote_end if clock.dynamic and local_frames else int(receipt["physics_acquisition_end_ns"]))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(evaluate(parser.parse_args().run), indent=2))
