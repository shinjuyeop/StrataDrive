"""Same-episode 2K RGB input for the bounded M10 functional stop."""
from collections import deque
from dataclasses import asdict
import gzip
import hashlib
import json
import math
import threading
import time

from physical_ai.perception.async_native_2k_v1 import BgraPacket, PinnedNativeBackend
from physical_ai.perception.contract import FrameIdentity, sha256_file
from m7_1p_bridge import DOMAIN


class SimulationCamera:
    def __init__(self, profile, model, manifest, output, binding_frame):
        self.profile = profile
        self.backend = PinnedNativeBackend(model, manifest)
        self.output = output
        self.pending = deque()
        self.snapshots = {}
        self.condition = threading.Condition()
        self.error = None
        self.last_frame = None
        self.first_frame = None
        self.sensor = self.walker = None
        self.wall_enable = time.monotonic_ns()
        self.binding_frame = binding_frame
        self.receipts = 0
        self.meta = dict(id=profile["id"], model_sha256=sha256_file(model),
                         model_manifest_sha256=sha256_file(manifest),
                         providers=self.backend.detector.session.get_providers(),
                         wall_enable_ns=self.wall_enable)
        (output / "rgb").mkdir()

    def attach(self, world, ego, spawn, carla):
        self.meta.update(world_id=world.id, ego_id=ego.id)
        library = world.get_blueprint_library()
        walker = library.find(self.profile["walker_blueprint"])
        if walker.has_attribute("is_invincible"):
            walker.set_attribute("is_invincible", "true")
        location = spawn.transform(carla.Location(x=self.profile["walker_ahead_m"], z=-.18))
        transform = carla.Transform(location, carla.Rotation(yaw=spawn.rotation.yaw + 180))
        self.walker = world.spawn_actor(walker, transform)
        self.walker.set_simulate_physics(False)
        self.meta.update(walker_id=self.walker.id, walker_blueprint=self.walker.type_id,
                         walker_position=[location.x, location.y, location.z])
        camera = library.find("sensor.camera.rgb")
        for key, value in {
            "image_size_x": self.profile["camera_width"],
            "image_size_y": self.profile["camera_height"],
            "fov": self.profile["camera_fov_deg"],
            # UE's interval scheduler uses a strict float comparison. The
            # authorized 10 ms ticks determine the observed exposure cadence.
            "sensor_tick": self.profile["sensor_tick_seconds"],
            "role_name": self.profile["id"],
        }.items():
            camera.set_attribute(key, str(value))
        self.sensor = world.spawn_actor(camera, carla.Transform(
            carla.Location(x=self.profile["camera_x_m"], z=self.profile["camera_z_m"]),
            carla.Rotation(pitch=self.profile["camera_pitch_deg"])), attach_to=ego)
        self.meta.update(sensor_id=self.sensor.id, sensor_attributes=self.sensor.attributes)
        self.sensor.listen(self._receive)

    def _receive(self, image):
        received = time.monotonic_ns()
        with self.condition:
            if len(self.pending) >= 2 or (image.width, image.height) != (
                self.profile["camera_width"], self.profile["camera_height"]
            ):
                self.error = "camera buffer or image layout"
            else:
                if self.first_frame is None and image.frame > self.binding_frame:
                    self.first_frame = image.frame
                if image.frame > self.binding_frame:
                    self.pending.append((image, received))
            self.condition.notify_all()

    def observe(self, snapshot, state_wall, actor):
        frame = snapshot.frame
        self.snapshots[frame] = (snapshot.timestamp.elapsed_seconds, actor.get_transform())
        self.snapshots.pop(frame - 20, None)
        exposure = frame - self.profile["delivery_lag_frames"]

        with self.condition:
            # At the first expected delivery, learn the sensor's actual phase.
            # Later outputs must follow its original 10-frame capture grid.
            if self.first_frame is None and frame <= self.binding_frame + 20:
                return None
            if self.first_frame is None:
                raise RuntimeError("no same-episode camera output")
            period_frames = 1000 // (self.profile["physics_ms"] * self.profile["camera_hz"])
            if exposure < self.first_frame or (exposure - self.first_frame) % period_frames:
                return None
            if not self.condition.wait_for(lambda: self.pending or self.error, timeout=10):
                raise RuntimeError("camera did not deliver the original frame")
            if self.error:
                raise RuntimeError(self.error)
            image, received = self.pending.popleft()
        source_snapshot = self.snapshots.get(image.frame)
        if image.frame != exposure or not source_snapshot or image.timestamp != source_snapshot[0]:
            raise RuntimeError(f"image and physics snapshot mismatch: image {image.frame}, expected {exposure}")
        if self.last_frame is not None and image.frame != self.last_frame + period_frames:
            raise RuntimeError("camera cadence discontinuity")
        self.last_frame = image.frame
        source_ns = math.floor(image.timestamp * 1e9 + .5)
        raw = bytes(image.raw_data)
        identity = FrameIdentity(42, DOMAIN, image.frame, source_ns, 1, 1)
        result = self.backend.infer(BgraPacket(identity, raw, received))
        completed = time.monotonic_ns()
        original = self.output / "rgb" / f"{image.frame}.bgra.gz"
        with gzip.open(original, "xb", compresslevel=1) as archive:
            archive.write(raw)
        row = {
            "frame": image.frame, "timestamp": image.timestamp, "source_ns": source_ns,
            "image_sha256": hashlib.sha256(raw).hexdigest(), "image": str(original.relative_to(self.output)),
            "callback_wall_ns": received, "inference_completed_wall_ns": completed,
            "state_received_wall_ns": state_wall, "barrier_frame": frame,
            "camera_pose": str(image.transform), "source_ego_pose": str(source_snapshot[1]),
            "detections": [asdict(d) for d in result.detections],
        }
        fields = [
            "CAMERA", frame, state_wall, identity.epoch, identity.clock_instance, 1,
            identity.frame, identity.source_ns, identity.source_ns + self.profile["scene_lifetime_ms"] * 1000000,
            received, received + 100000000, identity.camera_id, identity.calibration_revision,
            result.width, result.height, result.model_sha256, len(result.detections),
        ]
        for detection in result.detections:
            fields.extend((detection.class_id, detection.score, *detection.box))
        row["native_input"] = " ".join(map(str, fields))
        self.receipts += 1
        return row

    def close(self):
        if self.sensor is not None and self.sensor.is_alive:
            self.sensor.stop()
            self.sensor.destroy()
        if self.walker is not None and self.walker.is_alive:
            self.walker.destroy()
        (self.output / "camera.json").write_text(json.dumps({
            **self.meta, "inferred_frames": self.receipts, "error": self.error,
            "final_inflight_frames": [image.frame for image, _ in self.pending],
        }, indent=2) + "\n")
