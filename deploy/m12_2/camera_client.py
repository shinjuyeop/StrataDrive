"""Host camera adapter which forwards pixels and never performs inference."""
from dataclasses import asdict
import json
import os
from pathlib import Path

from m12_1b_transport import Codec
from replay import connect
from vision import send_capture
from wire import Capture, PERCEPTION_AGE_NS, Session, monotonic


class RemoteCamera:
    def __init__(self, configuration):
        self.config = json.loads(Path(configuration).read_text())
        self.codec = Codec(Path(self.config["codec"]))
        self.socket = None
        self.session = None
        self.offered = 0
        self.drop_from = int(os.environ.get("STRATADRIVE_M12_DROP_CAMERA_FROM", "0"))
        if self.drop_from and self.drop_from < 15:
            raise ValueError("camera omission requires established driving")

    def infer(self, row, meta, rgb, depth):
        self.offered += 1
        if self.session is None:
            self.socket = connect(self.config["vision_port"])
            self.session = Session(self.socket, self.config["run"], "vision", timeout_s=5)
        stamp = Capture(meta["episode"], meta["ego"], row["rgb_sensor"], row["depth_sensor"],
                        row["frame"], row["source_ns"], row["barrier_frame"], row["barrier_source_ns"],
                        row["source_ns"] + PERCEPTION_AGE_NS, row["rgb_wall_ns"], row["depth_wall_ns"],
                        revision=row["revision"], clock=row["source_clock"])
        if self.drop_from and self.drop_from <= self.offered < self.drop_from + 6:
            stamp.validate()
            self.session.send("camera-gap", {"capture": asdict(stamp)})
            ack, _ = self.session.receive({"gap-ack"})
            if ack["frame"] != stamp.frame or ack["source_ns"] != stamp.source_ns:
                self.session.close()
                raise ValueError("camera loss acknowledgment identity")
            return [], {"omitted": "injected camera loss", "frame": row["frame"]}, None
        result = send_capture(self.session, self.codec, stamp, rgb, depth)
        boxes = result.pop("detections")
        reference = dict(frame=stamp.frame, rgb_sha256=result["rgb_sha256"], depth_sha256=result["depth_sha256"],
                         host_observed_ns=monotonic(), host_state_ns=row["state_wall_ns"])
        return [dict(class_id=cls, score=score, box=box) for cls, score, box in boxes], result, reference

    def close(self):
        try:
            if self.session is not None and not self.session.failed:
                self.session.send("end", {"authority": "none"})
        finally:
            if self.socket is not None:
                self.socket.close()
            self.codec.__exit__()
