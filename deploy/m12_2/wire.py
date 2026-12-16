"""Bounded M12-2 records for authenticated point-to-point test channels."""
import hashlib
import hmac
import json
import re
import select
import socket
import struct
import time
from dataclasses import dataclass

PREFIX = struct.Struct("!4sII")
MAGIC = b"SD12"
MAX_HEADER = 4096
MAX_IMAGE_PAIR = 2 * (2560 * 1536 * 4 + 100_000)
DOMAIN = 0x4D3746554E435449
PERCEPTION_AGE_NS = 100_000_000
ENDURANCE_TICKS = {f"endurance-{minutes}": minutes * 6000 for minutes in (1, 5, 15, 30)}


@dataclass(frozen=True)
class StraightMission:
    ticks: int
    speed_kmh: int
    header: str
    digest: str
    initial_yaw: str = "-0.00034114037011968905"


S01 = {
    "flat-60": StraightMission(8000, 60, "PROFILE M14-3-FLAT",
                               "7be0c02f83c62df049086b6cf9cb9ca0c87999878344d86eeb4fb2c5af6aa327", "-0"),
    "s01-20": StraightMission(4500, 20, "PROFILE M14-1-S01",
                              "3b24a33e212fc35ef3800edfeaf1fa110a389aba5c51ed6e78e6f67931f46dd4"),
    "s01-40": StraightMission(8000, 40, "PROFILE M14-2-S01",
                              "4be28a37c17a6c8773e209ea3b5d90ebf2981c539ddde7ede6d43247c5fa7b9e"),
}


def straight_scope(value):
    if value in (None, "0"):
        return None
    if value == "1":
        return "s01-20"  # Initial distributed 20 km/h launcher.
    if value not in S01:
        raise ValueError("unregistered S01 session")
    return value


def check_s01(config):
    """Both ends check the full transmitted route, before starting the native process."""
    mission = S01.get(config.get("case"))
    if (not mission or config.get("planner") != "classical" or
            config.get("fault") != "none" or config.get("ticks") != mission.ticks or
            config.get("gnss_hz") != 20 or config.get("wider") is not True or
            config.get("cruise_reference") is not False or config.get("speed_cap_mps") != mission.speed_kmh / 3.6 or
            config.get("loc_profile") != f"m11:control 0 {mission.initial_yaw} 0.40000000000000002" or
            not isinstance(config.get("route"), str) or hashlib.sha256(config["route"].encode()).hexdigest() != mission.digest):
        raise ValueError("expected the frozen Classical S01 functional mission")


RUN_ID = re.compile(r"[0-9a-f]{32}\Z")
KINDS = {
    "clock": {"ping": 0, "pong": 0},
    "vision": {"capture": MAX_IMAGE_PAIR, "detection": 32768, "camera-gap": 0, "gap-ack": 0, "end": 0},
    "control": {"init": 65536, "input": 65536, "actual": 262144, "end": 0},
    "telemetry": {"observation": 262144},
}


def monotonic():
    return time.monotonic_ns()


def read_exact(sock, count, deadline):
    data = bytearray(count)
    view = memoryview(data)
    used = 0
    while used < count:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("record receive deadline")
        sock.settimeout(remaining / 1e9)
        step = sock.recv_into(view[used:])
        if not step:
            raise EOFError("truncated or closed record")
        used += step
    return data


def fixed_json(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False, sort_keys=True).encode()


def parse_json(value):
    def fields(pairs):
        out = {}
        for name, field in pairs:
            if name in out:
                raise ValueError("duplicate JSON field")
            out[name] = field
        return out

    def reject(number):
        raise ValueError(f"nonfinite JSON value {number}")

    return json.loads(value, object_pairs_hook=fields, parse_constant=reject)


@dataclass(frozen=True)
class ClockBounds:
    lower_ns: int
    upper_ns: int

    @classmethod
    def exchange(cls, a1, b2, b3, a4):
        if not (0 < a1 <= a4 and 0 < b2 <= b3):
            raise ValueError("clock exchange sequence")
        lower, upper = b3 - a4, b2 - a1
        if lower > upper:
            raise ValueError("clock exchange causality")
        return cls(lower, upper)

    @property
    def width_ns(self):
        return self.upper_ns - self.lower_ns

    def target_age_interval(self, source_host_ns, target_now_ns):
        return (target_now_ns - source_host_ns - self.upper_ns,
                target_now_ns - source_host_ns - self.lower_ns)


