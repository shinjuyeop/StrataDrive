"""Serialized 2K depth transport for the CARLA functional fixture."""

from .async_native_2k_v1 import HEIGHT, WIDTH


def write_depth(stream, pixels):
    """Reuse the private handoff file only after the last native reply."""
    if len(pixels) != WIDTH*HEIGHT*4:
        raise ValueError("invalid depth length")
    stream.seek(0)
    if stream.write(pixels) != len(pixels):
        raise OSError("incomplete depth handoff")
