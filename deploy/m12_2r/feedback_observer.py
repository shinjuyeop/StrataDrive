"""Stream original wheel acquisitions to the ARM64 50 Hz registered-target observer."""
import argparse
import ctypes as C
import json
import math
import os
import queue
from pathlib import Path
import select
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m12_2"))
from wire import ClockBounds, Session, monotonic

PACKET = struct.Struct("=10Q2d")
PERIOD = 20_000_000
MAX_AGE = 60_000_000  # SpeedPI::kMaxAgeNs
GUARD = 1_000_000  # Research allowance for offset drift for a calibration valid for <= 1s.
LANES = ("clock", "control", "telemetry")


def log(path, rows):
    with path.open("x") as stream:
        for row in rows:
            stream.write(json.dumps(row, allow_nan=False) + "\n")


def estimate(channel):
    samples = []
    for _ in range(4):
        a = monotonic()
        channel.send("ping", {"a1": a})
        record, _ = channel.receive({"pong"})
        end = monotonic()
        if record["a1"] != a:
            raise ValueError("clock echo")
        samples.append(ClockBounds.exchange(a, record["b2"], record["b3"], end))
    low = max(s.lower_ns for s in samples)
    high = min(s.upper_ns for s in samples)
    if low > high:
        raise ValueError("inconsistent clock samples")
    return low - GUARD, high + GUARD, end


def receive_observations(lane, output, stop, errors, local, guard):
    try:
        with output.open("x") as stream:
            while True:
                record, _ = lane.receive({"observation"})
                if record.get("end"):
                    return
                record["received_host"] = monotonic()
                stream.write(json.dumps(record, allow_nan=False) + "\n")
                if guard and record.get("reason") == 0:
                    local.sendto(struct.pack("=2Q", record["frame"], record["host_source"]), guard)
                    if abs(record["speed_mps"]) >= .25 and not (output.parent / "moving").exists():
                        (output.parent / "moving").write_text(str(record["received_host"]))
    except Exception as exc:
        errors.append(str(exc))
    finally:
        stop.set()


def host(args):
    scope = None
    previous = 0
    samples = []
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as local:
        local.bind(str(args.local))
        os.chmod(args.local, 0o600)
        (args.output / "ready").touch(exist_ok=False)
        if not select.select([local], [], [], args.startup)[0]:
            raise TimeoutError("no original CARLA wheel sample")
        (args.output / "observing").touch(exist_ok=False)
        sockets = [socket.create_connection(("127.0.0.1", args.port + i), timeout=3) for i in range(3)]
        try:
            clk, actual, telemetry = [Session(s, args.run, lane, timeout_s=5) for s, lane in zip(sockets, LANES)]
            low, high, at = estimate(clk)
            stop = threading.Event()
            errors = []
            thread = threading.Thread(target=receive_observations, args=(telemetry, args.output / "returned.jsonl", stop, errors, local, os.getenv("STRATADRIVE_M12_LINK_GUARD")))
            thread.start()
            try:
                while not stop.is_set() and select.select([local], [], [], .5)[0]:
                    raw, _, flags, _ = local.recvmsg(PACKET.size)
                    if flags & socket.MSG_TRUNC or len(raw) != PACKET.size:
                        raise ValueError("local wheel datagram")
                    ver, session, actor, generation, epoch, frame, source, end, begin, finish, left, right = PACKET.unpack(raw)
                    observed = monotonic()
                    new_scope = session, actor, generation, epoch
                    if (ver != 1 or scope not in (None, new_scope) or frame <= previous or
                            not 0 < source <= end <= observed or begin >= finish or not all(map(math.isfinite, (left, right)))):
                        raise ValueError("wheel observation identity")
                    scope, previous = new_scope, frame
                    if observed - at >= 900_000_000:
                        low, high, at = estimate(clk)
                    row = dict(scope=list(scope), frame=frame, source=source, acquired_end=end, model_begin=begin,
                               model_end=finish, left=left, right=right, lower=low, upper=high, calibrated=at)
                    actual.send("actual", row)
                    samples.append(row)
                actual.send("end", {})
            finally:
                thread.join(6)
                log(args.output / "sent.jsonl", samples)
            if errors or thread.is_alive():
                raise RuntimeError("feedback observer return lane " + str(errors))
        finally:
            for s in sockets:
                s.close()


