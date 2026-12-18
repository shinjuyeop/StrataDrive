"""Shared single-slot worker for native cameras. Each profile owns its wire types."""

from copy import deepcopy
from dataclasses import asdict, dataclass
import math
import threading
import time

from .contract import FrameIdentity, LIFETIME_NS, uint


@dataclass
class Counters:
    offered: int = 0
    accepted: int = 0
    rejected: int = 0
    overwritten: int = 0
    cancelled: int = 0
    expired_pending: int = 0
    started: int = 0
    completed: int = 0
    published: int = 0
    late: int = 0
    errors: int = 0
    obsolete: int = 0
    invalidated: int = 0


class NativeMailbox:
    """One active call, one pending packet, one immutable result.

    ``clock`` is an observed CameraClock. Its sole tick owner calls
    observe_tick(); the perception thread never advances simulation time.
    Acquisition+100ms AND receipt+100ms are exclusive deadlines. Completion
    never renews either one. A backend hang cannot be forcibly cancelled.
    """

    _trace_capacity = 0

    def __init__(self, backend, clock, wall_now=time.monotonic_ns):
        self._backend, self._clock, self._wall_now = backend, clock, wall_now
        self._condition = threading.Condition()
        self._counts = Counters()
        self._epoch = self._generation = self._enable = 0
        self._last_frame = self._last_acquisition = 0
        self._last_source = self._last_wall = 0
        self._pending = self._current = None
        self._current_wall_expiry = 0
        self._busy = self._stopped = self._clock_fault = False
        self._last_error = None
        self._thread = threading.Thread(
            target=self._run, name=self._thread_name, daemon=True
        )
        self._thread.start()

    def _invalidate(self, reason):
        self._generation += 1
        self._counts.invalidated += 1
        self._current = None
        self._last_error = str(reason)
        if self._pending is not None:
            self._counts.cancelled += 1
            self._pending = None
        self._condition.notify_all()

    def invalidate(self, reason):
        with self._condition:
            self._invalidate(reason)

    def _now(self):
        try:
            source, wall = self._clock.now(), self._wall_now()
            if (
                self._clock_fault
                or not uint(source)
                or not uint(wall)
                or source < self._last_source
                or wall < self._last_wall
            ):
                raise ValueError("clock regression/type or latched fault")
        except Exception as error:
            if not self._clock_fault:
                self._clock_fault = True
                self._invalidate("clock unavailable/regression")
            raise ValueError("clock unavailable/regression") from error
        self._last_source, self._last_wall = source, wall
        return source, wall

    def observe_tick(self, frame, source_ns):
        """Only the world/state owner calls this; never waits for inference."""
        with self._condition:
            if self._stopped:
                return False
            try:
                self._clock.update(frame, source_ns)
                self._now()
            except Exception:
                if not self._clock_fault:
                    self._clock_fault = True
                    self._invalidate("invalid observed world tick")
                return False
            self._condition.notify_all()
            return True

    def start_session(self, epoch, enable_ns):
        with self._condition:
            try:
                source, _ = self._now()
                if (
                    self._stopped
                    or not uint(epoch, 2**32 - 1, True)
                    or epoch <= self._epoch
                    or not uint(enable_ns)
                    or enable_ns != source
                ):
                    return False
            except ValueError:
                return False
            self._invalidate("new native perception session")
            self._epoch, self._enable = epoch, enable_ns
            self._last_frame = self._last_acquisition = 0
            self._last_error = None
            return True

    def offer(self, frame, timestamp_seconds, width, height, raw_bgra):
        """SDK callback. Copy mutable storage outside the mailbox lock.

        No color conversion, image health scan, model, disk IO or inference wait.
        Passing existing immutable bytes may avoid a copy; receipt still starts
        here, before validation/copy. SDK transport before this entry is separate.
        """
        try:
            received = self._wall_now()
            with self._condition:
                epoch, generation = self._epoch, self._generation
            if (
                not uint(received)
                or type(timestamp_seconds) not in (float, int)
                or not math.isfinite(timestamp_seconds)
                or timestamp_seconds < 0
                or type(width) is not int
                or type(height) is not int
                or (width, height) != self._dimensions
                or type(raw_bgra) not in (bytes, bytearray)
                or len(raw_bgra) != self._dimensions[0] * self._dimensions[1] * 4
            ):
                raise ValueError("native camera callback layout/timestamp")
            identity = FrameIdentity(
                epoch, self._clock.instance, frame, round(timestamp_seconds * 1e9)
            )
            packet = self._packet_type(identity, bytes(raw_bgra), received)
            packet.validate()
            error = None
        except Exception as caught:
            error = str(caught)
        with self._condition:
            self._counts.offered += 1
            try:
                if error is not None:
                    raise ValueError(error)
                source, wall = self._now()
                match = self._clock.matches(identity)
                if (
                    self._stopped
                    or epoch != self._epoch
                    or generation != self._generation
                    or not received <= wall < received + LIFETIME_NS
                    or identity.source_ns < self._enable
                    or identity.frame <= self._last_frame
                    or (
                        self._last_frame
                        and identity.source_ns <= self._last_acquisition
                    )
                    or match is False
                    or (
                        match is True
                        and not identity.source_ns
                        <= source
                        < identity.source_ns + LIFETIME_NS
                    )
                ):
                    raise ValueError("native packet admission/session/source")
            except Exception as caught:
                self._counts.rejected += 1
                self._invalidate(str(caught))
                return False
            self._last_frame, self._last_acquisition = (
                identity.frame,
                identity.source_ns,
            )
            if self._pending is not None:
                self._counts.overwritten += 1
            self._pending = (self._generation, packet)
            self._counts.accepted += 1
            self._condition.notify_all()
            return True

    def snapshot(self):
        """Constant-size immutable read; never joins or invokes the backend."""
        with self._condition:
            try:
                source, wall = self._now()
            except ValueError:
                return None
            if (
                self._stopped
                or self._current is None
                or source >= self._current.expires_ns
                or wall >= self._current_wall_expiry
            ):
                return None
            return self._current

    def status(self):
        with self._condition:
            return dict(
                counters=asdict(self._counts),
                busy=self._busy,
                pending=self._pending is not None,
                stop_requested=self._stopped,
                stopped=not self._thread.is_alive(),
                clock_fault=self._clock_fault,
                last_error=self._last_error,
            )

    def drain(self, timeout=5):
        """Lifecycle/test helper only. State and control owners never call it."""
        with self._condition:
            return self._condition.wait_for(
                lambda: not self._busy and self._pending is None, timeout
            )

    def close(self, timeout=5):
        with self._condition:
            self._stopped = True
            self._invalidate("native perception closed")
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self):
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: self._pending is not None or self._stopped
                )
                if self._stopped:
                    return
                generation, packet = self._pending
                try:
                    source, wall = self._now()
                    if (
                        not packet.received_wall_ns
                        <= wall
                        < packet.received_wall_ns + LIFETIME_NS
                    ):
                        self._pending = None
                        self._counts.expired_pending += 1
                        self._current = None
                        self._last_error = "pending receipt deadline"
                        self._condition.notify_all()
                        continue
                    match = self._clock.matches(packet.identity)
                    if match is None:
                        self._condition.wait(0.01)
                        continue
                    if not match:
                        raise ValueError(
                            "camera timestamp not observed in world snapshot"
                        )
                    if (
                        not packet.identity.source_ns
                        <= source
                        < packet.identity.source_ns + LIFETIME_NS
                    ):
                        self._pending = None
                        self._counts.expired_pending += 1
                        self._current = None
                        self._last_error = "pending source deadline"
                        self._condition.notify_all()
                        continue
                except Exception as error:
                    # _now() may already have invalidated/cancelled this packet.
                    if self._pending is not None:
                        self._invalidate(error)
                    continue
                started_source, started_wall = source, wall
                self._pending = None
                self._busy = True
                self._counts.started += 1
            result, error = None, None
            try:
                result = self._backend.infer(packet)
                if type(result) is not self._result_type:
                    raise ValueError("native backend result type")
                result.validate()
                if result.identity != packet.identity:
                    raise ValueError("backend changed original camera identity")
            except Exception as caught:
                error = f"{type(caught).__name__}: {caught}"
            returned_wall = time.monotonic_ns() if self._trace_capacity else None
            with self._condition:
                if self._trace_capacity:
                    decision = dict(
                        identity=asdict(packet.identity),
                        received_wall_ns=packet.received_wall_ns,
                        started_source_ns=started_source,
                        started_wall_ns=started_wall,
                        backend_return_monotonic_ns=returned_wall,
                        decision_source_ns=None,
                        decision_wall_ns=None,
                        source_expired=None,
                        receipt_expired=None,
                        outcome=None,
                    )
                self._busy = False
                self._counts.completed += 1
                if generation != self._generation or self._stopped:
                    self._counts.obsolete += 1
                    outcome = "obsolete"
                else:
                    try:
                        source, wall = self._now()
                        if self._trace_capacity:
                            decision.update(
                                decision_source_ns=source,
                                decision_wall_ns=wall,
                                source_expired=source
                                >= packet.identity.source_ns + LIFETIME_NS,
                                receipt_expired=wall
                                >= packet.received_wall_ns + LIFETIME_NS,
                            )
                        if error is not None:
                            raise ValueError(error)
                        if (
                            source >= result.expires_ns
                            or wall >= packet.received_wall_ns + LIFETIME_NS
                        ):
                            self._counts.late += 1
                            outcome = "late"
                            self._current = None
                            self._last_error = "completion deadline"
                        else:
                            self._current = result
                            self._current_wall_expiry = (
                                packet.received_wall_ns + LIFETIME_NS
                            )
                            self._counts.published += 1
                            outcome = "published"
                            self._last_error = None
                    except Exception as caught:
                        self._counts.errors += 1
                        outcome = "errors"
                        self._current = None
                        self._last_error = str(caught)
                if self._trace_capacity:
                    if len(self._decisions) < self._trace_capacity:
                        decision["outcome"] = outcome
                        self._decisions.append(decision)
                    else:
                        self._trace_overflow += 1
                self._condition.notify_all()


class CompletionTrace:
    """Optional bounded decision history for a NativeMailbox worker."""

    def __init__(self, backend, clock, wall_now=None, trace_capacity=512):
        if type(trace_capacity) is not int or not 1 <= trace_capacity <= 4096:
            raise ValueError("bounded decision trace capacity")
        self._decisions, self._trace_overflow, self._trace_capacity = (
            [],
            0,
            trace_capacity,
        )
        if wall_now is None:
            super().__init__(backend, clock)
        else:
            super().__init__(backend, clock, wall_now)

    def decision_trace(self):
        # Diagnostic/lifecycle only, never called from callback or consumer jobs.
        with self._condition:
            return dict(
                rows=deepcopy(self._decisions),
                overflow=self._trace_overflow,
                capacity=self._trace_capacity,
            )
