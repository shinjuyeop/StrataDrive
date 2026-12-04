"""Exercise the real Host owner under process failure using a fixed work fixture."""
import argparse
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import time

import receipt_ledger


PROTOCOL = 0x4D3132504C414E31
STREAM_PROTOCOL = 0x4D31325055420102
FRAME = 101
BEGIN = 1_000_000_000
END = BEGIN + 10_000_000


def pack(*values):
    return struct.pack(">" + "Q" * len(values), *values)


def f32(value):
    return struct.unpack(">f", struct.pack(">f", value))[0]


def prepare(folder, completed):
    receipt_ledger.intent(folder, FRAME, "1", BEGIN)
    if completed:
        receipt = dict(frame=str(FRAME), ticket="1", simulation_end_seconds=1.01,
                       solver_work=dict(sleeping=False, rear_mean_rad_s=[5.0] * 320))
        admission = dict(empty=True, torque_nm=0)
        for _ in range(2):
            receipt_ledger.record(folder, receipt, BEGIN, 5., admission, True, f32)


class Plant:
    def __init__(self, binary, directory, log):
        self.host, child = socket.socketpair()
        self.host.settimeout(3)
        self.stream = self.host.makefile("rb")
        with child:
            self.process = subprocess.Popen([binary, str(child.fileno())], pass_fds=(child.fileno(),),
                                            env=dict(os.environ, STRATADRIVE_M12_LATCH_DIR=str(directory)),
                                            stderr=log)
        self.seq = 0

    def send(self, operation, payload=b""):
        self.seq += 1
        packet = pack(PROTOCOL, self.seq, operation) + payload
        self.host.sendall(pack(len(packet)) + packet)

    def call(self, operation, payload=b""):
        self.send(operation, payload)
        (size,) = struct.unpack(">Q", self.stream.read(8))
        seq, ok = struct.unpack(">QQ", self.stream.read(size)[:16])
        assert (seq, ok) == (self.seq, 1)

    def stop(self, *, kill=False, expected=0):
        if kill:
            self.process.kill()
            self.process.wait(timeout=3)
        self.stream.close()
        self.host.close()
        assert self.process.wait(timeout=3) == (-9 if kill else expected)


def run(binary, output, case):
    folder = output / case
    folder.mkdir()
    if case == "unverified-advance":
        prepare(folder, completed=False)
    commit = folder / f"ev-{FRAME}.commit"
    ack = folder / f"ev-{FRAME}.ack"
    if case != "unverified-advance":
        with (folder / "owner.log").open("x") as log:
            plant = Plant(binary, folder, log)
            plant.call(1, pack(BEGIN, 42))
            prepare(folder, completed=True)
            if case == "disconnect-after-receipt":
                plant.stop()
                assert commit.is_file() and ack.is_file()
            else:
                canonical = (folder / f"receipt-{FRAME}.work").read_bytes()[:-8]
                plant.call(2, canonical)
                wheel = struct.pack(">dQQQQ", 5., 7, FRAME - 1, BEGIN, BEGIN)
                for tick in range(BEGIN + 1_000_000, END + 1, 1_000_000):
                    plant.call(3, pack(tick, 1) + wheel + pack(*([0] * 5), 42, 0))
                plant.call(4, pack(END))
                if case == "crash-before-commit":
                    plant.stop(kill=True)
                    assert not commit.exists() and not ack.exists()
                elif case == "fault-after-durable-commit":
                    # Force a local ACK publication error AFTER the commit fsync.
                    ack.mkdir()
                    plant.send(5)
                    assert plant.process.wait(timeout=3) == 1
                    plant.stop(expected=1)
                    assert commit.is_file()
                    ack.rmdir()
                else:
                    # The Energy Owner sends its response, but NX never reads it.
                    plant.send(5)
                    plant.host.shutdown(socket.SHUT_WR)
                    assert plant.process.wait(timeout=3) == 0
                    plant.stop()
                    assert commit.is_file() and ack.is_file()

    recovery = [binary, "--recover-ledger", str(folder)]
    before = commit.read_bytes() if commit.exists() else None
    with (folder / "recover.log").open("x") as log:
        first = subprocess.run(recovery, stdout=subprocess.PIPE, stderr=log, check=False)
        result = json.loads(first.stdout)
        if case == "unverified-advance":
            assert first.returncode == 1
            assert result == dict(receipts=0, commits=0, unresolved_advance=True)
            assert not commit.exists() and not ack.exists()
        else:
            assert first.returncode == 0
            assert result == dict(receipts=1, commits=1, unresolved_advance=False)
            assert ack.is_file()
            saved = commit.read_bytes(), ack.read_bytes()
            if before is not None:
                assert saved[0] == before
            second = subprocess.check_output(recovery, stderr=log)
            assert second == first.stdout
            receipt = dict(ticket="1", frame=str(FRAME), simulation_end_seconds=1.01)
            recovered = receipt_ledger.recover_ack(folder, binary, receipt)
            assert recovered["frame"] == FRAME
            assert saved == (commit.read_bytes(), ack.read_bytes())
            assert len(list(folder.glob("ev-*.commit"))) == 1
        print(case, result, flush=True)


