"""Show the original CARLA capture with frame-matched NX boxes from a run."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import time

from PIL import Image, ImageDraw


def latest_row(stream, match=lambda _row: True):
    last = None
    while True:
        offset = stream.tell()
        line = stream.readline()
        if not line.endswith("\n"):
            stream.seek(offset)
            return last
        row = json.loads(line)
        if match(row):
            last = row


def overlay(trial, row):
    frame = row["rgb"]
    result = row["distributed_camera"]
    if (frame["frame"], frame["source_ns"], frame["sha256"]) != (
            result["frame"], result["source_ns"], result["rgb_sha256"]):
        raise ValueError("mixed-frame RGB and NX overlay")
    with gzip.open(trial / frame["path"], "rb") as stream:
        raw = stream.read(2560 * 1536 * 4 + 1)
    if len(raw) != 2560 * 1536 * 4 or hashlib.sha256(raw).hexdigest() != frame["sha256"]:
        raise ValueError("viewer RGB identity")
    image = Image.frombytes("RGB", (2560, 1536), raw, "raw", "BGRX")
    paint = ImageDraw.Draw(image)
    for detected in row["detections"]:
        x1, y1, x2, y2 = detected["box"]
        paint.rectangle((x1,y1,x2,y2), outline="#65e8a1", width=5)
        paint.text((x1,y1), f"{detected['class_id']} {detected['score']:.2f}", fill="#65e8a1")
    return image


def main():
    from PIL import ImageTk
    import tkinter as tk

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--width", type=int, default=1120)
    parser.add_argument("--telemetry", type=Path)
    parser.add_argument("--close-after", type=float)
    args = parser.parse_args()
    window = tk.Tk()
    window.title("StrataDrive M12-2 | CARLA RGB · Orin NX")
    panel = tk.Label(window, text="Waiting for a matched CARLA / NX frame")
    panel.pack()
    status = tk.Label(window, anchor="w", padx=12, pady=8)
    status.pack(fill="x")
    vehicle_status = tk.Label(window, anchor="w", padx=12, pady=6)
    vehicle_status.pack(fill="x")
    stream = telemetry_stream = vision_stream = None
    originals = {}
    last_control = None
    last_plan = None
    deadline = time.monotonic() + args.close_after if args.close_after else None
    rendered = 0

    def refresh():
        nonlocal stream, telemetry_stream, vision_stream, rendered, last_control, last_plan
        path = args.trial / "metric-pairs.jsonl"
        if stream is None and path.is_file():
            stream = path.open()
        vision_path = args.trial / "vision-active.jsonl"
        if vision_stream is None and vision_path.is_file():
            vision_stream = vision_path.open()
        if stream:
            def inline(row):
                if "rgb" in row:
                    originals[row["frame"]] = row
                    if len(originals) > 24:
                        originals.pop(next(iter(originals)))
                return "rgb_sha256" in row.get("distributed_camera", {}) and "rgb" in row

            row = latest_row(stream, inline)
            if vision_stream:
                detection = latest_row(vision_stream, lambda item: item.get("frame") in originals and "nx" in item)
                if detection:
                    row = dict(originals[detection["frame"]], distributed_camera=detection,
                               detections=detection["detections"])
            if row:
                try:
                    image = overlay(args.trial, row)
                    image.thumbnail((args.width, args.width))
                    panel.image = ImageTk.PhotoImage(image)
                    panel.configure(image=panel.image, text="")
                    camera = row["distributed_camera"]
                    status.configure(text=f"frame {row['frame']} | sim {row['source_ns']/1e9:.3f}s | "
                                     f"NX detector {camera['nx']['infer_stages_ns'][-1]/1e6:.1f}ms | "
                                     f"Host response {camera['host_total_ns']/1e6:.1f}ms")
                    rendered += 1
                    print(f"{row['frame']} rendered+matched", flush=True)
                except (OSError, ValueError) as error:
                    status.configure(text=str(error))
        if args.telemetry and telemetry_stream is None and args.telemetry.is_file():
            telemetry_stream = args.telemetry.open()
        if telemetry_stream:
            record = latest_row(telemetry_stream)
            if record:
                observation = record["observation"]
                command = observation.get("admission", {})
                supervisor = observation.get("plan_supervisor")
                controller = observation.get("speed_control")
                if supervisor:
                    last_plan = (record["frame"], supervisor)
                if controller:
                    last_control = (record["frame"], controller)
                status_text = (f"vehicle status frame {record['frame']} | "
                               f"steering {command.get('angle_rad', 0):.3f} rad | "
                               f"drive {command.get('torque_nm', 0):.1f} Nm | "
                               f"brake {command.get('pressure_pa', 0)/1000:.1f} kPa")
                if last_plan:
                    pframe, plan = last_plan
                    authority = {1: "Classical", 2: "Learned", 3: "Protection"}.get(plan["authority"], "Pending")
                    status_text += (f"\nplan frame {pframe}: {authority} | "
                                    f"observed gap {plan.get('obstacle_gap_m', 0):.2f} m")
                if last_control:
                    release_frame, release = last_control
                    status_text += (f"\ncontroller frame {release_frame}: "
                                    f"{release['speed_mps']:.2f} / {release['target_mps']:.2f} m/s")
                vehicle_status.configure(text=status_text)
        if deadline is not None and time.monotonic() >= deadline:
            window.destroy()
        else:
            window.after(100, refresh)

    window.after(0, refresh)
    try:
        window.mainloop()
    finally:
        if stream:
            stream.close()
        if telemetry_stream:
            telemetry_stream.close()
        if vision_stream:
            vision_stream.close()
    return 0 if rendered else 1


if __name__ == "__main__":
    raise SystemExit(main())
