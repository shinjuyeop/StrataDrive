"""Durably publish only verified CARLA solver work to the Host plant owner."""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time


def _publish(directory, destination, payload, *, measure=False):
    begin = time.monotonic_ns() if measure else 0
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        tmp.write(payload)
        tmp.flush()
        before_file = time.monotonic_ns() if measure else 0
        os.fsync(tmp.fileno())
        after_file = time.monotonic_ns() if measure else 0
        try:
            os.link(tmp.name, destination)
        except FileExistsError:
            if destination.read_bytes() != payload:
                raise ValueError("conflicting CARLA receipt")
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            before_directory = time.monotonic_ns() if measure else 0
            os.fsync(fd)
            after_directory = time.monotonic_ns() if measure else 0
        finally:
            os.close(fd)
    if measure:
        return dict(total_ns=time.monotonic_ns() - begin,
                    file_fsync_ns=after_file - before_file,
                    directory_fsync_ns=after_directory - before_directory)


def intent(directory, frame, ticket, begin, *, measure=False):
    return _publish(directory, directory / f"intent-{frame}.bin", struct.pack(">QQ", int(ticket), begin),
                    measure=measure)


def record(directory, receipt, begin, wheel, admission, compact, f32, *, measure=False):
    work = receipt["solver_work"]
    sleeping = bool(work["sleeping"])
    means = (work["rear_mean_rad_s"] if compact else
             [(s["after_rad_s"][2] + s["after_rad_s"][3]) / 2 for s in work["steps"]])
    dt = f32(f32(.01) * f32(1 / 320)) if compact or sleeping else work["steps"][0]["dt_s"]
    frame = int(receipt["frame"])
    end = int(receipt["simulation_end_seconds"] * 1e9 + .5)
    oldest = begin if admission["empty"] else int(admission["oldest_actuator_ns"])
    torque = f32(admission["torque_nm"] * .5 * 10000) * 2 / 10000
    payload = struct.pack(">QQQQddQdQQQQ320d", frame, begin, end, oldest, torque, dt,
                          sleeping, wheel, 7, frame - 1, begin, begin,
                          *([0.] * 320 if sleeping else means))
    # The CARLA ticket is retained separately from the canonical Plant RPC work.
    payload += struct.pack(">Q", int(receipt["ticket"]))
    destination = directory / f"receipt-{frame}.work"
    return _publish(directory, destination, payload, measure=measure)


def wait_boundary(directory, frame, source):
    path = directory / f"boundary-{frame}.bin"
    deadline = time.monotonic() + 2
    while True:
        try:
            payload = path.read_bytes()
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Host did not receive Actuation for frame {frame}") from None
            time.sleep(.001)
            continue
        if len(payload) < 32 or struct.unpack_from(">QQ", payload) != (frame, source):
            raise ValueError("Host Actuation boundary identity")
        return


def wait_ack(directory: Path, receipt, timeout=4):
    frame = int(receipt["frame"])
    path = directory / f"ev-{frame}.ack"
    end = str(int(receipt["simulation_end_seconds"] * 1e9 + .5))
    deadline = time.monotonic() + timeout
    while True:
        try:
            ack = json.loads(path.read_bytes())
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"durable EV ACK missing for frame {frame}") from None
            time.sleep(.02)
            continue
        if (ack["frame"] != frame or ack["ticket"] != receipt["ticket"] or
                ack["end_ns"] != end):
            raise ValueError("durable EV ACK scope mismatch")
        return ack


def recover_ack(directory, binary, receipt):
    """Reopen an exited Host owner's ledger using the same EV implementation."""
    subprocess.run([binary, "--recover-ledger", str(directory)], timeout=90,
                   check=True, stdout=subprocess.DEVNULL)
    return wait_ack(directory, receipt, timeout=0)


def acknowledge_carla(rpc, receipt, ack):
    """Do not re-send a settlement that CARLA already applied before losing its reply."""
    state = rpc("receipt", record=False)
    current = state.get("receipt", {})
    scope = ("ticket", "frame", "actor", "run", "session", "application", "physics_generation")
    if state["latched"] or any(current.get(key) != receipt[key] for key in scope):
        raise ValueError("CARLA is no longer on the verified settlement boundary")
    if not state["awaiting_ev_settlement"]:
        return
    reply = rpc("settle_work", ticket=ack["ticket"], frame=str(ack["frame"]),
                end_ns=ack["end_ns"], basis="OBSERVED_SOLVER_WORK_SINGLE_EV",
                total_mechanical_j=ack["total_mechanical_j"], balance_j=ack["balance_j"])
    if not reply["ok"] or reply["awaiting_ev_settlement"]:
        raise ValueError("CARLA rejected durable settlement acknowledgment")
