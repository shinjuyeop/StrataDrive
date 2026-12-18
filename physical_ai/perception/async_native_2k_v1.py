"""Opt-in native2K perception owner; no control, simulator tick or GT authority.

The SDK offers an immutable BGRA packet. All image work runs on this owner,
outside the short mailbox lock. State/control owners only read a snapshot.
This version does not publish to the frozen YOLOX-S/C++640 result interface.
"""

from dataclasses import dataclass
import math
import time

from .camera_resolution_v1 import NativeDetector, NativeFrame, decode
from .contract import CLASSES, FrameIdentity, LIFETIME_NS, MAX_DETECTIONS, uint
from .native_mailbox import NativeMailbox
from .resolution_car_v1 import VECTOR

WIDTH, HEIGHT = 2560, 1536
MODEL_SHA256 = "b865ac0f2597afd6fcb9e887ed7738e98e7690ecb4d5cebf42724a3e6b384884"
CANDIDATE = "dfine-m-960-car-v1-camera2k-v1"
SCHEMA = "m10-async-native-2k-perception-v1"


@dataclass(frozen=True)
class BgraPacket:
    identity: FrameIdentity
    bgra: bytes
    received_wall_ns: int

    def validate(self):
        if type(self.identity) is not FrameIdentity:
            raise ValueError("native camera identity type")
        self.identity.validate()
        if (
            type(self.bgra) is not bytes
            or len(self.bgra) != WIDTH * HEIGHT * 4
            or not uint(self.received_wall_ns)
        ):
            raise ValueError("immutable native2K BGRA packet required")


@dataclass(frozen=True)
class NativeDetection:
    class_id: int
    score: float
    box: tuple[float, float, float, float]

    def validate(self):
        if (
            type(self.class_id) is not int
            or self.class_id not in CLASSES
            or type(self.score) not in (int, float)
            or not math.isfinite(self.score)
            or not dict(zip(CLASSES, VECTOR))[self.class_id] <= self.score <= 1
            or type(self.box) is not tuple
            or len(self.box) != 4
            or any(
                type(v) not in (int, float) or not math.isfinite(v) for v in self.box
            )
        ):
            raise ValueError("native detection contract")
        x1, y1, x2, y2 = self.box
        if not (0 <= x1 < x2 <= WIDTH and 0 <= y1 < y2 <= HEIGHT):
            raise ValueError("box outside native2K image")


@dataclass(frozen=True)
class NativeResult:
    identity: FrameIdentity
    detections: tuple[NativeDetection, ...] = ()
    convert_ns: int = 0
    preprocess_ns: int = 0
    inference_ns: int = 0
    postprocess_ns: int = 0
    width: int = WIDTH
    height: int = HEIGHT
    model_sha256: str = MODEL_SHA256
    candidate: str = CANDIDATE
    schema: str = SCHEMA

    @property
    def expires_ns(self):
        return self.identity.source_ns + LIFETIME_NS

    def validate(self):
        if type(self.identity) is not FrameIdentity:
            raise ValueError("native result identity type")
        self.identity.validate()
        if (
            type(self.width) is not int
            or type(self.height) is not int
            or (self.width, self.height) != (WIDTH, HEIGHT)
            or self.model_sha256 != MODEL_SHA256
            or self.candidate != CANDIDATE
            or self.schema != SCHEMA
            or type(self.detections) is not tuple
            or len(self.detections) > MAX_DETECTIONS
            or not all(
                uint(v)
                for v in (
                    self.convert_ns,
                    self.preprocess_ns,
                    self.inference_ns,
                    self.postprocess_ns,
                )
            )
        ):
            raise ValueError("native result provenance/layout")
        for detection in self.detections:
            if type(detection) is not NativeDetection:
                raise ValueError("native detection type")
            detection.validate()


class PinnedNativeBackend:
    """Initialize before enabling producers. No warmup or cold-call exclusion."""

    def __init__(self, model, manifest, execution="cuda", *, ort_version="1.23.2", profile_prefix=None):
        from .contract import sha256_file

        if sha256_file(model) != MODEL_SHA256:
            raise ValueError("fixed2K/960 model required")
        self.detector = NativeDetector(
            960, model, manifest, execution, ort_version=ort_version, profile_prefix=profile_prefix,
        )

    def infer(self, packet):
        import numpy as np

        packet.validate()
        before = time.monotonic_ns()
        rgb = np.frombuffer(packet.bgra, np.uint8).reshape(HEIGHT, WIDTH, 4)
        frame = NativeFrame(
            packet.identity, WIDTH, HEIGHT, rgb[:, :, 2::-1].copy().tobytes()
        )
        converted = time.monotonic_ns()
        feed = self.detector.prepare(frame)
        prepared = time.monotonic_ns()
        raw = self.detector.raw(feed)
        inferred = time.monotonic_ns()
        # The frozen decoder checks all300 queries and the complete0.35 list
        # before filtering. Convert its canonical boxes back to native pixels.
        detections = tuple(
            NativeDetection(d.class_id, d.score, tuple(v * 4 for v in d.box))
            for d in decode(raw, 4)
        )
        result = NativeResult(
            packet.identity,
            detections,
            converted - before,
            prepared - converted,
            inferred - prepared,
            time.monotonic_ns() - inferred,
        )
        result.validate()
        return result


class AsyncNativePerception(NativeMailbox):
    """Native 2K input and result contract with a single pending frame."""

    _dimensions = WIDTH, HEIGHT
    _packet_type = BgraPacket
    _result_type = NativeResult
    _thread_name = "m10-native2k-perception"
