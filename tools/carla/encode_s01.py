#!/usr/bin/env python3
"""Make the S01 functional SIL reel from four archived trial directories."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

# First exposure (zero-based), count. Each clip runs at the original 10 Hz.
CLIPS = (
    ("Pedestrian crossing", 290, 100,
     "4841b3f22c885c34a4e1cb989e752be7a5ebb886e6ac6bedec22b924f9258919"),
    ("Stationary vehicle", 294, 100,
     "9e3892ee61ab3196aaf1d2ac433996ed01d5766ff2db81a884fc50bcb407a739"),
    ("Lead vehicle braking", 490, 100,
     "8c8a6a71d29bb95b7b8d3e7a184711a708b380c6d560f67186c232f27c547dda"),
    ("Camera delivery loss", 225, 65,
     "a9fba539bd5ed10f69712f2f44183b35411ab318e300ea5f4a9b2a269db77a61"),
)
HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1200
PlayResY: 800
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Base,DejaVu Sans,28,&H00FFFFFF,&H00000000,&H00172839,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def timestamp(frame):
    return f"0:00:{frame//10:02d}.{frame%10}0"


def frames(trial, start, count, first_hash):
    pairs = [json.loads(line) for line in (trial / "metric-pairs.jsonl").read_text().splitlines()]
    if not pairs or pairs[0]["rgb"]["sha256"] != first_hash:
        raise ValueError(f"Expected archived S01 run at {trial}")
    selected = pairs[start:start+count]
    if len(selected) != count:
        raise ValueError(f"Short camera stream in {trial}")
    by_id = {row["frame"]: row for row in selected}
    with gzip.open(trial / "trace.jsonl.gz") as stream:
        for line in stream:
            state = json.loads(line)
            pair = by_id.pop(state["frame"], None)
            if pair is None:
                continue
            index = count - len(by_id) - 1
            rgb = pair["rgb"]
            if (pair["frame"] != rgb["frame"] or pair["source_ns"] != rgb["source_ns"]
                    or pair["frame"] != selected[0]["frame"] + 10 * index
                    or abs(pair["timestamp"] - selected[0]["timestamp"] - index / 10) > 1e-5
                    or abs(state["simulation_seconds"] - pair["timestamp"]) > 1e-6):
                raise ValueError(f"Camera/physics mismatch in {trial}")
            yield trial, pair, state["physics"]["body_forward_velocity_m_s"] * 3.6
            if not by_id:
                return
    raise ValueError(f"Missing physical samples in {trial}")


def overlay(i, scene, title, step, count, pair, speed):
    prefix = f"Dialogue: 0,{timestamp(i)},{timestamp(i+1)},Base,,0,0,0,,"
    teal = r"\1c&HCBED55&"
    muted = r"\1c&HD9C6AB&"

    def label(x, y, style, text):
        return prefix + rf"{{\pos({x},{y}){style}}}{text}" + "\n"

    progress = round(1200 * (step + 1) / count)
    yield label(0, 720, teal + r"\p1", f"m 0 0 l {progress} 0 {progress} 4 0 4")
    yield label(27, 740, teal + r"\b1\fs35", f"0{scene}")
    yield label(106, 740, r"\fs34\b1", title)
    yield label(558, 735, muted + r"\fs21", "STRATADRIVE   /   CARLA   •   SIM TIME")
    yield label(558, 761, r"\fs21", f"Town06    /    Frame {pair['frame']}    /    10 Hz")
    yield label(1168, 737, r"\an9\fs42\b1", f"{abs(speed):.1f}" + r"{\fs24} km/h")
    # Delivery failed at barriers 2459, 2469 and 2479. Protection began at frame 2465.
    if scene == 4 and pair["frame"] >= 2455:
        text = "INPUT DROPPED" if pair["frame"] < 2465 else "PROTECTIVE STOP"
        if pair["frame"] in (2465, 2475):
            text += "   /   INPUT DROPPED"
        yield label(600, 33, r"\an8\b1\fs28\bord3\1c&H64CDFF&", text)
    for det in pair["detections"]:
        x, y, right, bottom = [round(value * 1200 / 2560) for value in det["box"]]
        w, h = right - x, bottom - y
        yield label(x, y, teal + r"\p1\bord1", f"m 0 0 l {w} 0 {w} {h} 0 {h} 0 0 "
                    f"m 2 2 l 2 {h-2} {w-2} {h-2} {w-2} 2 2 2")
        name = {0: "Person", 2: "Car", 7: "Truck"}.get(det["class_id"], "Object")
        yield label(x, y-27, r"\fs22\b1\bord2", f"{name}  {det['score']:.2f}")


def write_video(images, hud, filters, codec_args, output):
    with tempfile.TemporaryDirectory() as temp:
        (Path(temp) / "hud.ass").write_text("".join(hud), encoding="utf-8")
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-n", "-f", "rawvideo",
               "-pixel_format", "bgra", "-video_size", "2560x1536", "-framerate", "10",
               "-i", "pipe:0", "-filter_threads", "1", "-vf",
               filters + ",ass=hud.ass,format=yuv420p", *codec_args,
               str(output.resolve())]
        with subprocess.Popen(cmd, cwd=temp, stdin=subprocess.PIPE) as process:
            for folder, rgb in images:
                path = folder / "rgb" / f"{rgb['frame']}.bgra.gz"
                with gzip.open(path) as f:
                    data = f.read()
                if len(data) != 2560 * 1536 * 4 or hashlib.sha256(data).hexdigest() != rgb["sha256"]:
                    raise ValueError(f"Camera integrity error at {path}")
                process.stdin.write(data)
            process.stdin.close()
            if process.wait():
                raise RuntimeError("Video encoding failed")


def encode(trials, output):
    images = []
    hud = [HEADER]
    for scene, (trial, (title, start, count, first_hash)) in enumerate(zip(trials, CLIPS), 1):
        for step, (folder, pair, speed) in enumerate(frames(trial, start, count, first_hash)):
            hud.extend(overlay(len(images), scene, title, step, count, pair, speed))
            images.append((folder, pair["rgb"]))
    write_video(images, hud, "scale=1200:720:flags=area,pad=1200:800:0:0:0x101f30",
                ["-c:v", "libx264", "-threads", "2", "-crf", "25", "-movflags", "+faststart"],
                output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("crossing", "stationary", "braking", "loss", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    encode([args.crossing, args.stationary, args.braking, args.loss], args.output)
