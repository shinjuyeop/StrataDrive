"""Pair ownership between the NX vision and native vehicle endpoints."""
import threading


class VisionSlot:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = None

    def publish(self, stamp, detections, rgb_hash, depth_hash, depth):
        with self.lock:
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
            self.pending = None
            return record
