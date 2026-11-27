"""Authenticated completed-frame wheel animation for the declared Lincoln fixture."""
from dataclasses import dataclass
import math
import struct

from .contract import uint

BONES = ("Wheel_Front_Left", "Wheel_Front_Right", "Wheel_Rear_Left", "Wheel_Rear_Right")
WIRE = struct.Struct("<4Q12d")


@dataclass(frozen=True)
class WheelObservation:
    actor: int
    ticket: int
    begin_ns: int
    end_ns: int
    offsets: tuple

    def __post_init__(self):
        if (
            not all(uint(v, positive=True) for v in (self.actor, self.ticket, self.begin_ns, self.end_ns))
            or self.end_ns < self.begin_ns
            or type(self.offsets) is not tuple
            or len(self.offsets) != 12
            or not all(
                type(v) in (float, int) and math.isfinite(v) and abs(v) <= 3.4028234663852886e38
                for v in self.offsets
            )
        ):
            raise ValueError("invalid completed wheel observation")

    @classmethod
    def from_receipt_query(cls, receipt, reading, delivered_ns):
        for key in (
            "session",
            "run",
            "actor",
            "physics_generation",
            "frame",
            "ticket",
            "simulation_end_seconds",
        ):
            if receipt[key] != reading[key]:
                raise ValueError("wheel observation differs from original receipt: " + key)
        rows = reading["wheel_animation"]
        if tuple(row["bone"] for row in rows) != BONES:
            raise ValueError("wheel inventory or order")
        observation = cls(
            int(reading["actor"]),
            int(reading["ticket"]),
            int(reading["begin_ns"]),
            int(reading["end_ns"]),
            tuple(row[k] for row in rows for k in ("pitch", "yaw", "z_cm")),
        )
        if (
            not int(receipt["physics_acquisition_end_ns"])
            <= observation.begin_ns
            <= observation.end_ns
            <= delivered_ns
        ):
            raise ValueError("wheel observation outside original query order")
        return observation

    def packet(self):
        return WIRE.pack(self.actor, self.ticket, self.begin_ns, self.end_ns, *self.offsets)

    @classmethod
    def unpack(cls, data):
        actor, ticket, begin, end, *offsets = WIRE.unpack(data)
        return cls(actor, ticket, begin, end, tuple(offsets))

    def renderer_rows(self):
        return [
            dict(
                bone=bone,
                pitch=self.offsets[3 * i],
                yaw=self.offsets[3 * i + 1],
                z_cm=self.offsets[3 * i + 2],
            )
            for i, bone in enumerate(BONES)
        ]
