#!/usr/bin/env python3
"""Replay w14lq telemetry at 1x with the last available camera sample clearly dated."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from encode_s01 import HEADER, timestamp

ROOT = Path(__file__).resolve().parents[2]
GRAPH = ROOT / "docs/media/carla/wall20-follow.svg"
RUN = json.loads((ROOT / "deploy/m14-1-wall-tracking.json").read_text())["trials"]["w14lq"]
FIRST = 3927


def samples(trial):
    frames = {}
    for row in map(json.loads, (trial / "shadow-pairs.jsonl").read_text().splitlines()):
        if row["run"] != RUN["session"]:
            raise ValueError("Expected the w14lq trial")
        for directory in ("loss-pairs", "detection-pairs"):
            path = trial / directory / f"{row['frame']}-rgb.bgra"
            if path.exists():
                data = path.read_bytes()
                if len(data) != 960 * 576 * 4 or hashlib.sha256(data).hexdigest() != row["rgb_sha256"]:
                    raise ValueError(f"Camera integrity error at {path}")
                frames[row["frame"]] = data
    if len(frames) != 29 or FIRST not in frames:
        raise ValueError("Incomplete snapshot archive")
    speeds = {}
    digest = hashlib.sha256()
    with (trial / "trace.jsonl").open("rb") as stream:
        for line in stream:
            digest.update(line)
            row = json.loads(line)
            speeds[row["frame"]] = abs(row["physics"]["body_forward_velocity_m_s"]) * 3.6
    if digest.hexdigest() != RUN["sha256"]["trial/trace.jsonl"]:
        raise ValueError("Physical trace hash mismatch")
    for frame in range(FIRST, max(speeds) + 1, 10):
        last = max(key for key in frames if key <= frame)
        yield frame, last, speeds[frame], frames[last]


def encode(trial, output):
    launch = RUN["audit"]["motion"]["launch"]
    with tempfile.TemporaryDirectory() as temp:
        images = []
        with (Path(temp) / "run.ass").open("w") as hud:
            hud.write(HEADER.replace("X: 1200", "X: 1520").replace("Y: 800", "Y: 600"))
            for i, (frame, photo, speed, image) in enumerate(samples(trial)):
                images.append(image)
                elapsed = (frame - launch) / 100
                # The chart maps 0..58 s to pixels 92..956.
                x = round(92 + elapsed * 864 / 58)
                prefix = f"Dialogue: 0,{timestamp(i)},{timestamp(i+1)},Base,,0,0,0,,"
                hud.write(prefix + rf"{{\pos({x},110)\p1}}m 0 0 l 2 0 2 404 0 404" + "\n")
                hud.write(prefix + r"{\pos(1020,28)\fs23\b1\1c&HCBED55&}LAST SAVED CAMERA FRAME" + "\n")
                hud.write(prefix + r"{\pos(1020,356)\fs23}" +
                          f"Frame {photo}    /    {(frame-photo)/100:.2f} s before cursor\n")
                hud.write(prefix + r"{\pos(1020,419)\fs32\b1}" +
                          f"{elapsed:.2f} s      {speed:.2f} km/h\n")
                hud.write(prefix + r"{\pos(1020,470)\fs22}10 ms physics   /   1x trace replay" + "\n")
                hud.write(prefix + r"{\pos(1020,525)\fs21\1c&H64CDFF&}Normal stop   /   Strict timing failed" + "\n")
        command = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "rawvideo", "-s", "960x576",
                   "-pix_fmt", "bgra", "-framerate", "10", "-i", "pipe:0", "-i", str(GRAPH),
                   "-filter_complex_threads", "1", "-filter_complex",
                   "[0]scale=480:288:flags=area,pad=1520:600:1020:56:0x102236[panel];"
                   "[panel][1]overlay=0:0,ass=run.ass,format=yuv420p", "-threads", "2",
                   "-c:v", "libx264", "-crf", "20", "-movflags", "+faststart", str(output.resolve())]
        with subprocess.Popen(command, cwd=temp, stdin=subprocess.PIPE) as process:
            for image in images:
                process.stdin.write(image)
            process.stdin.close()
            if process.wait():
                raise RuntimeError("Telemetry encoding failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    encode(args.trial, args.output)
