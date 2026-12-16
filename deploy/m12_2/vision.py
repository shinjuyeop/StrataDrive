"""Run the sealed M960 pipeline on the target and round-trip native paired pixels."""
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
import hashlib
import json
import mmap

from m12_1b_transport import BYTES, Codec
from wire import Capture, ClockBounds, fixed_json, monotonic, parse_json


def hash_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def send_capture(channel, codec, stamp, rgb, depth):
    stamp.validate()
    if len(rgb) != BYTES or len(depth) != BYTES:
        raise ValueError("expected two 2560x1536 BGRA planes")
    start = monotonic()
    packed_rgb = codec.compress(2, rgb)
    rgb_end = monotonic()
    packed_depth = codec.compress(1, depth)
    ready = monotonic()
    fields = dict(capture=asdict(stamp), width=2560, height=1536, codec="c2+c1",
                  rgb_bytes=len(packed_rgb), depth_bytes=len(packed_depth),
                  rgb_sha256=hash_bytes(rgb), depth_sha256=hash_bytes(depth))
    channel.send("capture", fields, packed_rgb + packed_depth)
    header, payload = channel.receive({"detection"})
    end = monotonic()
    if any(header.get(name) != fields[name] for name in ("capture", "rgb_sha256", "depth_sha256")):
        channel.close()
        raise ValueError("detection response capture mismatch")
    boxes = parse_json(payload)
    if not isinstance(boxes, list) or len(boxes) > 300:
        channel.close()
        raise ValueError("invalid detection response")
    return dict(frame=stamp.frame, source_ns=stamp.source_ns, capture=asdict(stamp), detections=boxes,
                nx=header["target"], rgb_payload=len(packed_rgb), depth_payload=len(packed_depth),
                rgb_sha256=fields["rgb_sha256"], depth_sha256=fields["depth_sha256"],
                host_compress_ns=[rgb_end-start, ready-rgb_end],
                host_request_ack_ns=end-ready, host_total_ns=end-start)


@contextmanager
def depth_decoder(library, slot):
    """Only a serialized session may decode directly into the reader's plane."""
    mapped = slot.mapped if slot is not None else None
    plane = mmap.mmap(mapped[0].fileno(), BYTES, access=mmap.ACCESS_WRITE) if mapped else nullcontext()
    with plane as pixels, Codec(library, output=pixels) as codec:
        yield codec


def restore_depth(slot, stamp, codec, raw, digest):
    if slot is not None and slot.mapped is not None:
        slot.reserve(stamp)
    return codec.decompress(1, raw, len(raw), digest)


