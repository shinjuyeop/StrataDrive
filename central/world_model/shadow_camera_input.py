"""Camera-local observations for a shadow consumer, in the aligned RGB/depth camera frame."""

import math
import time

import numpy as np


def surface_point(pixels, box, fov_deg):
    h, w = pixels.shape[:2]
    x1, y1, x2, y2 = box
    u, v = (x1 + x2) / 2, (y1 + y2) / 2
    # A small central patch keeps box-edge background out of the range estimate.
    patch = pixels[
        max(0, int(v) - 2) : int(v) + 3, max(0, int(u) - 2) : int(u) + 3
    ].astype(np.uint32)
    distances = (patch[:, :, 2] + 256 * patch[:, :, 1] + 65536 * patch[:, :, 0]) * (
        1000 / 16777215
    )
    axial = float(np.median(distances))
    focal = w / (2 * math.tan(math.radians(fov_deg) / 2))
    point = (
        [axial, (w / 2 - u) * axial / focal, (h / 2 - v) * axial / focal]
        if 0 < axial < 1000
        else None
    )
    return point


def observe(reply, depth, capture, max_age_ns, expected_model):
    frame, source = reply["frame"], reply["source_ns"]
    if (frame, source, reply.get("model_sha256")) != (
        capture["frame"],
        capture["source_ns"],
        expected_model,
    ):
        raise ValueError("shadow observation identity mismatch")
    w, h = capture["width"], capture["height"]
    pixels = np.frombuffer(depth, np.uint8).reshape(h, w, 4)
    objects = []
    for label, score, box in reply["detections"]:
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h and 0 <= score <= 1):
            raise ValueError("invalid detection geometry")
        point = surface_point(pixels, box, capture["fov_deg"])
        objects.append(
            dict(
                class_id=label,
                confidence=score,
                box_px=box,
                camera_forward_left_up_m=point,
            )
        )
    consumed = time.monotonic_ns()
    age = consumed - capture["first_callback_ns"]
    tick = capture["tick_observed_ns"]
    tick_age = consumed - tick if tick is not None else None
    acquired = capture["physics_acquired_end_ns"]
    source_age = consumed - acquired if acquired is not None else None
    fresh = (
        source_age is not None
        and 0 <= source_age <= max_age_ns
        and 0 <= age <= max_age_ns
    )
    return dict(
        **capture,
        model_sha256=expected_model,
        consumed_ns=consumed,
        callback_age_ns=age,
        tick_observed_age_ns=tick_age,
        physical_age_ns=source_age,
        fresh=fresh,
        objects=objects if fresh else [],
    )


def metric_scene_available(observation, scene):
    """Acknowledge the original Metric scene independently of the Shadow timing target."""
    if (scene.get("accepted") is not True or scene["frame"] != observation["frame"] or
            scene["source_ns"] != observation["source_ns"]):
        return False
    source = scene["source_ns"]
    expiry = scene["expires_ns"]
    age = observation["physical_age_ns"]
    return (age is not None and observation["callback_age_ns"] >= 0 and
            source <= scene["admitted_ns"] < expiry and
            0 <= age < expiry - source <= 200_000_000)
