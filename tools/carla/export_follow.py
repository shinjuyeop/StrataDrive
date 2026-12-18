"""Render the w14nf follow chart from the published CSV or the original capture."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

from export_wall_pair import DEPLOY, export_image, require, verify

MEDIA = DEPLOY.parent / "docs/media/carla"
CSV = "w14nf.csv"
PHOTOS = (5672, 6064)
FIELDS = ("frame", "ego_kmh", "lead_kmh", "gap_m")
TRACE_SHA = "7c0be48d2bc7895e63813adc75a23984f9e4a79627c2e97ed8b69754a823b638"


def extract(run, report, output):
    """Use the same projected body outlines as the independent follow audit."""
    sys.path.insert(0, str(DEPLOY / "m12_2r"))
    from audit_s01_obstacle import car_geometry

    trial = run / "trial"
    for name in ("trial/result.json", "trial/target.json", "trial/shadow-transport.json"):
        verify(run, report["hashes"], name)
    digest = hashlib.sha256()
    with (trial / "trace.jsonl").open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    require(digest.hexdigest() == TRACE_SHA, "physical trace mismatch")
    rows = []
    geometry, _ = car_geometry(run, lead_log=rows)
    audit = report["follow"]
    for key in ("samples", "min_clearance_m", "final_clearance_m"):
        require(geometry[key] == audit["geometry"][key], f"follow audit mismatch: {key}")
    motion = audit["motion"]
    selected = {*PHOTOS, motion["first_frame"], motion["last_frame"], int(report["end"]["frame"]),
                audit["origin"] + motion["first_tick"], audit["geometry"]["request_frame"],
                min(rows, key=lambda r: r["gap"])["frame"]}
    with (output / CSV).open("x", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(FIELDS)
        for row in rows:
            frame = row["frame"]
            if frame >= motion["launch"] and ((frame - motion["launch"]) % 10 == 0 or frame in selected):
                writer.writerow((frame, f'{abs(row["speed"])*3.6:.5f}',
                                 f'{abs(row["target_speed"])*3.6:.5f}', f'{row["gap"]:.5f}'))
    for frame in PHOTOS:
        export_image(trial, frame, report["binding"], output / f"w14nf-{frame}.png")


def chart(table, report):
    audit = report["follow"]
    motion = audit["motion"]
    launch, end = motion["launch"], int(report["end"]["frame"])
    with table.open() as stream:
        reader = csv.DictReader(stream)
        require(tuple(reader.fieldnames) == FIELDS, "unknown columns")
        rows = [(int(r["frame"]), *(float(r[k]) for k in FIELDS[1:])) for r in reader]
    frames = [r[0] for r in rows]
    require(frames == sorted(set(frames)) and frames[0] == launch and frames[-1] == end
            and set(range(launch, end + 1, 10)) <= set(frames), "incomplete trace")
    require(all(0 <= v <= 22 and 0 <= u <= 22 and 0 <= d <= 55 for _, v, u, d in rows),
            "out-of-range telemetry")
    gap = audit["geometry"]["final_clearance_m"]
    require(abs(rows[-1][-1] - gap) < .00001, "final gap")
    def x(frame):
        return 85 + 930 * (frame - launch) / (end - launch)

    start, stop = x(motion["first_frame"]), x(motion["last_frame"] + 1)
    brake = x(audit["origin"] + motion["first_tick"])
    teal, gold, blue = "#56efc9", "#ffbd69", "#87c8ff"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="580" viewBox="0 0 1080 580" role="img" aria-labelledby="title desc">',
           '<title id="title">CARLA S01 · Following a braking vehicle</title>',
           f'<desc id="desc">w14nf. Ten seconds of evaluated following, then a normal stop with {gap:.3f} m remaining. Source SHA-256 {TRACE_SHA}.</desc>',
           '<rect width="1080" height="580" rx="16" fill="#102236"/>',
           '<g font-family="DejaVu Sans,sans-serif" font-size="18" fill="#e9f2fb">']

    def label(x, y, text, color="#cfdfef", size=17, align="start"):
        svg.append(f'<text x="{x:.1f}" y="{y}" fill="{color}" font-size="{size}" text-anchor="{align}">{text}</text>')

    def line(x1, y1, x2, y2, color="#314961", width=1):
        svg.append(f'<path d="M{x1:.1f} {y1} L{x2:.1f} {y2}" stroke="{color}" stroke-width="{width}"/>')

    label(36, 45, "Following a braking vehicle", "#ffffff", 27)
    label(1040, 43, "CARLA   /   Host + Orin NX   /   w14nf", blue, 17, "end")
    line(36, 67, 1040, 67)
    for left, name, color in [(85, "Ego", teal), (201, "Lead", gold), (335, "Gap", blue)]:
        line(left, 96, left + 31, 96, color, 4)
        label(left + 42, 102, name)
    label((start + stop) / 2, 102, "10 s follow", "#c5ddff", 18, "middle")
    label(brake + 9, 102, "Braking", gold, 17)
    svg.append(f'<rect x="{start:.2f}" y="120" width="{stop-start:.2f}" height="374" fill="#1e4160"/>')
    for tick in (0, 10, 20, 30, 40, 50, 56):
        px = x(launch + tick * 100)
        line(px, 120, px, 494)
        label(px, 524, tick, align="middle")
    for base, step, ticks in [(301, 8, (0, 10, 20)), (494, 2.6, (0, 20, 40))]:
        for tick in ticks:
            y = base - step * tick
            line(85, y, 1015, y)
            label(68, y + 6, tick, align="end")
    label(22, 110, "km/h", size=16)
    label(51, 359, "m")
    line(brake, 117, brake, 494, gold, 2)
    for index, base, scale, color in [(1, 301, 8, teal), (2, 301, 8, gold), (3, 494, 2.6, blue)]:
        points = " ".join(f"{x(r[0]):.1f},{base-scale*r[index]:.1f}" for r in rows)
        dash = ' stroke-dasharray="8 5"' if index == 2 else ''
        svg.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="3.5" stroke-linejoin="round"{dash}/>')
    svg.append(f'<circle cx="1015" cy="{494-2.6*gap:.2f}" r="6" fill="{blue}"/>')
    label(1014, 435, f"{gap:.3f} m", blue, 21, "end")
    label(550, 560, "Time since first drive torque (s)   /   10 ms physics steps", align="middle")
    return "\n".join([*svg, "</g></svg>", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory")
    parser.add_argument("--run", type=Path, help="original w14nf directory, including trial/")
    args = parser.parse_args()
    results = json.loads((DEPLOY / "m14-1-wall-control.json").read_text())
    report, = (r for r in results["runs"] if r["run"] == "w14nf")
    args.output.mkdir(parents=True, exist_ok=False)
    if args.run:
        extract(args.run, report, args.output)
    table = (args.output if args.run else MEDIA) / CSV
    (args.output / "w14nf.svg").write_text(chart(table, report))


if __name__ == "__main__":
    main()
