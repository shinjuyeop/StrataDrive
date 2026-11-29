"""Private Host observation of final boxes in 640x384 detector coordinates."""

import hashlib
import json
import math
import struct

HEADER = struct.Struct("<4s16s16s32s32s32s13QH")
BOX = struct.Struct("<B5d")
MAX_BOXES = 100


def binding_digest(binding):
    return hashlib.sha256(
        json.dumps(
            binding, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).digest()


def session_bytes(binding, renderer, detector_digest):
    run = bytes.fromhex(binding["run"])
    instance = bytes.fromhex(renderer["instance"])
    calibration = bytes.fromhex(renderer["calibration_sha256"])
    if (len(run), len(instance), len(calibration), len(detector_digest)) != (16, 16, 32, 32):
        raise ValueError("render box session identity")
    return struct.pack("<4s16s16s32s32s5Q", b"RBX1", run, instance, calibration, detector_digest,
                       binding["epoch"], binding["world"], binding["generation"], renderer["world"], renderer["camera_id"])


def packet(binding, renderer, detector_digest, mapping, row):
    detections = row["detections"]
    if len(detections) > MAX_BOXES:
        raise ValueError("render box capacity")
    run = bytes.fromhex(binding["run"])
    instance = bytes.fromhex(renderer["instance"])
    calibration = bytes.fromhex(renderer["calibration_sha256"])
    scene = bytes.fromhex(row["scene_sha256"])
    if (
        len(run) != 16
        or len(instance) != 16
        or any(len(d) != 32 for d in (calibration, detector_digest, scene))
    ):
        raise ValueError("wrong render box identity length")
    if (
        not 0
        < row["original_acquisition_ns"]
        <= mapping["original_acquisition_end_ns"]
        <= row["callback_ns"]
        <= row["end_ns"]
    ):
        raise ValueError("invalid render box acquisition or completion times")
    data = bytearray(
        HEADER.pack(
            b"RBX1",
            run,
            instance,
            calibration,
            detector_digest,
            scene,
            binding["epoch"],
            binding["world"],
            binding["generation"],
            renderer["world"],
            renderer["camera_id"],
            row["physical_frame"],
            mapping["physical_source_ns"],
            row["renderer_frame"],
            mapping["renderer_source_ns"],
            row["original_acquisition_ns"],
            mapping["original_acquisition_end_ns"],
            row["callback_ns"],
            row["end_ns"],
            len(detections),
        )
    )
    for d in detections:
        label, score = d["class_id"], d["score"]
        x, y, right, bottom = d["box"]
        if (
            type(label) is not int
            or label not in (0, 1, 2, 3, 5, 7)
            or not 0 <= score <= 1
            or not all(map(math.isfinite, (x, y, right, bottom)))
            or not x < right
            or not y < bottom
        ):
            raise ValueError("invalid rendered detection")
        data.extend(BOX.pack(label, score, x, y, right, bottom))
    return data


def source_witness(scene, encoded):
    """Owner-only channel. The digest covers the exact encoded roots, wheels and binding."""
    return struct.pack("<4s16s4Q32s", b"PSW1", scene.binding.run, scene.frame,
                       scene.source_ns, scene.acquired_begin_ns, scene.acquired_end_ns,
                       hashlib.sha256(encoded).digest())
