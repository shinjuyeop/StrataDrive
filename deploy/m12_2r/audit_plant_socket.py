"""Join local Plant socket observations to the original bidirectional wire evidence."""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import struct

from audit_host_supply import summary
from audit_integrated import HEADER, records
from clock_profile import Profile


def timing(path):
    result = {}
    with path.open(newline="") as stream:
        reader = csv.reader(stream)
        fields = next(reader)
        for raw in reader:
            if raw == ["omitted", "0"]:
                if next(reader, None) is not None:
                    raise ValueError(f"extra rows after socket timing footer in {path}")
                return result
            if len(raw) != len(fields):
                raise ValueError(f"invalid or incomplete socket trace in {path}")
            direction = raw[0]
            row = dict(zip(fields[1:], map(int, raw[1:]), strict=True))
            key = row["kind"], row["sequence"], direction
            if (key in result or direction not in ("S", "R")
                    or not 0 < row["io_begin_ns"] <= row["io_end_ns"] <= row["complete_ns"]
                    or not 0 < row["first_ns"] <= row["complete_ns"]):
                raise ValueError(f"invalid socket observation {key} in {path}")
            result[key] = row
    raise ValueError(f"missing complete socket timing footer in {path}")


def wire_index(path, binding):
    return {
        key: (stamp, len(raw), hashlib.sha256(raw).digest(),
              struct.unpack_from(">Q", raw, HEADER.size)[0] if key[0] == 3 else None)
        for key, stamp, raw in records(path, binding)
    }


def span(clock, kind, sent, received):
    if kind == 3:
        lower, upper = clock.bounds(sent)
        return received - upper, received - lower
    lower, upper = clock.bounds(received)
    return lower - sent, upper - sent


