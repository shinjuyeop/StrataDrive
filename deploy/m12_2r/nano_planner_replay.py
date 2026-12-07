"""Run a read-only Nano960 functional comparison on the M11 camera/localization/force stream."""

import argparse
from contextlib import ExitStack
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import zlib


NANO = "ae8e94afe206a7323a9472a4d0be2fe4adf4b3c70e04d99d5dd3bab286c2a863"
RESIZE = "c794c51f3a997605081c8faef38220ed5bbc124fc45c41a703fe29f534dd1a81"


def rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def stage(trial, diagnostics, output):
    from PIL import Image
    from m11_localization import native_input

    cfg = json.loads((trial / "metric-config.json").read_bytes())
    loc = json.loads((trial / "localization-config.json").read_bytes())
    slots = list(rows(diagnostics))
    first, last = slots[0]["frame"], slots[-1]["frame"]
    sensors = {
        r["frame"]: r
        for r in rows(trial / "localization-sensors.jsonl")
        if first <= r["frame"] <= last
    }
    pairs = [
        r
        for r in rows(trial / "metric-pairs.jsonl")
        if r["barrier_frame"] in sensors and "rgb" in r and "depth" in r
    ]
    epoch, clock = pairs[0]["epoch"], pairs[0]["source_clock"]
    if (cfg["episode"], cfg["ego"]) != (loc["world_id"], loc["ego_id"]):
        raise ValueError("localization and metric archive owners differ")
    if len(slots) != last - first + 1 or any(
        row["frame"] != first + i
        or sensors[row["frame"]]["source_ns"] != row["source_ns"]
        for i, row in enumerate(slots)
    ):
        raise ValueError("nonconsecutive or mismatched diagnostic input")
    expected_pair = (
        epoch,
        clock,
        cfg["sensors"]["rgb"]["id"],
        cfg["sensors"]["depth"]["id"],
    )
    if any(
        tuple(pair[k] for k in ("epoch", "source_clock", "rgb_sensor", "depth_sensor"))
        != expected_pair
        for pair in pairs
    ):
        raise ValueError("camera session or sensor mismatch")
    output.mkdir()
    events = []
    for frame, sensor in sensors.items():
        events.append(
            (sensor["source_ns"], 0, native_input(sensor, epoch, clock, replay=True))
        )
    for pair in pairs:
        record = {
            k: v
            for k, v in pair.items()
            if k
            in (
                "epoch",
                "frame",
                "source_ns",
                "barrier_source_ns",
                "barrier_frame",
                "state_wall_ns",
                "completed_wall_ns",
                "source_clock",
                "wall_clock",
                "rgb_sensor",
                "depth_sensor",
                "rgb_wall_ns",
                "depth_wall_ns",
            )
        }
        record["revision"] = 2
        for plane, method in (
            ("rgb", Image.Resampling.BILINEAR),
            ("depth", Image.Resampling.NEAREST),
        ):
            ref = pair[plane]
            if (ref["frame"], ref["source_ns"]) != (
                record["frame"],
                record["source_ns"],
            ):
                raise ValueError("archive exposure mismatch")
            raw = gzip.decompress((trial / ref["path"]).read_bytes())
            if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
                raise ValueError("archive pixel digest mismatch")
            # Nearest-neighbour sampling preserves each packed 24-bit depth value.
            compact = (
                Image.frombytes("RGBX", (2560, 1536), raw)
                .resize((960, 576), method)
                .tobytes()
            )
            path = f"{pair['frame']}-{plane}.z"
            (output / path).write_bytes(zlib.compress(compact, 1))
            record[plane] = dict(
                frame=ref["frame"],
                source_ns=ref["source_ns"],
                path=path,
                original_sha256=ref["sha256"],
                sha256=hashlib.sha256(compact).hexdigest(),
            )
        events.append((pair["barrier_source_ns"], 1, record))
    for row in slots:
        audit = row["replayed"].get("classical")
        if not audit:
            continue
        if audit["force"] != row["original"]["classical"]["force"]:
            raise ValueError("replayed force differs from the original release")
        pose = audit.get("pose")
        imu = None
        if pose:
            source = sensors[pose["stamp"][2]]
            if pose["stamp"][3] != source["source_ns"]:
                raise ValueError("planner/IMU clock identity")
            if source.get("imu"):
                imu = [*pose["stamp"], source["imu"]["acceleration_ue_mps2"][0]]
        events.append(
            (
                audit["release_ns"],
                2,
                dict(
                    force=audit["force"],
                    imu=imu,
                    expected_pose=pose["stamp"] if pose else None,
                ),
            )
        )
    pair = pairs[0]
    init = [
        epoch,
        clock,
        sensors[first]["source_ns"],
        pair["wall_clock"],
        cfg["wall_enable_ns"],
        cfg["episode"],
        cfg["ego"],
        pair["rgb_sensor"],
        pair["depth_sensor"],
        loc["initial_yaw_rad"],
        loc["profile"]["gnss"]["rear_lever_x_m"],
    ]
    (output / "input.json").write_text(
        json.dumps(
            dict(
                init=init,
                events=sorted(events),
                ego=cfg["ego"],
                episode=cfg["episode"],
                speed_cap=cfg["classical"]["speed_cap_mps"],
            )
        )
    )
    shutil.copyfile(trial / "route.txt", output / "route.txt")


