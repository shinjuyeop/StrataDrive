"""Re-run archived F01/F04 inputs on NX without creating or advancing CARLA."""
import argparse
from contextlib import ExitStack
import gzip
import json
import os
from pathlib import Path
import time

from m11_localization import native_input, native_profile
from audit_m7_1r_work import f32, validate as validate_work
from m12_1b_transport import Codec
from camera_client import AsyncCamera
import receipt_ledger
from replay import connect, records
from vision import send_capture
from wire import DOMAIN, Session, fixed_json, parse_json


def entries(path):
    with path.open() as stream:
        return [json.loads(line) for line in stream]


def snapshot(native):
    return {key: native[key] for key in (
        "sensor_wheel", "returned_wheel", "localization", "classical", "classical_control", "learned_shadow",
        "plan_request", "plan_supervisor", "speed_control", "speed_selection", "lateral_control",
        "allocation_selection", "native_export",
        "admission", "electrical_steps", "settlement",
    ) if key in native}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--intervals", type=int, default=200)
    parser.add_argument("--diagnose", action="store_true",
                        help="record differences while replaying original physics as fixed input")
    args = parser.parse_args()
    if not 1 <= args.intervals <= 500:
        parser.error("archive replay accepts 1..500 completed intervals per trial")
    trial = args.archive
    bridge = json.loads(Path(os.environ["STRATADRIVE_M12_BRIDGE"]).read_text())
    ledger = os.environ.get("STRATADRIVE_M12_LATCH_DIR")
    directory = Path(ledger) if ledger else None
    measure_ledger = os.environ.get("STRATADRIVE_M12_LEDGER_TIMING") == "1"
    shadow = os.environ.get("STRATADRIVE_M12_ASYNC_CAMERA") == "1"
    if directory and shadow:
        parser.error("shadow vision cannot validate archived active admission for recovery")
    camera = json.loads((trial / "metric-config.json").read_text())
    loc = json.loads((trial / "localization-config.json").read_text())
    sensors = {row["frame"]: row for row in entries(trial / "localization-sensors.jsonl")}
    camera_rows = [row for row in entries(trial / "metric-pairs.jsonl") if "rgb" in row and "depth" in row]
    original = {row["frame"]: row for row in camera_rows}
    with gzip.open(trial / "trace.jsonl.gz", "rt") as trace:
        rows = [json.loads(next(trace)) for _ in range(args.intervals)]
    used = {int(row["native_input"].split()[5]) - 4 for row in rows}
    pairs = {stamp.frame: (stamp, planes) for stamp, planes, _ in
             records(trial, len(camera_rows), select_frames=used)}
    config = dict(episode=camera["episode"], actor=camera["ego"], rgb_sensor=camera["sensors"]["rgb"]["id"],
                  depth_sensor=camera["sensors"]["depth"]["id"], wall_enable=camera["wall_enable_ns"],
                  wider=camera["classical"]["name"] in ("f01", "f04"), ticks=camera["classical"]["ticks"],
                  loc_profile=native_profile(loc), route=(trial / "route.txt").read_text(),
                  model_sha256=camera["model_sha256"], fault="none")
    previous = None
    with (ExitStack() as stack, connect(bridge["control_port"]) as ctrl,
          (args.output / "archive-replay.jsonl").open("x") as evidence):
        diagnostics = stack.enter_context((args.output / "archive-diagnostics.jsonl").open("x")) if args.diagnose else None
        control = Session(ctrl, bridge["run"], "control", 5)
        if shadow:
            worker = AsyncCamera(os.environ["STRATADRIVE_M12_BRIDGE"], args.output, replayed=True)
            stack.callback(worker.close)
        else:
            video = stack.enter_context(connect(bridge["vision_port"]))
            vision = Session(video, bridge["run"], "vision", 5)
            codec = stack.enter_context(Codec(Path(bridge["codec"])))
        control.send("init", {"authority": "simulation-functional"}, fixed_json(config))
        ready, _ = control.receive({"actual"})
        if ready["status"] != "READY":
            raise ValueError("archived native control did not initialize")
        for i, row in enumerate(rows):
            wheel = row["native_input"].split()
            frame, source = int(wheel[5]), int(wheel[10])
            acquisition = sensors[frame]
            if acquisition["source_ns"] != source:
                raise ValueError("archived localization/wheel acquisition disagreement")
            lines = ([row["work_input"]] if i else []) + [
                native_input(acquisition, 42, DOMAIN, omit=row["localization_omission"]), row["native_input"]]
            pair = None
            if (capture := original.get(frame - 4)) is not None:
                stamp, planes = pairs[capture["frame"]]
                if stamp.frame != capture["frame"] or stamp.barrier_frame != frame:
                    raise ValueError("archived camera barrier mismatch")
                if shadow:
                    worker.infer(capture, camera, *planes)
                else:
                    reply = send_capture(vision, codec, stamp, *planes)
                    pair = dict(frame=stamp.frame, rgb_sha256=reply["rgb_sha256"],
                                depth_sha256=reply["depth_sha256"], host_observed_ns=capture["completed_wall_ns"],
                                host_state_ns=capture["state_wall_ns"])
            begin = time.monotonic_ns()
            meta = dict(frame=frame, source_ns=source, clock=DOMAIN, authority="simulation-functional")
            control.send("input", meta, fixed_json(dict(lines=lines, pair=pair)))
            header, body = control.receive({"actual"})
            elapsed = time.monotonic_ns() - begin
            if (header["frame"], header["source_ns"], header["clock"]) != (frame, source, DOMAIN):
                raise ValueError("archived native barrier identity changed")
            result = parse_json(body)
            if result.get("next_frame") != frame + 1:
                raise ValueError("archived native owner rejected next frame")
            validate_work(row, previous)
            previous = row
            receipt = row["receipt"]
            matches = result["admission"] == row["native"]["admission"]
            if diagnostics is not None:
                diagnostics.write(json.dumps(dict(frame=frame, source_ns=source, original=snapshot(row["native"]),
                                                  replayed=snapshot(result)), separators=(",", ":")) + "\n")
                diagnostics.flush()
            io_timing = {}
            if directory:
                if not matches and not args.diagnose:
                    raise ValueError(f"archived replay admission changed at frame {frame}")
                waiting_at = time.monotonic_ns()
                if os.environ.get("STRATADRIVE_M12_STREAM_PLANT") == "1":
                    receipt_ledger.wait_boundary(directory, frame+1, source)
                boundary_wait_ns = time.monotonic_ns() - waiting_at
                intent_io = receipt_ledger.intent(directory, frame+1, receipt["ticket"], source,
                                                  measure=measure_ledger)
                receipt_io = receipt_ledger.record(directory, receipt, source, (float(wheel[-2])+float(wheel[-1]))/2,
                                                   row["native"]["admission"], False, f32, measure=measure_ledger)
                if measure_ledger:
                    io_timing = dict(intent_io=intent_io, receipt_io=receipt_io, boundary_wait_ns=boundary_wait_ns,
                                     archive_interval_wall_ns=time.monotonic_ns() - begin)
            evidence.write(json.dumps(dict(frame=frame, source_ns=source, control_rtt_ns=elapsed,
                                           target_native_ns=header["target_native_ns"],
                                           normal=result["admission"]["normal"],
                                           matches_archive=matches, **io_timing)) + "\n")
            evidence.flush()
        # Retire before the next WORK transmission, like the original control cut.
        if shadow:
            stack.close()
        else:
            vision.send("end", {"authority": "none"})
        control.close()
        if directory:
            ack = receipt_ledger.wait_ack(directory, receipt)
            print(json.dumps(dict(replayed_receipts=args.intervals, last_durable_settlement=ack)))


if __name__ == "__main__":
    main()
