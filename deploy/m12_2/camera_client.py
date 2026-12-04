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


class AsyncCamera:
    """Bounded capture and result slots. Only the consumer admits a fresh result."""

    def __init__(self, configuration, output, *, replayed=False, use_results=False):
        from threading import Condition, Thread

        self.configuration = configuration
        self.replayed = replayed
        self.use_results = use_results
        self.ready = None
        self.expired = 0
        self.claimed = 0
        self.condition = Condition()
        self.pending = None
        self.closed = False
        self.error = None
        self.offered = 0
        self.replaced = 0
        self.completed = 0
        self.log = output / ("vision-active.jsonl" if use_results else "vision-shadow.jsonl")
        self.thread = Thread(target=self._run, name="m12-camera-latest")
        self.thread.start()

    def infer(self, row, meta, rgb, depth):
        with self.condition:
            self.offered += 1
            if self.closed or self.error:
                return [], {"async_capture": "unavailable"}, None
            if self.pending is not None:
                self.replaced += 1
            self.pending = monotonic(), (dict(row), meta, rgb, depth)
            self.condition.notify()
        return [], {"async_capture": "offered", "authority": "sensor-only" if self.use_results else "none"}, None

    def take(self, frame, source):
        with self.condition:
            if self.ready is None:
                return None
            capture, reference = self.ready
            if frame < capture["barrier_frame"] or source < capture["barrier_ns"]:
                return None
            self.ready = None
            if source >= capture["expires_ns"]:
                self.expired += 1
                return None
            self.claimed += 1
            return reference

    def _run(self):
        started = None
        with self.log.open("x") as log:
            try:
                started = RemoteCamera(self.configuration)
                while True:
                    with self.condition:
                        self.condition.wait_for(lambda: self.pending is not None or self.closed)
                        if self.pending is None:
                            return
                        (offered_ns, item), self.pending = self.pending, None
                    detections, row, reference = started.infer(*item)
                    row["detections"] = detections
                    row["authority"] = "sensor-only" if self.use_results else "none"
                    finished = monotonic()
                    row["host_offer_to_result_ns"] = finished - offered_ns
                    if not self.replayed:
                        row["host_age_ns"] = finished - min(item[0]["rgb_wall_ns"], item[0]["depth_wall_ns"])
                    log.write(json.dumps(row, separators=(",", ":")) + "\n")
                    log.flush()
                    with self.condition:
                        if self.use_results and reference:
                            self.ready = row["capture"], reference
                        self.completed += 1
            except (EOFError, OSError, ValueError, RuntimeError) as exc:
                with self.condition:
                    self.error = str(exc)
            finally:
                if started is not None:
                    try:
                        started.close()
                    except (EOFError, OSError, ValueError, RuntimeError) as exc:
                        with self.condition:
                            self.error = self.error or str(exc)
                log.write(json.dumps(dict(offered=self.offered, replaced=self.replaced, completed=self.completed,
                                          error=self.error, claimed=self.claimed, expired=self.expired,
                                          authority="sensor-only" if self.use_results else "none")) + "\n")

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify()
        self.thread.join()
