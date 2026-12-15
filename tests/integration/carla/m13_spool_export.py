"""Export the drained, versioned CARLA spool without a per-record engine RPC."""

import json
import math
import struct


INDEX = struct.Struct("=QQ")
PACKET = struct.Struct("=Q512s")
INGRESS_SIZE = 24 + 4 * PACKET.size + 8
SOLVER_HEADER = struct.Struct("=QQ7If")
SOLVER_STEP = struct.Struct("=3I25f")
SOLVER_SIZE = SOLVER_HEADER.size + 320 * SOLVER_STEP.size + 8
STEP_FIELDS = ("before_rad_s", "after_rad_s", "drive_nm", "brake_nm", "tire_nm", "damping_nm_s")


def records(folder, name, count, fixed_size=None):
    """OrderedSpool appends each complete record before publishing its index."""
    path = folder / name
    with path.open("rb") as data, path.with_name(name + ".idx").open("rb") as index:
        offset = 0
        for _ in range(count):
            entry = index.read(INDEX.size)
            if len(entry) != INDEX.size:
                raise ValueError(f"short {name} index")
            stored, size = INDEX.unpack(entry)
            if stored != offset or not 0 < size <= 1048576 or (fixed_size and size != fixed_size):
                raise ValueError(f"invalid {name} index")
            raw = data.read(size)
            if len(raw) != size:
                raise ValueError(f"short {name} record")
            offset += size
            yield raw
        if index.read(1) or data.read(1):
            raise ValueError(f"unexpected {name} tail")


def decode_ingress(raw):
    received, observed, enable = struct.unpack_from("=3Q", raw)
    accepted = raw[INGRESS_SIZE - 8]
    if accepted not in (0, 1):
        raise ValueError("invalid ingress acceptance flag")
    payload = []
    for index in range(4):
        size, data = PACKET.unpack_from(raw, 24 + index * PACKET.size)
        if size > len(data):
            raise ValueError("invalid ingress P05 length")
        payload.append(data[:size].hex() if size else None)
    return dict(at_ns=str(received), observed_ns=str(observed), enable_ns=str(enable),
                accepted=bool(accepted), actual=payload[:3], permission=payload[3])


def decode_solver(raw, frame, ticket):
    observed_frame, observed_ticket, abi, begins, ends, sleeping, wheels, count, overflow, _ = SOLVER_HEADER.unpack_from(raw)
    expected_count = {0: 320, 1: 0}.get(sleeping)
    if (observed_frame, observed_ticket, abi, begins, ends, wheels, count, overflow) != (
            frame, ticket, 2, 1, 1, 4, expected_count, 0):
        raise ValueError("invalid raw solver identity or envelope")
    rows = []
    for slot in range(count):
        ordinal, step_count, block, dt, *values = SOLVER_STEP.unpack_from(raw, SOLVER_HEADER.size + slot * SOLVER_STEP.size)
        if (ordinal, step_count, block) != (slot, count, 0) or not math.isfinite(dt):
            raise ValueError("invalid raw solver slot")
        if not all(math.isfinite(value) for value in values):
            raise ValueError("invalid raw solver float")
        row = dict(ordinal=ordinal, count=step_count, block=block, dt_s=dt)
        for field, name in enumerate(STEP_FIELDS):
            scale = 1 if field < 2 else 10000
            row[name] = [value / scale for value in values[4 * field:4 * field + 4]]
        rows.append(row)
    return rows


def protected_export_frame(binding, final, total, last):
    """A drained protective tail can be exported without claiming an EndAck."""
    if (total <= 0 or not last.get("ok") or not last.get("storage_committed") or
            final.get("awaiting_ev_settlement", True) or final.get("in_flight", True)):
        return None
    receipt = last["receipt"]
    frame = int(receipt["frame"])
    applied = receipt["original_actual"]
    if (frame != int(binding["frame"]) + total or frame != int(final["frame"]) or
            any(receipt[k] != binding[k] for k in ("run", "actor", "session", "application")) or
            not applied.get("host_protection_selected_ns") or not applied["admitted_actual"]["protection"]):
        return None
    return frame


def export(folder, binding, total, ingress_count, durable_frame, raw_example, ingress_example, write_trace, write_ingress):
    for raw in records(folder, "ingress", ingress_count, INGRESS_SIZE):
        write_ingress(dict(ingress_example, ingress=decode_ingress(raw)))

    sources = (records(folder, "receipt", total), records(folder, "settlement", total),
               records(folder, "solver", total, SOLVER_SIZE))
    previous = binding["physics"]
    previous_frame = previous_ticket = None
    for index, (receipt_bytes, settlement_bytes, solver_bytes) in enumerate(zip(*sources, strict=True)):
        receipt, settlement = json.loads(receipt_bytes), json.loads(settlement_bytes)
        frame, ticket = int(receipt["frame"]), int(receipt["ticket"])
        if previous_frame is not None and (frame, ticket) != (previous_frame + 1, previous_ticket + 1):
            raise ValueError("discontinuous physical receipt")
        solver = decode_solver(solver_bytes, frame, ticket)
        if receipt.pop("rear_means_from_solver", None) is not None:
            receipt["solver_work"]["rear_mean_rad_s"] = [sum(row["after_rad_s"][2:]) / 2 for row in solver]
        write_trace(dict(index=index, frame=frame - 1, physics=previous, receipt=receipt, settlement=settlement,
                         raw_solver=dict(raw_example, trace={"steps": solver}, ticket=str(ticket), trace_frame=str(frame)),
                         storage_committed=frame <= durable_frame))
        previous, previous_frame, previous_ticket = receipt["physics"], frame, ticket
    if previous_frame != durable_frame:
        raise ValueError("export did not reach the independently confirmed durable final frame")