def target(args):
    lib = C.CDLL(str(args.library.resolve()))
    lib.m12_speed_new.argtypes = [C.c_uint32]
    lib.m12_speed_new.restype = C.c_void_p
    lib.m12_speed_free.argtypes = [C.c_void_p]
    lib.m12_speed_free.restype = None
    lib.m12_speed_step.argtypes = [C.c_void_p, C.c_uint32, C.c_uint64, C.c_uint64, C.c_uint64,
                                    C.c_double, C.c_double, C.c_bool, C.POINTER(C.c_double)]
    servers = []
    sockets = []
    try:
        for i in range(3):
            s = socket.socket()
            servers.append(s)
            s.bind(("127.0.0.1", args.port + i))
            s.listen(1)
            s.settimeout(.5)
        (args.output / "ready").touch(exist_ok=False)
        deadline = time.monotonic() + args.startup
        for s in servers:
            while time.monotonic() < deadline:
                if (args.output / "cancel").exists():
                    return
                try:
                    conn, _ = s.accept()
                except socket.timeout:
                    continue
                sockets.append(conn)
                break
            else:
                raise TimeoutError("observation lane startup")
        clk, actual, replies = [Session(s, args.run, lane, timeout_s=5) for s, lane in zip(sockets, LANES)]
        latest = None
        stopped = threading.Event()
        first = threading.Event()
        lock = threading.Lock()
        outgoing = queue.Queue(maxsize=32)
        errors = []

        def ingress():
            nonlocal latest
            try:
                while True:
                    r, _ = actual.receive({"end", "actual"})
                    if r["kind"] == "end":
                        break
                    if (len(r["scope"]) != 4 or any(type(v) is not int or v <= 0 for v in r["scope"])
                            or r["lower"] > r["upper"] or not 0 < r["source"] <= r["acquired_end"]
                            or not all(map(math.isfinite, (r["left"], r["right"])))):
                        raise ValueError("invalid observation")
                    with lock:
                        if latest and (latest["scope"] != r["scope"] or r["frame"] <= latest["frame"] or
                                       r["source"] <= latest["source"]):
                            raise ValueError("unordered wheel source or session")
                        latest = r
                    first.set()
            except Exception as exc:
                errors.append(str(exc))
            finally:
                stopped.set()
                first.set()

        def clocks():
            try:
                while not stopped.is_set():
                    if select.select([sockets[0]], [], [], .1)[0]:
                        r, _ = clk.receive({"ping"})
                        b = monotonic()
                        clk.send("pong", dict(a1=r["a1"], b2=b, b3=monotonic()))
            except Exception as exc:
                errors.append(str(exc))
                stopped.set()

        def transmit():
            try:
                while True:
                    value = outgoing.get()
                    if value is None:
                        replies.send("observation", {"end": True})
                        return
                    replies.send("observation", value)
            except Exception as exc:
                errors.append(str(exc))
                stopped.set()

        workers = [threading.Thread(target=f) for f in (ingress, clocks, transmit)]
        for worker in workers:
            worker.start()
        pi = None
        rows = []
        try:
            if not first.wait(5) or latest is None:
                raise TimeoutError("no original wheel observation")
            scope = latest["scope"]
            pi = lib.m12_speed_new(scope[3])
            if not pi:
                raise ValueError("observer initialization")
            release = monotonic() + PERIOD
            terminal_slots = 0
            while terminal_slots < 5 and len(rows) < 100_000:
                remaining = release - monotonic()
                if remaining > 0:
                    time.sleep(remaining / 1e9)
                now = monotonic()
                if now < release:
                    continue
                slot = release + ((now - release) // PERIOD) * PERIOD
                skip = (slot - release) // PERIOD
                release = slot + PERIOD
                with lock:
                    r = latest
                earliest, newest = r["source"] + r["lower"], r["source"] + r["upper"]
                upper_age = now - earliest
                fresh = (not stopped.is_set() and 0 <= now - newest and 0 <= slot - earliest <= MAX_AGE
                         and upper_age <= MAX_AGE and now - r["calibrated"] - r["lower"] < 1_000_000_000)
                acceleration = C.c_double()
                rear_speed = (r["left"] + r["right"]) * .5 * .355
                reason = lib.m12_speed_step(pi, scope[3], slot, r["frame"], earliest,
                                            rear_speed, args.target_mps, fresh, C.byref(acceleration))
                row = dict(scope=scope, frame=r["frame"], host_source=r["source"], projected_source=earliest,
                           nx_release=slot, nx_start=now, nx_end=monotonic(), skipped=skip,
                           age_min=now-newest, age_max=upper_age, speed_mps=rear_speed,
                           reason=reason, acceleration=acceleration.value if reason == 0 else None,
                           authority="observation_only")
                rows.append(row)
                outgoing.put_nowait(row)
                if stopped.is_set():
                    terminal_slots += 1
        finally:
            stopped.set()
            if pi:
                lib.m12_speed_free(pi)
            try:
                sockets[1].shutdown(socket.SHUT_RD)
            except OSError as exc:
                errors.append(str(exc))
            if workers[-1].is_alive():
                try:
                    outgoing.put(None, timeout=5)
                except queue.Full:
                    errors.append("return lane did not drain")
            for worker in workers:
                worker.join(6)
            log(args.output / "controller.jsonl", rows)
        if errors or any(w.is_alive() for w in workers):
            raise RuntimeError("observation lanes " + str(errors))
    finally:
        for s in sockets + servers:
            s.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("host", "target"))
    p.add_argument("--run", required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--startup", type=int, default=600)
    p.add_argument("--local", type=Path)
    p.add_argument("--library", type=Path)
    p.add_argument("--target-mps", type=float, default=.5)
    a = p.parse_args()
    if not 0 <= a.target_mps <= 2 or not 1 <= a.port <= 65533:
        p.error("fixture target or port")
    a.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    if a.mode == "host":
        if not a.local:
            p.error("local socket required")
        host(a)
    else:
        if not a.library:
            p.error("native library required")
        target(a)


if __name__ == "__main__":
    main()
