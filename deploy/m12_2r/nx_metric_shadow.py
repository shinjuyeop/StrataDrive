"""Feed the trusted, read-only M11 executable in a separate process on the NX."""

import json
import mmap
import os
import struct
import subprocess
import threading
import time
from collections import OrderedDict
from contextlib import ExitStack


DEPTH_BYTES = 960 * 576 * 4
DEPTH_STAMP = struct.Struct("=4Q")


class NativeMetricShadow:
    def __init__(self, executable, *, prefetch_plan=False, shared_depth=False):
        self._depth = None
        args = [executable, "--nano960-shadow"]
        if shared_depth:
            import fcntl
            fd = os.memfd_create("metric-depth", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
            try:
                os.ftruncate(fd, DEPTH_STAMP.size + DEPTH_BYTES)
                fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
                self._depth = mmap.mmap(fd, 0, access=mmap.ACCESS_WRITE)
                self.process = subprocess.Popen(args + ["--depth-fd", str(fd)], pass_fds=(fd,),
                                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            except BaseException:
                if self._depth is not None:
                    self._depth.close()
                raise
            finally:
                os.close(fd)
        else:
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lock = threading.RLock()
        self.samples = OrderedDict()
        self.owner = None
        self.last_pose = 0
        self.last_source = None
        self.prefetch_plan = prefetch_plan
        self._prefetched = False
        self._pose_plan_sent = None
        self._current_snapshot = None
        self._pair_input = None
        self._pose_gate = threading.Lock()
        self._pair_pose = None

    def line(self, *fields):
        self.process.stdin.write((" ".join(map(str, fields)) + "\n").encode("ascii"))

    def close(self):
        with self.lock:
            try:
                self._discard_pose_plan()
            finally:
                try:
                    self._shutdown()
                finally:
                    if self._depth is not None:
                        self._depth.close()

    def _shutdown(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            status = self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise
        finally:
            self.process.stdout.close()
        if status:
            raise RuntimeError(
                "native NX metric shadow exited with code " + str(status)
            )

    @staticmethod
    def identity(meta):
        return (
            meta["run"],
            int(meta["session"]),
            meta["episode"],
            meta["ego"],
            meta["rgb_sensor"],
            meta["depth_sensor"],
            meta["clock"],
            meta["yaw"],
            meta["lever"],
        )

    def _discard_pose_plan(self):
        # A writer can overtake the pose reader while it drains receipts.
        # Consume the old line before even a MISS can acquire a reply.
        if self._pose_plan_sent is not None:
            self._pose_plan_sent = None
            self._read_plan()

    def push(self, meta, *, overlapping=False, request_plan=False):
        with self.lock:
            self._discard_pose_plan()
            # All scene changes (including MISS) call push under the same
            # lock. Even an overlapping input invalidates the previous view.
            self._current_snapshot = None
            self._prefetched = False
            owner = self.identity(meta)
            poses = meta["poses"]
            if self.owner is None:
                if not poses:
                    return False
                self.owner = owner
                self.last_source = poses[0][1]
                self.line(
                    "INIT",
                    owner[1],
                    meta["clock"],
                    poses[0][1],
                    1,
                    meta["callback"],
                    *owner[2:6],
                    meta["yaw"],
                    meta["lever"],
                )
            elif self.owner != owner:
                raise ValueError("metric owner changed")
            before = self.last_pose
            for number, stamp, imu, fix, speed in poses:
                if overlapping and number <= self.last_pose:
                    if number in self.samples and self.samples[number][0] != stamp:
                        raise ValueError("conflicting physical frame timestamp")
                    continue
                if self.last_pose and number != self.last_pose + 1:
                    if overlapping:  # a later reliable barrier may still fill this gap
                        break
                    raise ValueError("metric pose order")
                self.last_pose = number
                self.samples[number] = (stamp, imu)
                if len(self.samples) > 512:
                    self.samples.popitem(last=False)
                self.line(
                    "LOC",
                    owner[1],
                    meta["clock"],
                    number,
                    stamp,
                    int(imu is not None),
                    *(imu or (0, 0)),
                    int(fix is not None),
                    *(fix or (0, 0)),
                    1,
                    speed,
                )
            # Start the read-only lookup now. Keep the reader free to collect
            # the original receipts through the fixed slot before waiting.
            query = request_plan and overlapping and self.prefetch_plan and self.last_pose != before
            if query:
                self.line("PLAN", self.samples[self.last_pose][0])
            self.process.stdin.flush()
            if query:
                self._pose_plan_sent = time.monotonic_ns()
            return True

    def snapshot(self, *, reuse=False, trace=None, pose_query=None):
        if pose_query is not None and not reuse:
            # Serialize only the choice of who reads the pending LOC reply.
            # The writer keeps exclusive ownership of the pipe through PAIR.
            with self._pose_gate:
                paired = self._pair_pose
                if paired is not None:
                    self._pair_pose = None
                    pose, samples, owner, sent = paired
                    frame, source = pose["stamp"][2:]
                    pose_query.append((frame, source, sent, "loc_pair"))
                    return dict(pose=pose, scene=None), samples, owner
                return self._snapshot(reuse, trace, pose_query)
        return self._snapshot(reuse, trace, pose_query)

    def _snapshot(self, reuse, trace, pose_query):
        if trace:
            trace.mark("lock")
        with self.lock:
            if trace:
                trace.mark("locked")
            if self._pose_plan_sent is not None:
                sent, self._pose_plan_sent = self._pose_plan_sent, None
                self._current_snapshot = self._read_plan()
                if trace:
                    trace.mark("pose_read")
                if pose_query is not None:
                    pose_query.append((self.last_pose, self.samples[self.last_pose][0], sent, "loc_plan"))
                return self._current_snapshot
            # Every push (including MISS and overlap) clears this identity.
            # Reuse only the unprojected native result, never a wall deadline.
            if reuse and self._current_snapshot is not None:
                if trace and self._prefetched:
                    trace.mark("prefetched")
                return self._current_snapshot
            if not self.samples:
                return None
            now = self.samples[self.last_pose][0]
            self.line("PLAN", now)
            self.process.stdin.flush()
            if trace:
                trace.mark("plan_sent")
            self._current_snapshot = self._read_plan(trace)
            self._prefetched = False
            return self._current_snapshot

    def _read_plan(self, trace=None):
        reply = self.process.stdout.readline()
        if trace:
            trace.mark("plan_read")
        if not reply:
            raise RuntimeError("missing native NX PLAN")
        return json.loads(reply), dict(self.samples), self.owner

    def still_current(self, snapshot):
        # A writer may already be processing the next scene. Decline sharing
        # immediately so the Controller's independent pose need not wait for it.
        if not self.lock.acquire(blocking=False):
            return False
        try:
            return snapshot is not None and snapshot is self._current_snapshot
        finally:
            self.lock.release()

    def pair_input(self, frame, ack, slot):
        """Read a frozen PLAN while the only writer is evaluating a newer PAIR."""
        prior = self._pair_input
        if not prior or not ack or not ack[2] or ack[3] > slot:
            return None
        audit, samples, _ = prior
        pose, scene = audit["pose"], audit["scene"]
        if (pose and pose["status"] == 1 and pose["stamp"][2] == frame == next(reversed(samples))
                and scene and scene["stamp"][2:] == list(ack[:2]) and audit["capture_pose"]):
            return prior
        return None

    def ingest(self, meta, result, pixels, *, overlapping=False):
        with ExitStack() as gate:
            gate.enter_context(self._pose_gate)
            with self.lock:
                try:
                    return self._ingest(meta, result, pixels, overlapping, gate)
                finally:
                    self._pair_input = None
                    self._pair_pose = None

    def _ingest(self, meta, result, pixels, overlapping, gate):
        frame, source = result["frame"], result["source_ns"]
        if (meta["frame"], meta["source_ns"]) != (frame, source):
            raise ValueError("metric exposure identity")
        owner = self.identity(meta)
        epoch = owner[1]
        prior = self._current_snapshot
        sent = self._pose_plan_sent
        if sent is not None:
            self._pose_plan_sent = None
            prior = self._read_plan()
        if not self.push(meta, overlapping=overlapping):
            return {"accepted": False, "unavailable": "no localization samples"}
        wall, now, acquired = (
            meta["host_barrier"],
            meta["state_source"],
            meta["acquired"],
        )
        # Both source lifetime and Host physical age retain their original clocks.
        # The Host checks physical age again after receiving the native result.
        if now is not None:
            self.last_source = now
        prefetch = False
        if now is None or acquired is None or not 0 <= wall - acquired < 200_000_000:
            # With no trusted current source stamp do not advance a native clock.
            self.line("MISS", self.last_source, wall, wall)
        else:
            boxes = result["detections"]
            stamp = (epoch, meta["clock"], frame, source)
            # push validated the owner and all overlapping samples. Publish
            # only if it added no LOC and this is a strictly newer exposure.
            # A MISS, pose advance or withdrawal cannot use this shortcut.
            if overlapping and prior and prior[2] == owner and prior[0].get("scene"):
                previous = prior[0]["scene"]["stamp"]
                if (next(reversed(prior[1])) == self.last_pose and
                        previous[2] < frame and previous[3] < source):
                    pose = prior[0].get("pose")
                    if (pose and pose.get("status") == 1 and
                            pose.get("stamp") == [epoch, meta["clock"], self.last_pose,
                                                  prior[1][self.last_pose][0]]):
                        self._pair_input = prior
                    if sent is not None and self._pair_input is not None:
                        # This is the original LOC result, independent of the
                        # pending PAIR verdict. Never lend the scene to the
                        # pose reader or install this as the new snapshot.
                        self._pair_pose = pose, prior[1], owner, sent
                        gate.close()
            if self._depth is not None:
                # One writer owns this slot through the PAIR verdict. Publish
                # the identity last, before the child can read the command.
                if len(pixels) != DEPTH_BYTES:
                    raise ValueError("invalid shared depth size")
                self._depth[DEPTH_STAMP.size:] = pixels
                DEPTH_STAMP.pack_into(self._depth, 0, *stamp)
            self.line(
                "PAIR",
                now,
                wall,
                wall,
                *stamp[:2],
                1,
                frame,
                source,
                meta["callback"],
                2,
                *owner[2:6],
                *stamp,
                meta["callback"],
                2,
                *owner[2:6],
                result["model_sha256"],
                len(boxes),
                *(x for label, score, box in boxes for x in (label, score, *box)),
            )
            if self._depth is None:
                self.process.stdin.write(pixels)
                self.process.stdin.write(b"\n")
            # Issue the read-only query in the same flush. Hold the writer
            # lock through both replies so no LOC can change the PLAN epoch.
            prefetch = overlapping and self.prefetch_plan
            if prefetch:
                self.line("PLAN", self.samples[self.last_pose][0])
        self.process.stdin.flush()
        output = self.process.stdout.readline()
        if not output:
            raise RuntimeError("missing native NX metric verdict")
        verdict = json.loads(output)
        if prefetch:
            # Drain even on rejection to preserve the next command boundary.
            snapshot = self._read_plan()
            if verdict.get("accepted") is True:
                self._current_snapshot = snapshot
                self._prefetched = True
        return verdict
