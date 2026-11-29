"""Live comparison of the sampled three-actor visual state in the paired Host trial."""

from collections import Counter, defaultdict
import json
import socket
import struct

from m10_audit_wall_visual_samples import compare_actors

# One nonblocking datagram per scheduled sample. Both processes already retain
# their original inspections for the independent post-run audit.
MAX_BYTES = 256 * 1024
VISUAL_WIRE = struct.Struct("<4s16s4Q32s")
# Diagnostic comparison limits in UE centimetres, degrees and unitless scale.
TRANSFORM_LIMITS = (0.01, 0.01, 1e-5)


def channel():
    sockets = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    for sock in sockets:
        sock.setblocking(False)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, MAX_BYTES)
    return sockets


def send_inspection(sock, association, observed):
    data = json.dumps(dict(physical_frame=association.scene.frame, scene_sha256=association.scene_sha256,
                           renderer_frame=association.renderer_frame, renderer_source_ns=association.renderer_source_ns,
                           observed=observed), separators=(",", ":"), allow_nan=False).encode()
    if len(data) > MAX_BYTES:
        return "oversize"
    try:
        if sock.send(data) != len(data):
            raise ValueError("partial renderer visual observation")
    except BlockingIOError:
        return "backpressure"
    except (BrokenPipeError, ConnectionResetError):
        return "closed"
    return "sent"


def compare(source, observed, clones, kinds):
    counts, differences = Counter(), Counter()
    maxima = defaultdict(lambda: [0., 0., 0.])
    compare_actors(source["actors"], observed["actors"], clones, kinds, counts, maxima, differences)
    # Registered finite scene: Lincoln, Tesla and the pedestrian model.
    if (counts["vehicle_light_states"], counts["material_slots"], counts["bones"]) != (2, 59, 80):
        return "incomplete_inventory"
    if differences or counts["unsupported_material_parameters"]:
        return "visual_field_difference"
    if any(any(value > limit for value, limit in zip(errors, TRANSFORM_LIMITS, strict=True))
           for errors in maxima.values()):
        return "transform_difference"
    return "matched"
