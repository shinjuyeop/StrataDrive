"""Run the existing NX Metric and live planner together, outside the camera interpreter."""
import argparse
from contextlib import ExitStack, contextmanager
import ctypes
import fcntl
import json
import mmap
from multiprocessing.connection import Connection
import os
import socket
import struct
import subprocess
import sys
import time

from .nx_metric_shadow import DEPTH_BYTES, NativeMetricShadow


# The camera owns this slot until it sends the request. Only after the
# matching verdict may it publish the next observation. No queue or retries.
STAMP = struct.Struct("=QQQ")
SIZE = STAMP.size + DEPTH_BYTES


def send(channel, data):
    channel.send_bytes(json.dumps(data, allow_nan=False).encode())


def receive(channel):
    return json.loads(channel.recv_bytes(1 << 20))


def check_ack(key, ack):
    if (not isinstance(ack, list) or len(ack) != 4 or ack[:3] != key
            or any(type(n) is not int for n in ack[:3]) or type(ack[3]) is not bool):
        raise ValueError("Host metric admission identity")


def serve(channel, slot, metric, live):
    send(channel, ["ready", os.getpid()])
    expected = 1
    while True:
        try:
            request = receive(channel)
        except EOFError:
            return
        arrived = time.monotonic_ns()
        barrier, result = request
        key = [result[k] for k in ("seq", "frame", "source_ns")]
        seq, frame, source = key
        if (seq != expected or any(type(n) is not int for n in key)
                or STAMP.unpack_from(slot) != tuple(key)
                or (barrier["frame"], barrier["source_ns"]) != (frame, source)):
            raise ValueError("stale or mismatched planning slot")
        with memoryview(slot)[STAMP.size:] as pixels:
            scene = metric.ingest(barrier, result, pixels, overlapping=True)
        end = time.monotonic_ns()
        live.admit_metric(frame, source, scene, end)
        send(channel, [key, scene, arrived, end])
        ack, received = receive(channel)
        check_ack(key, ack)
        if type(received) is not int or not end <= received <= time.monotonic_ns():
            raise ValueError("invalid camera admission time")
        live.host_ack = (frame, source, ack[3], received)
        expected += 1


class PlanningClient:
    def __init__(self, channel, slot, pid):
        self.channel, self.slot, self.pid = channel, slot, pid
        self.output = None

    @contextmanager
    def depth_output(self, codec):
        if codec.size != DEPTH_BYTES or self.output is not None:
            raise ValueError("wrong shared Depth dimensions")
        # The caller joins all decode jobs before releasing this view.
        previous = codec.output
        self.output = codec.output = (ctypes.c_char * DEPTH_BYTES).from_buffer(self.slot, STAMP.size)
        try:
            yield
        finally:
            codec.output = previous
            self.output = None

    def restore_depth(self, key, codec, mode, source, size, digest):
        STAMP.pack_into(self.slot, 0, 0, 0, 0)
        if self.output is None or codec.output is not self.output:
            raise ValueError("unbound Depth decoder")
        duration = codec.decompress(mode, source, size, digest)
        # Only the verified bytes are published, never a previous frame's tag.
        STAMP.pack_into(self.slot, 0, *key)
        return duration, time.monotonic_ns()

    def ingest(self, barrier, result):
        start = time.monotonic_ns()
        key = [result[k] for k in ("seq", "frame", "source_ns")]
        if STAMP.unpack_from(self.slot) != tuple(key):
            raise ValueError("unverified Depth slot")
        send(self.channel, [barrier, {k: result[k] for k in
                            ("seq", "frame", "source_ns", "detections", "model_sha256")}])
        reply, scene, arrived, end = receive(self.channel)
        returned = time.monotonic_ns()
        if key != reply or not start <= arrived <= end <= returned:
            raise ValueError("wrong planning reply or clock order")
        STAMP.pack_into(self.slot, 0, 0, 0, 0)
        return dict(seq=key[0], frame=key[1], source_ns=key[2], scene=scene,
                    duration_ns=end-start, nx_end_ns=end,
                    planning_ipc=[os.getpid(), self.pid, start, arrived, end, returned])

    def acknowledge(self, key, ack):
        check_ack(key, ack)
        send(self.channel, [ack, time.monotonic_ns()])


@contextmanager
def isolated_planning(args):
    with ExitStack() as stack:
        fd = os.memfd_create("camera-depth", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        stack.callback(os.close, fd)
        os.ftruncate(fd, SIZE)
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
        slot = stack.enter_context(mmap.mmap(fd, SIZE, access=mmap.ACCESS_WRITE))
        a, b = socket.socketpair()
        channel = stack.enter_context(Connection(a.detach()))
        with b:
            child = subprocess.Popen(
                [sys.executable, "-m", __name__, str(b.fileno()), str(fd), args.bind, args.target,
                 str(args.port), args.metric_executable, *args.live_planner], pass_fds=(fd, b.fileno()))
        try:
            if not channel.poll(15) or receive(channel) != ["ready", child.pid]:
                raise RuntimeError("isolated planning startup failed")
            yield PlanningClient(channel, slot, child.pid)
        finally:
            channel.close()
            try:
                code = child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
        if code:
            raise RuntimeError(f"isolated planning exited with code {code}")


if __name__ == "__main__":
    from .live_planning import LivePlanning

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", type=int)
    parser.add_argument("depth", type=int)
    parser.add_argument("bind")
    parser.add_argument("target")
    parser.add_argument("port", type=int)
    parser.add_argument("metric_executable")
    parser.add_argument("live_planner", nargs=4)
    args = parser.parse_args()
    with ExitStack() as stack:
        channel = stack.enter_context(Connection(args.channel))
        slot = stack.enter_context(mmap.mmap(args.depth, SIZE, access=mmap.ACCESS_READ))
        os.close(args.depth)
        metric = NativeMetricShadow(args.metric_executable, prefetch_plan=True, shared_depth=True)
        stack.callback(metric.close)
        live = LivePlanning(args, metric)
        stack.callback(live.close)
        serve(channel, slot, metric, live)