def check_carla_ack():
    identity = dict(ticket="17", frame="103", actor="41", session="7", run="fixture",
                    application="42", physics_generation="1")
    ack = dict(ticket="17", frame=103, end_ns="1009999999",
               total_mechanical_j=0., balance_j=0.)
    applied = False
    acknowledged = 0

    def carla(operation, **kwargs):
        nonlocal applied, acknowledged
        if operation == "receipt":
            return dict(receipt=identity, latched=False, awaiting_ev_settlement=not applied)
        assert operation == "settle_work" and kwargs["ticket"] == identity["ticket"]
        assert kwargs["end_ns"] == ack["end_ns"]
        applied = True
        acknowledged += 1
        return dict(ok=True, awaiting_ev_settlement=False)

    receipt_ledger.acknowledge_carla(carla, identity, ack)
    receipt_ledger.acknowledge_carla(carla, identity, ack)
    assert acknowledged == 1
    print("CARLA ACK readback did not repeat applied settlement")


def check_late_stream_receipt(binary, output):
    folder = output / "stream-disconnected-before-intent"
    guard = folder / "protection"
    guard.mkdir(parents=True)
    peer, child = socket.socketpair()
    with peer, child, (folder / "owner.log").open("x") as log:
        process = subprocess.Popen(
            [binary, str(child.fileno())], pass_fds=(child.fileno(),), stderr=log,
            env=dict(os.environ, STRATADRIVE_M12_LATCH_DIR=str(folder),
                     STRATADRIVE_M12_STREAM_PLANT="1", STRATADRIVE_M12_PROTECT_DIR=str(guard)),
        )
        with process:
            child.close()
            try:
                for record in (pack(STREAM_PROTOCOL, BEGIN, 42), pack(FRAME, BEGIN, 0, 0, *([0] * 5))):
                    peer.sendall(pack(len(record)) + record)
                receipt_ledger.wait_boundary(folder, FRAME, BEGIN)
                peer.close()
                # A staged valid interval may still receive its intent and
                # original physical receipt after the peer closes.
                time.sleep(.05)
                prepare(folder, completed=True)
                identity = dict(ticket="1", frame=str(FRAME), simulation_end_seconds=1.01)
                ack = receipt_ledger.wait_ack(folder, identity)
                assert ack["frame"] == FRAME and process.poll() is None
                (guard / "complete").touch()
                assert process.wait(timeout=3) == 0
                assert receipt_ledger.recover_ack(folder, binary, identity) == ack
            finally:
                if process.poll() is None:
                    process.kill()
    print("late streamed receipt after link closure committed exactly once")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir()
    for case in ("unverified-advance", "disconnect-after-receipt", "crash-before-commit",
                 "fault-after-durable-commit", "network-ack-lost"):
        run(args.binary.resolve(), args.output, case)
    check_carla_ack()
    check_late_stream_receipt(args.binary.resolve(), args.output)


if __name__ == "__main__":
    main()
