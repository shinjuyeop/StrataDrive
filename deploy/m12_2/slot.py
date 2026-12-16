"""Pair ownership between the NX vision and native vehicle endpoints."""
import threading


class VisionSlot:
    def __init__(self, mapped=None):
        self.lock = threading.Lock()
        self.pending = None
        self.mapped = mapped
        self.writing = self.reading = None

    def reserve(self, stamp):
        # The synchronous producer must reserve the plane BEFORE it decodes.
        # A lost reply leaves it unavailable until the session ends.
        with self.lock:
            if (self.mapped is None or stamp is None or self.writing is not None
                    or self.pending is not None or self.reading is not None):
                raise ValueError("depth plane unavailable")
            self.writing = stamp

    def consumed(self, stamp):
        with self.lock:
            if self.reading is None or self.reading is not stamp:
                raise ValueError("unexpected depth acknowledgement")
            self.reading = None

    def publish(self, stamp, detections, rgb_hash, depth_hash, depth):
        with self.lock:
            if self.mapped is not None:
                if self.writing is None or self.writing is not stamp or depth is not None:
                    raise ValueError("unreserved mapped exposure")
                self.writing = None
            # A deliberately dropped camera reference can be replaced only by
            # a newer authenticated capture. It can never be delivered twice.
            if self.pending is not None and stamp.frame <= self.pending[0].frame:
                raise ValueError("camera slot reversed")
            self.pending = (stamp, detections, rgb_hash, depth_hash, depth)

    def take(self, frame, rgb_hash, depth_hash, *, latest=False):
        with self.lock:
            record = self.pending
            if latest and (record is None or frame < record[0].frame):
                # A newer result can legitimately complete between Host
                # publication and this barrier. Preserve it for its own claim.
                return None
            if record is None or (record[0].frame, record[2], record[3]) != (frame, rgb_hash, depth_hash):
                raise ValueError("camera result reference mismatched or consumed")
            if self.mapped is not None:
                if latest:
                    raise ValueError("mapped exposure requires a synchronous barrier")
                self.reading = record[0]
            self.pending = None
            return record