def run(args):
    from m12_1c_perception import ProfileDetector
    from m11_metric_camera import pair_fields
    from audit_m11_classical import replay_input

    cfg = json.loads((args.folder / "input.json").read_bytes())
    options = SimpleNamespace(
        width=960,
        height=576,
        size=640,
        model=args.model,
        sha256=NANO,
        mode="binding",
        library=args.resize,
        library_sha256=RESIZE,
        engine=None,
        engine_sha256=None,
        image_health=False,
        preload=False,
        profile=False,
    )
    inputs, learned_inputs, metrics = [], [], []
    with (
        ExitStack() as stack,
        subprocess.Popen(
            [args.metric, "--nano960-shadow"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as proc,
    ):
        detector = ProfileDetector(options, stack)

        def write(line):
            proc.stdin.write((line + "\n").encode())

        def answer():
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        write("INIT " + " ".join(map(str, cfg["init"])))
        for stamp, op, row in cfg["events"]:
            if op == 0:
                write(row)
            elif op == 1:
                pixels = []
                for plane in ("rgb", "depth"):
                    info = row[plane]
                    raw = zlib.decompress((args.folder / info["path"]).read_bytes())
                    if hashlib.sha256(raw).hexdigest() != info["sha256"]:
                        raise ValueError("compact camera digest mismatch")
                    pixels.append(raw)
                det, latency = detector.infer(pixels[0])
                row["detections"] = [
                    dict(class_id=k, score=s, box=b) for k, s, b in det
                ]
                proc.stdin.write(pair_fields(row, dict(cfg, model_sha256=NANO)))
                proc.stdin.write(pixels[1] + b"\n")
                scene = answer()
                metrics.append(
                    dict(
                        frame=row["frame"],
                        accepted=scene["accepted"],
                        reason=scene["reason"],
                        tracks=len(scene["tracks"]),
                        latency_ns=latency[-1],
                    )
                )
            else:
                write("PLAN " + str(stamp))
                audit = answer()
                if (
                    audit["pose"]
                    and row["expected_pose"]
                    and audit["pose"]["stamp"] != row["expected_pose"]
                ):
                    raise ValueError("planner slot bound to another EKF frame")
                audit["force"] = row["force"]
                line = replay_input(audit)
                inputs.append(line)
                imu = row["imu"]
                learned_inputs.append(
                    line + (" 1 " + " ".join(map(str, imu)) if imu else " 0")
                )
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("metric process failed")
    argv = [args.planner, args.folder / "route.txt", str(cfg["speed_cap"])]
    result = dict(metric=metrics)
    for name, cmd, data in (
        ("classical", argv, inputs),
        ("learned_supervised", [*argv, args.manifest, "nominal"], learned_inputs),
    ):
        reply = subprocess.run(
            cmd,
            input="\n".join(data) + "\n",
            text=True,
            capture_output=True,
            env=dict(os.environ, STRATADRIVE_REPLAY_PROFILE_FOLLOWING="1"),
        )
        if reply.returncode:
            raise RuntimeError(reply.stderr)
        result[name] = [json.loads(s) for s in reply.stdout.splitlines()]
        if len(result[name]) != len(inputs):
            raise ValueError("incomplete native planner reply")
    args.output.write_text(json.dumps(result, allow_nan=False) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    prepare = sub.add_parser("stage")
    for k in ("trial", "diagnostics", "folder"):
        prepare.add_argument(k, type=Path)
    execute = sub.add_parser("run")
    for k in ("folder", "model", "resize", "metric", "planner", "manifest", "output"):
        execute.add_argument(k, type=Path)
    args = cli.parse_args()
    if args.action == "stage":
        stage(args.trial, args.diagnostics, args.folder)
    else:
        run(args)