class VisionWorker:
    def __init__(self, model, manifest, resize, profile=None):
        from physical_ai.perception.async_native_2k_v1 import PinnedNativeBackend
        from physical_ai.perception.contract import sha256_file
        from physical_ai.perception.nx_dfine import ResizeFeed

        self.backend = PinnedNativeBackend(model, manifest, ort_version="1.32.0", profile_prefix=profile).detector
        self.profile = profile
        self.prepare = ResizeFeed("cuda", resize, sha256_file(resize))

    def warm(self, folder):
        from m12_1b_perception import infer
        from m12_image_probe import read_sample
        from physical_ai.perception.async_native_2k_v1 import BgraPacket
        from physical_ai.perception.contract import FrameIdentity
        from wire import DOMAIN

        rows = json.loads((folder / "samples.json").read_text())
        pixels = read_sample(folder, rows[0])
        for index in range(4):
            packet = BgraPacket(FrameIdentity(42, DOMAIN, index + 1, index + 1, 1, 1), pixels, monotonic())
            infer(self.prepare, self.backend, packet)

    def close(self):
        self.prepare.close()

    def serve(self, channel, library, evidence, count, slot=None, *, live_shadow=False, idle_timeout_s=None):
        from m12_1b_perception import infer_detections
        from physical_ai.perception.async_native_2k_v1 import BgraPacket
        from physical_ai.perception.contract import FrameIdentity

        previous = None
        mapped = slot.mapped if slot is not None else None
        with Codec(library) as rgb, depth_decoder(library, slot) as depth:
            for _ in range(count):
                begin = monotonic()
                header, raw = channel.receive({"capture", "camera-gap", "end"}, idle_timeout_s=idle_timeout_s)
                if header["kind"] == "end":
                    if slot is None and not live_shadow:
                        raise ValueError("early vision end")
                    return
                received = monotonic()
                stamp = Capture(**header["capture"])
                stamp.validate()
                if previous and (binding(stamp) != binding(previous) or stamp.frame <= previous.frame
                                 or stamp.source_ns <= previous.source_ns
                                 or min(stamp.rgb_host_ns, stamp.depth_host_ns)
                                 < min(previous.rgb_host_ns, previous.depth_host_ns)):
                    raise ValueError("capture replay, order or owner change")
                previous = stamp
                if header["kind"] == "camera-gap":
                    if slot is None and not live_shadow:
                        raise ValueError("camera gap outside a live simulation")
                    evidence.write(json.dumps(dict(capture=asdict(stamp), outcome="no-image")) + "\n")
                    evidence.flush()
                    channel.send("gap-ack", dict(frame=stamp.frame, source_ns=stamp.source_ns))
                    continue
                rgb_bytes, depth_bytes = header["rgb_bytes"], header["depth_bytes"]
                if ((header["width"], header["height"], header["codec"]) != (2560, 1536, "c2+c1")
                        or type(rgb_bytes) is not int or type(depth_bytes) is not int
                        or not 0 < rgb_bytes <= BYTES + 100_000 or not 0 < depth_bytes <= BYTES + 100_000
                        or rgb_bytes + depth_bytes != len(raw)):
                    raise ValueError("camera payload size or codec")
                restore = (
                    rgb.decompress(2, bytes(raw[:rgb_bytes]), rgb_bytes, bytes.fromhex(header["rgb_sha256"])),
                    restore_depth(slot, stamp, depth, bytes(raw[rgb_bytes:]), bytes.fromhex(header["depth_sha256"])),
                )
                verified = monotonic()
                identity = FrameIdentity(42, stamp.clock, stamp.frame, stamp.source_ns, 1, stamp.revision)
                packet = BgraPacket(identity, bytes(rgb.output), received)
                stages, detections = infer_detections(self.prepare, self.backend, packet)
                response = {name: header[name] for name in ("capture", "rgb_sha256", "depth_sha256")}
                response["target"] = dict(receive_wait_ns=received-begin, restore_ns=restore,
                                          infer_stages_ns=stages, receive_ns=received,
                                          result_ns=monotonic(), verified_ns=verified)
                if self.profile is not None:
                    from m12_image_probe import cuda_profile

                    response["target"]["first_frame_node_providers"] = cuda_profile(self.backend)
                    self.profile = None
                if slot is not None:
                    slot.publish(stamp, detections, response["rgb_sha256"],
                                 response["depth_sha256"], None if mapped else bytes(depth.output))
                channel.send("detection", response, fixed_json(detections))
                evidence.write(json.dumps(response, separators=(",", ":")) + "\n")
                evidence.flush()


def binding(stamp):
    return stamp.episode, stamp.actor, stamp.rgb_sensor, stamp.depth_sensor, stamp.revision, stamp.clock


def serve_clock(channel, limit):
    for _ in range(limit):
        header, _ = channel.receive({"ping"})
        b2 = monotonic()
        channel.send("pong", dict(a1=header["a1"], b2=b2, b3=monotonic()))


def sample_clock(channel, count):
    rows = []
    for _ in range(count):
        a1 = monotonic()
        channel.send("ping", dict(a1=a1))
        header, _ = channel.receive({"pong"})
        a4 = monotonic()
        if header["a1"] != a1:
            raise ValueError("clock exchange identity")
        bounds = ClockBounds.exchange(a1, header["b2"], header["b3"], a4)
        rows.append(dict(a1=a1, b2=header["b2"], b3=header["b3"], a4=a4, **asdict(bounds)))
    return rows
