"""Join NX wall releases, original Plant receipts and native M11 planning."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import csv
import json
import math
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import threading
import time
from typing import NamedTuple

from audit_m11_classical import replay_input

FRAME = struct.Struct("=6Q36s4x")
RELEASE = struct.Struct("=8Q4d")
LEARNED_RELEASE = struct.Struct("=8Q4d3Q")
ACTIVE = struct.Struct("=15Q7d")
WALL_CLOCK = 0x4D31324E5857414C
PLAN_SLOT_NS = 10_000_000  # central/planning/classical_planner.hpp, kPlanSlotNs
CLASSICAL_INTERVAL_NS = 30_000_000


def planner_prefix(cpu, worker, allowed):
    if cpu is None and worker is None:
        return []
    if not cpu or not cpu.isascii() or not cpu.isdecimal() or int(cpu) not in allowed:
        raise ValueError("unavailable Learned planner CPU")
    if worker is None:
        return ["taskset", "-c", cpu]
    if (not worker.isascii() or not worker.isdecimal() or int(worker) not in allowed
            or int(worker) == int(cpu)):
        raise ValueError("unavailable Learned worker CPU")
    return ["taskset", "-c", f"{cpu},{worker}"]


class TapInbox:
    """Keep receiving Plant evidence while the planner waits for a native lookup.

    One reader, one ordered and bounded queue. The planning thread alone owns
    the frame index and still stops at each individual release.
    """
    def __init__(self, tap):
        self.tap = tap
        self.reader, self.writer = socket.socketpair(type=socket.SOCK_SEQPACKET)
        self.error = None
        self.release_times = None
        self.thread = threading.Thread(target=self._receive, name="plant-receipts")
        self.thread.start()

    def fileno(self):
        return self.reader.fileno()

    def _receive(self):
        try:
            while True:
                ready, _, _ = select.select((self.tap, self.writer), (), ())
                if self.writer in ready:
                    return
                raw = self.tap.recv(129)
                received = time.monotonic_ns()
                if not 8 <= len(raw) <= 128:
                    raise ValueError("invalid planning tap length")
                message = struct.pack("=Q", received) + raw
                if self.writer.send(message, socket.MSG_DONTWAIT) != len(message):
                    raise RuntimeError("incomplete planning tap write")
        except Exception as error:
            self.error = error
        finally:
            self.writer.shutdown(socket.SHUT_WR)

    def check(self):
        if self.error is not None:
            raise RuntimeError("planning tap reader failed") from self.error

    def receive(self):
        message = self.reader.recv(136, socket.MSG_DONTWAIT)
        self.check()
        if len(message) < 16:
            raise RuntimeError("closed planning tap")
        return message[8:], struct.unpack_from("=Q", message)[0]

    def close(self):
        self.reader.shutdown(socket.SHUT_WR)
        self.thread.join()
        self.reader.close()
        self.writer.close()
        self.check()


def read_tap(tap, frames, timing, *, batch, through_release=False):
    """Drain a bounded Classical burst before blocking on localization.

    Preserve every physical receipt. Only the latest force observation in
    the burst can be used, including a withdrawal. The fixed Learned grid
    drains receipts only through the first release. Never skip a history row
    or observe a receipt queued behind that release for the current plan.
    """
    epoch = packet = None
    for _ in range(8 if batch or through_release else 1):
        try:
            if isinstance(tap, TapInbox):
                raw, ingress = tap.receive()
            else:
                raw, ingress = tap.recv(128, socket.MSG_DONTWAIT), None
        except BlockingIOError:
            break
        (kind,) = struct.unpack_from("=Q", raw)
        if kind == 1:
            _, session, epoch, ego, frame, wall, uid = FRAME.unpack(raw)
            taken = time.monotonic_ns()
            at = taken if ingress is None else ingress
            frames[frame] = (wall, uid.decode(), session, epoch, ego, at)
            if timing:
                timing(("receipt", frame, at, at, wall, 0, 0, 0))
                if ingress is not None:
                    timing(("tap_dequeue", frame, at, taken, wall, 0, 0, 0))
            if len(frames) > 512:
                frames.popitem(last=False)
        elif kind == 2:
            packet = (LEARNED_RELEASE if len(raw) == LEARNED_RELEASE.size else RELEASE).unpack(raw)
            if ingress is not None:
                tap.release_times = (ingress, time.monotonic_ns())
            if through_release:
                break
        else:
            raise ValueError("unknown Central event")
    return epoch, packet


def joined_at_release(packet, frames, sent):
    """Defer UDP work only if the newest eligible Plant pose is already on the socket."""
    if not packet or not sent:
        return False
    for frame in reversed(frames):
        receipt = frames[frame]
        if receipt[5] <= packet[2]:
            return receipt[3] == packet[1] and frame == sent
    return False


def due_release_window(previous, frames, sent, now):
    """A later UDP sample cannot join until a new Plant receipt is dequeued.

    Only prioritize the tap during an already due Learned slot. Either a
    receipt or the actual release wakes the reader. Never synthesize a slot.
    """
    if not previous or not sent or not frames or next(reversed(frames)) != sent:
        return None
    due = previous[2] + PLAN_SLOT_NS
    if frames[sent][3] != previous[1] or not due <= now < due + PLAN_SLOT_NS:
        return None
    return due, due + PLAN_SLOT_NS - now


def joint_release(start, previous, latest_pose, frames, ack, force):
    """Start the one Classical lookup when all input messages are already here.

    The native snapshot, pose publication and planner computation all count
    against this release's 10 ms. A later arrival must use a new join.
    """
    if (not force or not ack or not ack[2] or ack[3] > start or
            start - previous < CLASSICAL_INTERVAL_NS or latest_pose not in frames or
            frames[latest_pose][5] > start or force[3] > start):
        return None
    return start, ack, force, latest_pose


def same_join(metric, snapshot, release, ack, packet):
    return (release is not None and release[1] == ack and release[2] is packet and
            metric.still_current(snapshot) and next(reversed(snapshot[1])) == release[3])


def retry_timeout(retry_at, now):
    """Wake once for inputs that arrived before the next eligible attempt."""
    return .02 if not retry_at else min(.02, max(0, retry_at - now) / 1e9)


def submit_with_pose(stream, request, pose, publish):
    """Let the native worker compute while this thread publishes the pose.

    This is the only writer and the previous reply has already been drained.
    Never let a full pipe or a large request hold up pose publication. Only
    the native *input* may precede the pose, never the dependent reference.
    """
    payload = (request + "\n").encode("ascii")
    window = None
    if len(payload) <= select.PIPE_BUF:
        fd = stream.fileno()
        os.set_blocking(fd, False)
        try:
            begin = time.monotonic_ns()
            try:
                written = os.write(fd, payload)
            except BlockingIOError:
                pass  # <= PIPE_BUF is all or nothing.
            else:
                if written != len(payload):
                    raise RuntimeError("partial atomic Classical request")
                window = (begin, time.monotonic_ns())
        finally:
            os.set_blocking(fd, True)
    publish(pose)
    if window is None:
        stream.write(request + "\n")
        stream.flush()
    return window


def validate_dispatch(message, slot, data, *, learned=False):
    """Bind the native decision to this exact request before publishing."""
    ref = message["active_reference"]
    pose, scene, force = data["pose"], data["scene"], data["force"]
    if not (len(ref) == 18 and pose and scene and force and (learned or ref[7] == 0)
            and message["release_ns"] == slot == ref[3]
            and message["scheduled_ns"] == slot + PLAN_SLOT_NS
            and slot <= message["prepared_ns"] <= ref[5] == message["decision_ns"] <= message["scheduled_ns"]
            and ref[:3] == [pose["stamp"][0], *pose["stamp"][2:]]
            and ref[8:11] == [scene["stamp"][3], scene["times"][1], force[2]]
            and ref[4] == min(ref[9], slot + 80_000_000)):
        raise ValueError("invalid early Active decision")


def verify_dispatch(message, audit):
    keys = ("release_ns", "scheduled_ns", "prepared_ns", "decision_ns", "active_reference")
    expected = 2 if message["active_reference"][7] else 1
    if audit.get("replay_selection", [])[:1] != [expected] or any(audit[k] != message[k] for k in keys):
        raise ValueError("Active decision and native audit disagree")


def force_input(packet, epoch, now):
    _, owner, sampled_slot, observed, sequence, source, expiry, profile, *bounds = packet
    if (
        owner != epoch
        or profile != 1  # AvailableForceEstimator emits ReceiverPowerLimits.
        or not all(math.isfinite(value) for value in bounds)
        or bounds[0] < 0 or bounds[1] < 0 or bounds[2] > bounds[3]
        or not sequence
        or not 0 < source <= sampled_slot <= observed < expiry
        or not sampled_slot <= now < expiry
        or (now != sampled_slot and observed > now)
        or now - source > 70_000_000
        or expiry - source > 70_000_001
    ):
        return None
    return [owner, sequence, source, expiry, *bounds, profile]


def project(snapshot, frames, ack, packet, release=None):
    """Join exact physical frame/source identities. Retain simulation and wall expiries."""
    slot = packet[2] if release is None else release
    audit, samples, owner = snapshot
    run, session, _, ego, _, _, source_clock, *_ = owner
    epoch = packet[1]
    # Usually just the last few samples supply the current and capture poses.
    # Stop once every requested source has a matching Plant receipt.
    wanted = set()
    for value in (audit["pose"], audit["capture_pose"] if ack else None):
        if value:
            wanted.update(value["sources"])
            wanted.add(value["stamp"][3])
    if ack and audit["scene"]:
        scene = audit["scene"]
        wanted.update((scene["stamp"][3], scene["times"][0]))
        wanted.update(t["identity"][2] for t in scene["tracks"])
    indexed = {}
    for frame in reversed(samples):
        if not wanted:
            break
        source = samples[frame][0]
        if source not in wanted:
            continue
        receipt = frames.get(frame)
        if receipt and receipt[1:5] == (run, session, epoch, ego) and receipt[5] <= slot:
            indexed[source] = (frame, receipt[0])
            wanted.remove(source)

    def stamp(raw):
        e, clock, frame, original = raw
        if e != session or clock != source_clock or indexed[original][0] != frame:
            raise ValueError("source identity")
        return [epoch, WALL_CLOCK, frame, indexed[original][1]]

    def pose(value):
        if not value:
            return None
        return dict(
            value,
            stamp=stamp(value["stamp"]),
            sources=[indexed[x][1] for x in value["sources"]],
        )

    data = dict(release_ns=slot, pose=None, capture_pose=None, scene=None, force=None)
    if epoch != session:
        return data, None
    data["force"] = force_input(packet, epoch, slot)
    imu = None
    try:
        current = pose(audit["pose"])
        if current and current["stamp"][3] <= slot:
            data["pose"] = current
            acceleration = samples[current["stamp"][2]][1]
            if acceleration and current["sources"][0] == current["stamp"][3]:
                imu = [*current["stamp"], acceleration[0]]
        scene = audit["scene"]
        if not scene or not audit["capture_pose"]:
            return data, imu
        original = scene["stamp"]
        if (
            not ack or ack[:3] != (original[2], original[3], True) or ack[3] > slot
        ) or tuple(scene["pair"]) != owner[2:6]:
            return data, imu
        capture = stamp(original)
        times = scene["times"]
        expires = capture[3] + times[1] - original[3]
        if (
            not original[3] <= audit["release_ns"] < times[1]
            or not capture[3] <= slot < expires
        ):
            return data, imu
        tracks = []
        for track in scene["tracks"]:
            ident, frame, source, expiry = track["identity"]
            if indexed[source][0] != frame:
                raise ValueError("track source")
            start = indexed[source][1]
            tracks.append(
                dict(track, identity=[ident, frame, start, start + expiry - source])
            )
        history = pose(audit["capture_pose"])
        if history["stamp"] == capture and indexed[times[0]][1] <= slot:
            data.update(
                capture_pose=history,
                scene=dict(
                    scene,
                    stamp=capture,
                    tracks=tracks,
                    times=[indexed[times[0]][1], expires, *times[2:]],
                ),
            )
    except (KeyError, ValueError):
        pass  # Missing source receipts never acquire an estimated timestamp.
    return data, imu


def project_live_pose(snapshot, frames, epoch, now):
    """Join an independent pose to a Plant receipt in either arrival order."""
    if not snapshot:
        return None
    state, _ = project(snapshot, frames, None, (2, epoch, now, now, 0, 0, 0, 0, 0, 0, 0, 0))
    return state["pose"]


class PendingPoses:
    """Keep native localization outputs until their own Plant receipts arrive."""
    def __init__(self):
        self.items = OrderedDict()
        self.through = 0

    def remember(self, snapshot):
        if not snapshot:
            self.items.clear()
            return
        audit, samples, owner = snapshot
        self.through = next(reversed(samples))
        pose = audit["pose"]
        if not pose or pose["status"] != 1 or pose["stamp"][2] != self.through:
            self.items.clear()
            return
        # A snapshot owns a frozen copy of the sample index. Never cache a
        # projected wall stamp, a scene, a force estimate, or a plan here.
        self.items[self.through] = (dict(pose=pose, scene=None), samples, owner)
        if len(self.items) > 4:
            self.items.popitem(last=False)

    def ready(self, frames, epoch, now, offered):
        for n in reversed(self.items):
            if n <= offered:
                break
            if n not in frames:
                continue
            pose = project_live_pose(self.items[n], frames, epoch, now)
            if pose:
                imu, gnss, wheel = pose["sources"]
                if now <= min(imu + 20_000_000, gnss + 149_999_999, wheel + 30_000_000):
                    return pose
                break
        return None


def pose_covers_decision(pose, slot):
    """Require validity through the last permitted native decision instant."""
    imu, gnss, wheel = pose["sources"]
    return slot + PLAN_SLOT_NS <= min(imu + 20_000_000, gnss + 149_999_999,
                                      wheel + 30_000_000, pose["stamp"][3] + 30_000_000)


def explicitly_unavailable(data):
    pose, scene = data["pose"], data["scene"]
    return bool((pose and pose["status"] != 1) or (scene and scene["status"] == 2))


def covers_classical_slot(data):
    # An explicit invalidation must reach the native supervisor. Missing or
    # expiring inputs, however, must not consume the 30 ms attempt interval.
    pose, scene, force = data["pose"], data["scene"], data["force"]
    if explicitly_unavailable(data):
        return True
    if not (pose and scene and data["capture_pose"] and force):
        return False
    release = data["release_ns"]
    decision = release + PLAN_SLOT_NS
    return (pose_covers_decision(pose, release) and force[3] > decision and
            scene["times"][1] >= decision + PLAN_SLOT_NS)


def admitted_snapshot(current, previous, ack):
    """Keep the audited capture while a newer scene awaits admission."""
    if not current or not previous or not ack or not ack[2]:
        return current
    audit, samples, owner = current
    old, _, old_owner = previous
    candidate, admitted = audit["scene"], old["scene"]
    if (owner != old_owner or not candidate or not admitted or
            admitted["stamp"][2:] != list(ack[:2]) or candidate["stamp"][2] <= ack[0]):
        return current
    # project() rechecks the current simulation time, wall lifetime, arrival, and all identities.
    return dict(audit, scene=admitted, capture_pose=old["capture_pose"]), samples, owner


def fixed_snapshot(current, pending, frames, epoch, slot):
    """Select a real localization available on the original Learned grid."""
    if not current:
        return current
    audit, samples, owner = current
    pose = audit["pose"]
    if not pose or pose["status"] != 1:
        return current
    n = pose["stamp"][2]
    if n in frames and frames[n][5] <= slot:
        return current
    # The newest UDP sample may precede its Plant receipt. Never backdate
    # that receipt or substitute a pose for an explicit withdrawal.
    eligible = pending.ready(frames, epoch, slot, 0)
    if not eligible:
        return current
    prior = eligible["stamp"][2]
    cached, _, identity = pending.items[prior]
    if prior >= n or identity != owner or prior not in samples:
        return current
    return dict(audit, pose=cached["pose"]), samples, owner


class LateGridPose(NamedTuple):
    """Identity only. A late receipt cannot give the missed slot an input."""
    epoch: int
    slot: int
    publication: tuple
    stamp: tuple
    ack: tuple
    scene_times: tuple


def late_grid_pose(snapshot, frames, epoch, slot, ack, publication, received):
    if not snapshot or not publication or not ack or not ack[2] or ack[3] > slot:
        return None
    audit, samples, owner = snapshot
    pose, scene = audit["pose"], audit["scene"]
    if not pose or pose["status"] != 1 or not scene or scene["status"] == 2:
        return None
    n, sent = publication
    receipt = frames.get(n)
    if (not receipt or receipt[1:5] != (owner[0], owner[1], epoch, owner[3]) or
            not receipt[0] <= slot < receipt[5] <= sent <= received or
            n != next(reversed(samples)) or epoch != owner[1] or
            pose["stamp"] != [epoch, owner[6], n, samples[n][0]] or
            scene["stamp"] != [epoch, owner[6], *ack[:2]] or not scene.get("times")):
        return None
    return LateGridPose(epoch, slot, publication, tuple(pose["stamp"]), tuple(ack), tuple(scene["times"]))


def ordered_grid_pose(current, pending, frames, epoch, slot, previous, arrival, publication, now, *,
                      pair_frame=None, ack=None):
    """Preserve a single intervening pose across adjacent plan slots.

    Both publications can finish before release when the previous slot
    just deferred the first one. The Controller still gets both poses.
    """
    if not current or not previous or not arrival:
        return current
    audit, samples, owner = current
    pose, scene = audit["pose"], audit["scene"]
    if not pose or pose["status"] != 1 or not scene or scene["status"] == 2:
        return current
    n = pose["stamp"][2]
    received_frame, received_at, published = arrival
    late = isinstance(previous, LateGridPose)
    if (previous[:2] != (epoch, slot - PLAN_SLOT_NS) or (not late and previous[2] != n - 2) or
            pair_frame not in (None, n) or received_frame != n or not published or published[0] != n - 1 or
            not publication or publication[0] != n or published[1] > slot or publication[1] > now or
            not published[1] <= received_at <= publication[1] or
            n not in frames or frames[n][5] > slot or n - 1 not in pending.items or
            n != next(reversed(samples)) or not project_live_pose(current, frames, epoch, slot)):
        return current
    cached, original, identity = pending.items[n - 1]
    stamp = scene["stamp"]
    if late:
        if (publication[1] <= slot or published != previous.publication or
                tuple(cached["pose"]["stamp"]) != previous.stamp or
                not ack or tuple(ack) != previous.ack or stamp != [epoch, owner[6], *ack[:2]] or
                not scene.get("times") or tuple(scene["times"]) != previous.scene_times):
            return current
    elif publication[1] <= slot:
        # Do not switch an ordinary slot to an older pose. Only finish the
        # preceding slot's explicit deferral when both arrived in this interval.
        if previous[4:] != (n - 1,) or published[1] <= previous[1]:
            return current
    if (identity != owner or n - 1 not in samples or original[n - 1] != samples[n - 1] or
            not samples[n - 1][1] or cached["pose"]["stamp"][3] >= pose["stamp"][3]):
        return current
    # The camera and localization advance independently. A newly admitted
    # scene can accompany this pose only if its capture and admission already
    # precede the pose in simulation time. Keep its own tracks and expiry.
    if late or previous[3] != stamp[2]:
        capture = audit.get("capture_pose")
        if (not ack or not ack[2] or list(ack[:2]) != stamp[2:] or ack[3] > slot or
                not capture or capture["stamp"] != stamp or not scene.get("times") or
                stamp[2] > n - 1 or (not late and previous[3] >= stamp[2]) or
                not stamp[3] <= scene["times"][0] <= original[n - 1][0] < scene["times"][1]):
            return current
    prior = project_live_pose((cached, samples, owner), frames, epoch, slot)
    if not prior:
        return current
    imu, gnss, wheel = prior["sources"]
    if not (imu == wheel == prior["stamp"][3] and now < min(imu + 20_000_000, gnss + 150_000_000)):
        return current
    return dict(audit, pose=cached["pose"]), samples, owner


def reader_scheduler(stack):
    # Reading /proc drops the GIL twice per slot. Keep this intrusive probe
    # independent from the wall and thread CPU counters needed by the audit.
    if os.environ.get("STRATADRIVE_M13_READER_SCHEDSTAT") == "1":
        try:
            return stack.enter_context(open("/proc/thread-self/schedstat", "rb", buffering=0))
        except OSError:
            pass
    return None


def scheduler_wait(stream):
    """Cumulative runnable delay for the thread which opened schedstat."""
    if stream is None:
        return None
    try:
        raw = os.pread(stream.fileno(), 96, 0)
        fields = raw.split()
        if raw.endswith(b"\n") and len(fields) == 3 and fields[1].isdigit():
            return int(fields[1])
    except OSError:
        pass
    return None


class PreparationTiming:
    """Only the planning reader writes these samples, before issuing native input."""
    def __init__(self, scheduler):
        self.scheduler = scheduler
        self.samples = {}
        self.mark("begin")
        self.wait = scheduler_wait(scheduler)
        self.mark("sampled")

    def mark(self, stage):
        self.samples[stage] = (time.monotonic_ns(), time.thread_time_ns())

    def finish(self):
        self.mark("serialized")
        end = scheduler_wait(self.scheduler)
        self.mark("end")
        result = dict(samples=self.samples)
        if self.wait is not None and end is not None and end >= self.wait:
            result["runqueue_ns"] = end-self.wait
        return result


class PlannerReplies:
    """One native request in flight. Never enqueue an old slot behind a busy planner."""

    def __init__(self):
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="NX-plan-reply")
        self.pending = None

    def submit(self, consume, *args):
        if self.pending is not None:
            raise RuntimeError("overlapping native planner requests")
        self.pending = self.worker.submit(consume, *args)

    def join(self, *, wait=True):
        if self.pending is not None and (wait or self.pending.done()):
            prior, self.pending = self.pending, None
            prior.result()

    def close(self):
        try:
            self.join()
        finally:
            self.worker.shutdown()


class LivePlanning:
    def __init__(self, args, metric):
        self.args, self.metric = args, metric
        self.host_ack = None
        self.native_ack = None
        self.dispatch_lock = threading.Lock()
        self.metric_wake = None
        if os.environ.get("STRATADRIVE_M13_WALL_ACTIVE") == "classical":
            self.metric_wake = socket.socketpair(type=socket.SOCK_DGRAM)
            for endpoint in self.metric_wake:
                endpoint.setblocking(False)
        self.stop = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self.run, name="NX-live-planning")
        self.thread.start()

    def admit_metric(self, frame, source, scene, receipt):
        if scene.get("accepted") is not True:
            return
        if ((scene["frame"], scene["source_ns"]) != (frame, source) or
                not source <= scene["admitted_ns"] < scene["expires_ns"] <= source + 200_000_000):
            raise ValueError("native Active metric admission identity")
        with self.dispatch_lock:
            self.native_ack = (frame, source, True, receipt)
        if self.metric_wake:
            try:
                self.metric_wake[1].send(b"m")
            except BlockingIOError:
                pass  # A pending notification already wakes the same consumer.

    def send_reference(self, ack, expiry, payload, offer):
        # Only the nonblocking datagram send shares the ACK publication
        # lock. Localization, model execution and logging never hold it.
        with self.dispatch_lock:
            checked = time.monotonic_ns()
            current = self.native_ack
            sent = bool(ack and current == ack and checked < expiry and offer(payload))
            return sent, (checked, current), time.monotonic_ns() if sent else None

    def close(self):
        self.stop.set()
        self.thread.join()
        if self.metric_wake:
            for endpoint in self.metric_wake:
                endpoint.close()
        if self.error:
            raise RuntimeError("live planner failed") from self.error

    def run(self):
        try:
            with ExitStack() as stack:
                self.observe(stack)
        except Exception as exc:
            import traceback

            traceback.print_exc()
            self.error = exc

    def observe(self, stack):
        args = self.args
        folder, planner, manifest, route = map(Path, args.live_planner)
        active = os.environ.get("STRATADRIVE_M13_WALL_ACTIVE", "")
        if active not in ("", "classical", "learned"):
            raise ValueError("invalid wall planner mode")
        frames = OrderedDict()
        pose_socket = stack.enter_context(
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        )
        pose_socket.bind((args.bind, args.port + 1))
        tap = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM))
        engines = []
        commands = ([manifest, "nominal"],) if active else ([], [manifest, "nominal"])
        prefix = []
        cpu = os.environ.get("STRATADRIVE_M13_LEARNED_CPU")
        if active == "learned":
            prefix = planner_prefix(cpu, os.environ.get("STRATADRIVE_M13_WORKER_CPU"), os.sched_getaffinity(0))
        for extra in commands:
            proc = subprocess.Popen(
                [*prefix, planner, route, "0.5", *extra],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=dict(
                    os.environ,
                    STRATADRIVE_REPLAY_PROFILE_FOLLOWING="1",
                    STRATADRIVE_LIVE_PLAN_SLOT="1",
                    STRATADRIVE_M13_WALL_ACTIVE=active if extra else "",
                    STRATADRIVE_M13_EARLY_REFERENCE="1" if active else "",
                ),
            )

            def finish(p=proc):
                p.stdin.close()
                try:
                    if p.wait(timeout=5):
                        raise RuntimeError("native planner exited unsuccessfully")
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                    raise
                finally:
                    p.stdout.close()

            stack.callback(finish)
            engines.append(proc)
        # Pin only this socket/pose reader. The native planner has already
        # inherited its own mask and the camera thread keeps its original one.
        reader_cpu = os.environ.get("STRATADRIVE_M13_PLANNING_IO_CPU")
        if active == "learned" and reader_cpu is not None:
            if (not reader_cpu.isdecimal() or int(reader_cpu) not in os.sched_getaffinity(0) or
                    (cpu is not None and int(reader_cpu) == int(cpu))):
                raise ValueError("unavailable or shared Learned IO CPU")
            os.sched_setaffinity(0, {int(reader_cpu)})

        while not (folder / "route-points.txt").exists():
            if self.stop.wait(0.01):
                return
        if (
            route.read_bytes()
            != b"PROFILE M11-3\n" + (folder / "route-points.txt").read_bytes()
        ):
            raise ValueError("live route differs from Central route")
        endpoint = folder / "plan.sock"
        tap.bind(str(endpoint))
        stack.callback(endpoint.unlink, missing_ok=True)
        out = stack.enter_context((folder / "live-plan.jsonl").open("x"))
        timing = None
        if active and os.environ.get("STRATADRIVE_M13_POSE_TIMING") == "1":
            stream = stack.enter_context((folder / "pose-pipeline.csv").open("x", buffering=65536, newline=""))
            writer = csv.writer(stream)
            trace_lock = threading.Lock()

            def timing(row):
                with trace_lock:
                    writer.writerow(row)

            timing(("event", "frame", "begin_ns", "end_ns", "source_ns", "imu_ns", "gnss_ns", "wheel_ns"))
        target = str(folder / "active.sock")
        def offer(payload):
            try:
                tap.sendto(payload, socket.MSG_DONTWAIT, target)
                return True
            except (FileNotFoundError, ConnectionRefusedError, BlockingIOError):
                return False

        previous = previous_ack = None
        last_offered_pose = 0
        last_attempt = last_scene = last_expiry = last_classical_dispatch = 0
        retry_at = 0
        last_force_packet = None
        inbox = tap
        if active == "learned" and os.environ.get("STRATADRIVE_M13_TAP_READER") == "1":
            inbox = TapInbox(tap)
            stack.callback(inbox.close)
        watches = [inbox, pose_socket]
        release_first = isinstance(inbox, TapInbox) and os.environ.get("STRATADRIVE_M13_RELEASE_FIRST") == "1"
        grid_pose = active == "learned" and os.environ.get("STRATADRIVE_M13_GRID_POSE") == "1"
        if grid_pose and (not timing or not isinstance(inbox, TapInbox)):
            raise ValueError("ordered grid poses require Plant and pose timing")
        last_publication = arrival = previous_grid = None
        wake = self.metric_wake[0] if self.metric_wake else None
        if wake:
            watches.append(wake)

        # During Learned inference the receiver continues to publish poses.
        # Serialize the monotonic frame check and send with the reply worker.
        pose_lock = threading.Lock()

        def offer_pose(pose):
            with pose_lock:
                return publish_pose(pose)

        def publish_pose(pose):
            nonlocal last_offered_pose, last_publication
            if not pose or pose["status"] != 1:
                return False
            epoch, _, frame, source = pose["stamp"]
            if frame <= last_offered_pose:
                return True
            imu, gnss, wheel = pose["sources"]
            start = time.monotonic_ns() if timing else 0
            sent = offer(ACTIVE.pack(1, epoch, frame, source, *([0] * 8),
                                     imu, wheel, gnss, *pose["state"][:3], *([0.] * 4)))
            if timing:
                end = time.monotonic_ns()
                if grid_pose and sent:
                    last_publication = (frame, end)
                timing(("sent" if sent else "blocked", frame, start, end,
                        source, imu, gnss, wheel))
            if not sent:
                return False
            last_offered_pose = frame
            return True

        def receive_pose(ready):
            nonlocal arrival
            if pose_socket in ready:
                raw, peer = pose_socket.recvfrom(16384)
                arrived = time.monotonic_ns() if timing else 0
                if peer[0] == args.target and frames:
                    meta = json.loads(raw)
                    _, scoped_run, session, epoch, ego, _ = next(
                        reversed(frames.values())
                    )
                    if (meta["run"], int(meta["session"]), int(meta["ego"])) == (
                        scoped_run,
                        session,
                        ego,
                    ) and session == epoch:
                        pushed = time.monotonic_ns() if timing else 0
                        if grid_pose and meta["poses"]:
                            n = meta["poses"][-1][0]
                            arrival = (n, arrived, last_publication) if n > self.metric.last_pose else None
                        self.metric.push(meta, overlapping=True, request_plan=active == "learned")
                        if timing and meta["poses"]:
                            n, stamp = meta["poses"][-1][:2]
                            timing(("udp", n, arrived, pushed, stamp, 0, 0, 0))
                            timing(("push", n, pushed, time.monotonic_ns(), stamp, 0, 0, 0))
                        return True
            return False

        pending = PendingPoses() if active else None

        def join_pending(epoch):
            at = time.monotonic_ns()
            pose = pending.ready(frames, epoch, at, last_offered_pose)
            if pose:
                n = pose["stamp"][2]
                if timing:
                    source = pending.items[n][0]["pose"]["stamp"][3]
                    timing(("cached", n, at, time.monotonic_ns(), source, 0, 0, 0))
                offer_pose(pose)

        replies = PlannerReplies() if active == "learned" else None
        scheduler = None
        if replies:
            stack.callback(replies.close)
            if timing:
                scheduler = reader_scheduler(stack)

        def finish_slot(slot, packet, data, snap, ack, metric_event, pose_event, retry,
                        shared, request_window, received, prior_expiry, controller_request, native_submit,
                        pair_frame, preparation, release_times, priority, grid_successor):
            nonlocal last_scene, last_expiry, last_classical_dispatch
            if active:
                learned = json.loads(engines[0].stdout.readline())
            else:
                classic, learned = (json.loads(p.stdout.readline()) for p in engines)
            early = learned.get("dispatch") is True
            if early:
                if not active:
                    raise ValueError("unexpected early planner decision")
                validate_dispatch(learned, slot, data, learned=active == "learned")
            ready = learned["prepared_ns"]
            deadline = learned["scheduled_ns"]
            emitted = time.monotonic_ns()
            scene, force = data["scene"], data["force"]
            selection = learned.get("replay_selection")
            usable = bool(
                ready <= deadline
                and scene
                and force
                and (self.native_ack if active else self.host_ack) == ack
                and emitted < min(scene["times"][1], force[3], slot + 50_000_000)
            )
            reference = learned.get("active_reference")
            dispatch_check = None
            with pose_lock:
                # Capture the frame observed at dispatch, even if the reader
                # publishes another pose while the full audit is in transit.
                offered = False
                if active and reference and usable and publish_pose(data["pose"]):
                    # Use the same socket to publish a pose at least as recent as
                    # the plan anchor before exporting the dependent plan.
                    payload = ACTIVE.pack(2, *reference[:11], 0, 0, 0, *reference[11:])
                    if replies:
                        end = min(reference[4], scene["times"][1], force[3], slot + 50_000_000)
                        offered, dispatch_check, submitted = self.send_reference(ack, end, payload, offer)
                    else:
                        offered = offer(payload)
                    if offered:
                        last_scene, last_expiry = scene["stamp"][2], reference[4]
                elif active and (learned.get("active_stop") or (selection and selection[0] == 3)):
                    offered = offer(ACTIVE.pack(3, packet[1], 0, 0, 0, 0,
                                                learned["decision_ns"], *([0] * 8), *([0.] * 7)))
                last_classical_dispatch = reference[6] if offered and reference and not reference[7] else 0
                if dispatch_check is None:
                    submitted = time.monotonic_ns() if offered else None
                pose_at_dispatch = last_offered_pose
            if early:
                audit = json.loads(engines[0].stdout.readline())
                verify_dispatch(learned, audit)
                learned = audit
                selection = learned["replay_selection"]
            if active:
                classic = learned["classical_audit"]
            record = dict(
                slot=slot,
                provider=packet[3],
                force_observation_slot=packet[2],
                metric_event=metric_event,
                pose_event=pose_event,
                interval_retry=retry,
                joint_snapshot=shared,
                request_before_pose_ns=request_window,
                classical_input_ns=learned.get("classical_input_ns"),
                received=received,
                native_submit_ns=native_submit,
                ready=ready,
                classical_ready=learned.get("classical_prepared_ns"),
                learned_ready=learned.get("learned_prepared_ns"),
                inference_wall_ns=learned.get("wall_ns"),
                admission_ns=learned.get("admission_ns"),
                prior_offer_expiry_ns=prior_expiry,
                controller_request=controller_request,
                history_only=learned.get("history_only", False),
                native_decision=learned["decision_ns"],
                observed=emitted,
                dispatch_check=dispatch_check,
                dispatch_ns=submitted,
                early_reference=early,
                run=self.metric.owner[0] if self.metric.owner else None,
                epoch=packet[1],
                raw_force=packet[4:],
                force=force,
                original_pose=snap[0]["pose"]["stamp"]
                if snap and snap[0]["pose"]
                else None,
                host_ack=self.host_ack if active else ack,
                native_metric_ack=ack if active else None,
                reactive_release=active == "classical",
                fixed_live_decision=active == "learned",
                decision_period_ns=learned.get("decision_period_ns"),
                pose_sources_ns=data["pose"]["sources"] if data["pose"] else None,
                pose=data["pose"]["stamp"] if data["pose"] else None,
                scene=scene["stamp"] if scene else None,
                scene_expiry=scene["times"][1] if scene else None,
                classical=classic["candidate"],
                classical_reason=classic["reason"],
                learned_status=learned["status"],
                moving_timeout=learned.get("moving_timeout", False),
                learned_expiry=learned["expires_ns"],
                learned_raw=learned.get("raw"),
                learned_candidate={
                    key: learned[key]
                    for key in (
                        "model_revision",
                        "scene_source_ns",
                        "capture_frame",
                        "pose_source_ns",
                        "force_source_ns",
                        "gate_reason",
                        "adjusted",
                    )
                    if key in learned
                }
                if "model_revision" in learned
                else None,
                raw_pose_sources=snap[0]["pose"]["sources"]
                if snap and snap[0]["pose"]
                else None,
                raw_scene=snap[0]["scene"]["stamp"]
                if snap and snap[0]["scene"]
                else None,
                raw_scene_times=snap[0]["scene"]["times"]
                if snap and snap[0]["scene"]
                else None,
                capture_pose=data["capture_pose"]["stamp"]
                if data["capture_pose"]
                else None,
                latest_loc_frame=next(reversed(snap[1])) if snap else None,
                supervisor=selection,
                timely_selection=selection if usable else None,
                authority="controller-candidate" if active else "shadow",
                active_reference=reference,
                active_offered=offered,
                active_pose_ordered=bool(offered and reference and pose_at_dispatch >= reference[1]),
                active_pose_frame=pose_at_dispatch if active else None,
                active_stop=learned.get("active_stop", False),
            )
            if replies:
                record.update(learned_sequence=learned["sequence"],
                              release_return_ns=learned["release_return_ns"])
                if pair_frame is not None:
                    record["pair_input_frame"] = pair_frame
                if preparation is not None:
                    record["preparation_timing"] = preparation
                if release_times is not None:
                    record["tap_release_ns"] = release_times
                if priority is not None:
                    record["pose_deferral"] = priority
                if grid_successor is not None:
                    record["grid_successor"] = grid_successor
                for field in ("skipped_submit_ns", "submitted_ns", "worker_timing", "discarded_completion",
                              "empty_phase", "expired_repeat"):
                    if field in learned:
                        record[field] = learned[field]
            out.write(json.dumps(record, allow_nan=False) + "\n")
            if timing and record["pose"]:
                timing(("planner", record["pose"][2], slot, time.monotonic_ns(),
                        record["pose"][3], 0, 0, 0))

        while not self.stop.is_set():
            timeout = retry_timeout(retry_at, time.monotonic_ns()) if retry_at else .02
            readable, _, _ = select.select(watches, [], [], timeout)
            before = last_offered_pose
            priority = None
            if release_first and pose_socket in readable and inbox not in readable:
                start = time.monotonic_ns()
                window = due_release_window(last_force_packet, frames, before, start)
                if window and select.select([inbox], [], [], window[1] / 1e9)[0]:
                    readable.append(inbox)
                    priority = dict(expected_slot_ns=window[0], start_ns=start, frame=before)
            pose_changed = receive_pose(readable) if pending is None else False
            packet = None
            if inbox in readable:
                epoch, packet = read_tap(inbox, frames, timing, batch=active == "classical",
                                         through_release=active == "learned")
                if packet is not None:
                    last_force_packet = packet
                if epoch is not None:
                    pose_changed = True
                    if pending is not None:
                        join_pending(epoch)
            # A newer UDP sample cannot replace the pose of a slot already
            # closed by the Plant receipt cutoff. Submit before another LOC.
            defer_udp = active == "learned" and joined_at_release(packet, frames, last_offered_pose)
            if not defer_udp or before != last_offered_pose:
                priority = None
            if pending is not None and not defer_udp and receive_pose(readable):
                pose_changed = True
                # A Plant receipt may have arrived while native Metric owned
                # the lock. Join it before paying for another PLAN round trip.
                if active == "classical" or packet is None:
                    epoch, latest = read_tap(inbox, frames, timing, batch=active == "classical",
                                             through_release=active == "learned")
                    if latest is not None:
                        packet = last_force_packet = latest
                    if epoch is not None:
                        join_pending(epoch)
            # One lookup per join. Never carry a snapshot to another wake.
            joint = snapshot = deferred_pose = None
            if (active and frames and pose_changed and self.metric.last_pose > last_offered_pose and
                    (pending is None or self.metric.last_pose > pending.through)):
                started = time.monotonic_ns()
                if active == "classical":
                    joint = joint_release(started, last_attempt, self.metric.last_pose, frames,
                                          self.native_ack, last_force_packet)
                pose_query = [] if active == "learned" else None
                snapshot = self.metric.snapshot(pose_query=pose_query)
                ready_at = time.monotonic_ns()
                if pending is not None:
                    pending.remember(snapshot)
                epoch = next(reversed(frames.values()))[3]
                projected = project_live_pose(snapshot, frames, epoch, ready_at)
                if timing and snapshot and snapshot[0]["pose"]:
                    _, _, n, stamp = snapshot[0]["pose"]["stamp"]
                    timing(("snapshot", n, started, ready_at, stamp, 0, 0, 0))
                    if pose_query and pose_query[0][:2] == (n, stamp):
                        _, _, sent, event = pose_query[0]
                        timing((event, n, sent, ready_at, stamp, 0, 0, 0))
                    timing(("joined" if projected else "unmatched", n, ready_at, time.monotonic_ns(),
                            stamp, 0, 0, 0))
                # Only defer a newly joined Classical pose. When no decision
                # is due, keep the independent Controller path immediate.
                if joint and projected and projected["status"] == 1 and projected["stamp"][2] == joint[3]:
                    deferred_pose = projected
                else:
                    offer_pose(projected)
            pose_event = pending is not None and last_offered_pose > before
            metric_event = wake in readable
            if metric_event:
                for _ in range(8):
                    try:
                        wake.recv(1)
                    except BlockingIOError:
                        break
            received = time.monotonic_ns()
            trace = PreparationTiming(scheduler) if replies and packet and timing else None
            retry = bool(retry_at and received >= retry_at)
            if active == "classical" and (metric_event or pose_event or retry or deferred_pose):
                packet = last_force_packet
            if replies:
                # No backpressure on pose-only wakes. A subsequent decision
                # must see the previous dispatch and any audit failure.
                replies.join(wait=packet is not None)
            if packet is None:
                continue
            if trace:
                trace.mark("joined")
            controller_request = None
            if active == "learned":
                if len(packet) != 15:
                    raise ValueError("missing Learned Controller observation")
                controller_request, packet = packet[12:], packet[:12]
            # A Classical attempt is released on the actual join, not on a
            # force sampling grid which may predate the pose or Metric ACK.
            slot = received if active == "classical" else packet[2]
            ack = self.native_ack if active else self.host_ack
            if active == "learned" and ack and ack[3] > slot:
                # Preserve the input history at release. A superseded scene
                # still cannot be offered to Central (checked again below).
                ack = previous_ack
            if active == "classical" and slot - last_attempt < CLASSICAL_INTERVAL_NS:
                retry_at = last_attempt + CLASSICAL_INTERVAL_NS
                continue
            # Rejoin the actual inputs at wake time, including their original
            # source times and expiry. A rejected retry waits for new evidence.
            retry_at = 0
            shared = same_join(self.metric, snapshot, joint, ack, packet)
            pair_frame = None
            if trace:
                trace.mark("lookup")
            if shared:
                slot = joint[0]
                snap = snapshot
            else:
                if deferred_pose:
                    offer_pose(deferred_pose)
                    deferred_pose = None
                    pose_event = last_offered_pose > before
                snap = None
                if active == "learned" and joined_at_release(packet, frames, last_offered_pose):
                    snap = self.metric.pair_input(last_offered_pose, ack, slot)
                    if snap:
                        pair_frame = snap[0]["pose"]["stamp"][2]
                if not snap:
                    snap = self.metric.snapshot(reuse=active == "learned", trace=trace)
            if trace:
                trace.mark("snapshot")
            grid_successor = None
            if active == "learned":
                snap = fixed_snapshot(snap, pending, frames, packet[1], slot)
            # Order poses against exactly the scene project() will use.
            # Metric may already have advanced while a release was in flight.
            admitted = admitted_snapshot(snap, previous, ack)
            if (grid_pose and priority is None and admitted and ack and ack[2] and
                    (admitted is snap or not isinstance(previous_grid, LateGridPose)) and
                    admitted[0]["scene"] and admitted[0]["scene"]["stamp"][2:] == list(ack[:2]) and
                    last_publication and last_publication[1] <= received):
                chosen = ordered_grid_pose(admitted, pending, frames, packet[1], slot, previous_grid,
                                           arrival, last_publication, time.monotonic_ns(), pair_frame=pair_frame, ack=ack)
                if chosen is not admitted:
                    grid_successor = snap[0]["pose"]["stamp"][2]
                    # Keep the raw Metric stamp and the frozen PAIR's latest
                    # frame in the record, along with the pose actually used.
                    snap = (dict(snap[0], pose=chosen[0]["pose"]), snap[1], snap[2])
                    admitted = chosen
            if trace:
                trace.mark("fixed")
            data, imu = (
                project(admitted, frames, ack, packet, slot)
                if admitted
                else (
                    dict(
                        release_ns=slot,
                        pose=None,
                        capture_pose=None,
                        scene=None,
                        force=None,
                    ),
                    None,
                )
            )
            if snap and ack and ack[2] and snap[0]["scene"] and snap[0]["scene"]["stamp"][2:] == list(ack[:2]):
                previous, previous_ack = snap, ack
            scene = data["scene"]
            if grid_pose:
                previous_grid = ((packet[1], slot, data["pose"]["stamp"][2], scene["stamp"][2], grid_successor)
                                 if data["pose"] and scene and imu else None)
                if not data["pose"] and not scene and snap is admitted:
                    previous_grid = late_grid_pose(snap, frames, packet[1], slot, ack, last_publication, received)
            if active == "classical":
                if not covers_classical_slot(data):
                    offer_pose(deferred_pose)
                    continue
                if not explicitly_unavailable(data) and scene["stamp"][2] == last_scene:
                    candidate_expiry = min(slot + 80_000_000, scene["times"][1])
                    if candidate_expiry - last_expiry < 10_000_000:
                        offer_pose(deferred_pose)
                        continue
                last_attempt = slot
            prior_expiry = last_expiry
            if trace:
                trace.mark("projected")
            line = replay_input(data)
            learned_input = line + (" 1 " + " ".join(map(str, imu)) if imu else " 0")
            if active == "learned":
                learned_input += " " + " ".join(map(str, (prior_expiry, *controller_request, last_classical_dispatch)))
            preparation = trace.finish() if trace else None
            native_submit = time.monotonic_ns()
            request_window = None
            if deferred_pose:
                request_window = submit_with_pose(engines[0].stdin, learned_input, deferred_pose, offer_pose)
                pose_event = last_offered_pose > before
            else:
                inputs = (learned_input,) if active else (line, learned_input)
                for engine, request in zip(engines, inputs):
                    engine.stdin.write(request + "\n")
                    engine.stdin.flush()
            # All inputs and their admission clocks are frozen before the worker
            # starts. The worker checks the current ACK again at dispatch.
            args_for_reply = (slot, packet, data, snap, ack, metric_event, pose_event, retry, shared,
                              request_window, received, prior_expiry, controller_request, native_submit, pair_frame,
                              preparation, inbox.release_times if isinstance(inbox, TapInbox) else None, priority,
                              grid_successor)
            if replies:
                replies.submit(finish_slot, *args_for_reply)
            else:
                finish_slot(*args_for_reply)
