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

    def take(self, frame, rgb_hash, depth_hash):
        with self.lock:
            record, self.pending = self.pending, None
        if record is None or (record[0].frame, record[2], record[3]) != (frame, rgb_hash, depth_hash):
            raise ValueError("camera result reference mismatched or consumed")
        return record