class Session:
    """One connection per lane, strict sequence, one-use session identity.

    These records run inside authenticated SSH forwarding bound to loopback.
    Independent SSH processes preserve the distinct TCP congestion domains.
    """
    def __init__(self, sock, run, lane, timeout_s=3):
        if not RUN_ID.fullmatch(run) or lane not in KINDS or not .1 <= timeout_s <= 10:
            raise ValueError("invalid session configuration")
        self.sock = sock
        self.run = run
        self.lane = lane
        self.timeout = timeout_s
        self.sent = self.received = 0
        self.failed = False

    def close(self):
        self.failed = True
        self.sock.close()

    def send(self, kind, fields, payload=b""):
        if self.failed:
            raise RuntimeError("closed session")
        try:
            cap = KINDS[self.lane][kind]
            if len(payload) > cap or any(key in fields for key in ("lane", "run", "seq", "kind", "sha256")):
                raise ValueError("record type, payload or reserved fields")
            header = fixed_json(dict(fields, lane=self.lane, run=self.run, seq=self.sent + 1,
                                     kind=kind, sha256=hashlib.sha256(payload).hexdigest()))
            if len(header) > MAX_HEADER:
                raise ValueError("record header bound")
            deadline = monotonic() + int(self.timeout * 1e9)
            prefix = PREFIX.pack(MAGIC, len(header), len(payload)) + header
            parts = (prefix + payload,) if len(payload) <= 65536 else (prefix, payload)
            for part in parts:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError("record send deadline")
                self.sock.settimeout(remaining / 1e9)
                self.sock.sendall(part)
            self.sent += 1
        except Exception:
            self.close()
            raise

    def receive(self, kinds, *, idle_timeout_s=None):
        if self.failed:
            raise RuntimeError("closed session")
        try:
            # The scheduled sample may be idle between logical exposures. Once
            # any bytes arrive, the complete record still has its usual deadline.
            if idle_timeout_s is not None and not select.select([self.sock], [], [], idle_timeout_s)[0]:
                raise TimeoutError("record idle deadline")
            deadline = monotonic() + int(self.timeout * 1e9)
            magic, size, length = PREFIX.unpack(read_exact(self.sock, PREFIX.size, deadline))
            if magic != MAGIC or not 0 < size <= MAX_HEADER or length > max(KINDS[self.lane].values()):
                raise ValueError("record header or length")
            header = parse_json(read_exact(self.sock, size, deadline))
            if not isinstance(header, dict):
                raise ValueError("record metadata required")
            kind = header.get("kind")
            if (kind not in kinds or kind not in KINDS[self.lane] or length > KINDS[self.lane][kind]
                    or header.get("run") != self.run or header.get("lane") != self.lane
                    or type(header.get("seq")) is not int or header["seq"] != self.received + 1
                    or not isinstance(header.get("sha256"), str)):
                raise ValueError("record type, epoch, sequence or lane")
            body = read_exact(self.sock, length, deadline)
            if not hmac.compare_digest(header["sha256"], hashlib.sha256(body).hexdigest()):
                raise ValueError("record payload integrity")
            self.received += 1
            return header, body
        except Exception:
            self.close()
            raise


@dataclass(frozen=True)
class Capture:
    episode: int
    actor: int
    rgb_sensor: int
    depth_sensor: int
    frame: int
    source_ns: int
    barrier_frame: int
    barrier_ns: int
    expires_ns: int
    rgb_host_ns: int
    depth_host_ns: int
    revision: int = 1
    clock: int = DOMAIN
    authority: str = "sensor-only"

    def validate(self):
        for name in ("episode", "actor", "rgb_sensor", "depth_sensor", "frame", "source_ns",
                     "barrier_frame", "barrier_ns", "expires_ns", "rgb_host_ns", "depth_host_ns"):
            field = getattr(self, name)
            if type(field) is not int or not 0 < field < 1 << 64:
                raise ValueError(f"invalid capture {name}")
        if (self.rgb_sensor == self.depth_sensor or self.clock != DOMAIN or self.revision != 1
                or self.authority != "sensor-only" or self.barrier_frame != self.frame + 4
                or not 39_999_000 <= self.barrier_ns - self.source_ns <= 40_001_000
                or self.expires_ns != self.source_ns + PERCEPTION_AGE_NS):
            raise ValueError("capture geometry, phase, time or authority")
        if self.barrier_ns >= self.expires_ns:
            raise ValueError("stale capture")