def measure(run, supply, focus_frame, diagnostic_prefix=False):
    trial = run / "trial"
    clock = Profile(run, allow_unconfirmed_tail=diagnostic_prefix)
    if not clock.dynamic:
        raise ValueError("socket comparison requires the bounded Host/NX clock")
    binding = json.loads((trial / "result.json").read_text())["binding"]
    verdict = json.loads((run / "runtime-verdict.json").read_text())
    host = wire_index(trial / "native-wire.bin", binding)
    nx = wire_index(run / "nx/carla-wire.bin", binding)
    host_trace = timing(trial / "native-socket-timing.csv")
    nx_trace = timing(run / "nx/carla-socket-timing.csv")
    if any(key[0] != 3 for key in host.keys() - nx.keys()) or any(key[0] != 4 for key in nx.keys() - host.keys()):
        raise ValueError("socket receiver is missing the sending peer's original wire record")
    first_trip = None
    gates = defaultdict(list)
    for gate in supply.get("first_protected_frame_checks", []):
        gates[gate["sequence"]].append(gate)
    chosen = {}
    positions = {}
    with (trial / "trace.jsonl").open() as stream:
        for line in stream:
            receipt = json.loads(line)["receipt"]
            frame = int(receipt["frame"])
            actual = receipt["original_actual"]
            if actual["admitted_actual"]["normal"]:
                positions[frame] = int(receipt["wall_applied_ns"]), int(receipt["physics_acquisition_end_ns"])
            if first_trip is None and "host_protection_selected_ns" in actual:
                first_trip = dict(frame=frame, host_ns=int(actual["host_protection_selected_ns"]),
                                  due_ns=int(receipt["wall_release_ns"]), applied_ns=int(receipt["wall_applied_ns"]))
    if not positions:
        raise ValueError("no normal physics frames")
    start = positions[min(positions)][0]
    normal_end = positions[max(positions)][1]
    end = first_trip["host_ns"] if first_trip else normal_end
    distributions = defaultdict(lambda: defaultdict(list))
    worst = defaultdict(list)
    matched = defaultdict(int)
    for kind, seq in sorted(host.keys() & nx.keys()):
        host_at, size, digest, frame = host[kind, seq]
        nx_at, nx_size, nx_digest, _ = nx[kind, seq]
        sender, receiver = (host_trace, nx_trace) if kind == 3 else (nx_trace, host_trace)
        sent_at, received_at = (host_at, nx_at) if kind == 3 else (nx_at, host_at)
        tx, rx = sender[kind, seq, "S"], receiver[kind, seq, "R"]
        if (size != nx_size or digest != nx_digest or tx["size"] != size or rx["size"] != size
                or not sent_at <= tx["first_ns"] <= tx["io_begin_ns"]
                or not rx["complete_ns"] <= received_at):
            raise ValueError(f"socket and original wire evidence disagree for {(kind, seq)}")
        name = "actual_host_to_nx" if kind == 3 else "outputs_nx_to_host"
        matched[name] += 1
        checks = gates.get(seq, []) if kind == 4 else []
        near = focus_frame is not None and frame == focus_frame
        normal = (frame in positions if kind == 3 else start <= host_at <= end)
        if not (normal or near or checks):
            continue
        host_endpoint = max(host_at, tx["io_end_ns"] if kind == 3 else rx["io_end_ns"])
        if clock.confirmed_through is not None and host_endpoint > clock.confirmed_through:
            continue
        wire = span(clock, kind, sent_at, received_at)
        between = span(clock, kind, tx["io_end_ns"], rx["io_end_ns"])
        local = dict(
            wire_to_send_call=tx["io_begin_ns"] - sent_at,
            send_call_to_complete=tx["io_end_ns"] - tx["io_begin_ns"],
            last_recv_call_to_return=rx["io_end_ns"] - rx["io_begin_ns"],
            recv_return_to_wire=received_at - rx["io_end_ns"],
        )
        if rx["last_empty_ns"]:
            local["empty_poll_to_recv_call"] = rx["io_begin_ns"] - rx["last_empty_ns"]
        if rx["requested_ns"] and rx["resumed_ns"] <= rx["io_begin_ns"]:
            local["owner_resume_vs_requested"] = rx["resumed_ns"] - rx["requested_ns"]
            local["resume_to_recv_call"] = rx["io_begin_ns"] - rx["resumed_ns"]
        if normal:
            for key, value in (local | dict(wire_lower=wire[0], wire_upper=wire[1],
                                            socket_between_lower=between[0], socket_between_upper=between[1])).items():
                distributions[name][key].append(value)
        detail = dict(sequence=seq, frame=frame, bytes=size, gates=checks,
                      wire_bounds_ns=wire, send_return_to_recv_return_bounds_ns=between,
                      sender_wire_ns=sent_at, receiver_wire_ns=received_at, tx=tx, rx=rx, local_ns=local)
        if near or checks:
            chosen[(kind, seq)] = detail
        if normal and (len(worst[name]) < 6 or wire[0] > worst[name][-1]["wire_bounds_ns"][0]):
            worst[name].append(detail)
            worst[name].sort(key=lambda r: -r["wire_bounds_ns"][0])
            del worst[name][6:]
    return dict(run=run.name, first_trip=first_trip, normal_s=(normal_end-start)/1e9,
                band_ms=verdict.get("band_ms"), joint=verdict["joint"],
                unconfirmed_clock_exchanges=clock.unconfirmed_exchanges, matched=matched,
                unmatched_wire=dict(host=len(host.keys() - nx.keys()),
                                                                          nx=len(nx.keys() - host.keys())),
                distributions_ms={name: {k: summary(v) for k, v in stages.items()}
                                  for name, stages in distributions.items()},
                worst=worst, focused=list(chosen.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--supply", type=Path, help="report from command_supply.py")
    parser.add_argument("--frame", type=int, help="include the original Actual of this physical frame")
    parser.add_argument("--diagnostic-prefix", action="store_true",
                        help="limit clock comparisons to shared observations when the connection ended early")
    args = parser.parse_args()
    supply = json.loads(args.supply.read_text()) if args.supply else {}
    print(json.dumps(measure(args.run, supply, args.frame, args.diagnostic_prefix), indent=2))
