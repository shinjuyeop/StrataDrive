#!/usr/bin/env python3
"""Make a mobile-readable 16:9 crop of the S01 pedestrian crossing at source cadence."""

import argparse
import hashlib
import json
from pathlib import Path

from encode_s01 import CLIPS, HEADER, frames, timestamp, write_video

# Keep the same field of view throughout the crossing. Both axes scale by 4/5.
LEFT, TOP = 850, 502
TEAL = r"\1c&HCBED55&"
NAVY = r"\1c&H301F10&"
KOREAN = r"\an5\fnNoto Sans CJK KR\b1"


def overlay(i, pair, speed):
    prefix = f"Dialogue: 0,{timestamp(i)},{timestamp(i+1)},Base,,0,0,0,,"

    def label(x, y, style, text):
        return prefix + rf"{{\pos({x},{y}){style}}}{text}" + "\n"

    def rect(x, y, w, h, color):
        return label(x, y, color + r"\p1", f"m 0 0 l {w} 0 {w} {h} 0 {h}")

    for det in pair["detections"]:
        if det["class_id"] != 0:
            continue
        x, y, right, bottom = [round((v - offset) * 4 / 5)
                               for v, offset in zip(det["box"], (LEFT, TOP, LEFT, TOP))]
        w, h = right - x, bottom - y
        yield label(x, y, TEAL + r"\p1\bord2", f"m 0 0 l {w} 0 {w} {h} 0 {h} 0 0 "
                    f"m 3 3 l 3 {h-3} {w-3} {h-3} {w-3} 3 3 3")
        center = x + w // 2
        yield rect(center - 74, y - 62, 148, 56, NAVY)
        yield label(center, y - 36, KOREAN + r"\fs52", "보행자")

    # m141ped-f, deploy/m14-1-crossing.md: lane entry at 3190, 45 kPa at +0.50 s,
    # body and wheels at rest at +6.20 s. Use the first camera sample after each event.
    if pair["frame"] >= 3810:
        status, color = "정차", TEAL
    elif pair["frame"] >= 3240:
        status, color = "제동 중", r"\1c&H64CDFF&"
    else:
        status, color = "주행 중", r"\1c&HFFE6BC&"
    yield label(172, 443, r"\an6\b1\fs68", f"{abs(speed):.1f}")
    yield label(185, 449, r"\an4\fs38\b1", "km/h")
    yield rect(310, 435, 338, 16, r"\1c&H57412C&")
    fill = round(338 * abs(speed) / 20)
    if fill:
        yield rect(310, 435, fill, 16, TEAL)
    yield label(756, 440, KOREAN + color + r"\fs57", status)


def encode(trial, output):
    # The annotations are specific to this run, even if another run starts at the same pose.
    report = Path(__file__).resolve().parents[2] / "deploy/m14-1-crossing.json"
    runs = json.loads(report.read_text(encoding="utf-8"))["runs"]
    hashes = next(run["sha256"] for run in runs if run["run"] == "m141ped-f")
    for name in ("metric-pairs.jsonl", "trace.jsonl.gz"):
        digest = hashlib.sha256()
        with (trial / name).open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        if digest.hexdigest() != hashes[f"trial/{name}"]:
            raise ValueError(f"Expected m141ped-f at {trial / name}")

    _, start, _, first_hash = CLIPS[0]
    hud = [HEADER.replace("X: 1200", "X: 864").replace("Y: 800", "Y: 486")]
    images = []
    for i, (folder, pair, speed) in enumerate(frames(trial, start + 18, 78, first_hash)):
        hud.extend(overlay(i, pair, speed))
        images.append((folder, pair["rgb"]))
    filters = f"crop=1080:500:{LEFT}:{TOP},scale=864:400:flags=area,pad=864:486:0:0:0x101f30"
    write_video(images, hud, filters, ["-c:v", "libwebp_anim", "-quality", "47", "-loop", "0"], output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("crossing", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    encode(args.crossing, args.output)
