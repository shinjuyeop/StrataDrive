"""Bind a CARLA fixture session to the existing ARM64 vehicle runtime."""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import re
import selectors
import socket
import subprocess
import time

from physical_ai.perception.async_native_2k_v1 import MODEL_SHA256
from physical_ai.perception.depth_handoff import write_depth, HEIGHT, WIDTH
from wire import DOMAIN, ENDURANCE_TICKS, S01, check_s01, straight_scope, monotonic, parse_json

SCOPE = (1, 42, 7)
MODEL_PROFILE = re.compile(r"m11:control(?: [+-]?[\deE.]+){3}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_REPLY = 262144


def native_args(args, config, route, depth):
    actor, ticks = config["actor"], config["ticks"]
    planner = config.get("planner", "learned")
    cap = config.get("speed_cap_mps", 2.0)
    endurance = ENDURANCE_TICKS.get(config.get("case"))
    cruise = config.get("cruise_reference", False)
    valid_horizon = (ticks == endurance and (planner == "learned" or cruise) and config["fault"] == "none") if endurance else (
        type(ticks) is int and 1000 <= ticks <= 3000)
    straight = S01.get(config.get("case"))
    if straight:
        check_s01(config)
    if (type(actor) is not int or not 0 < actor < (1 << 32) or type(ticks) is not int
            or (not straight and not valid_horizon) or config["fault"] not in ("none", "timeout", "invalid", "both")
            or type(cruise) is not bool or (cruise and not endurance)
            or (config.get("case") == "endurance-1" and not cruise)
            or planner not in ("learned", "classical") or (planner == "classical" and config["fault"] != "none")
            or type(cap) not in (int, float) or (not straight and cap not in ((.5,) if endurance else (1.5, 2.0)))
            or config["model_sha256"] != MODEL_SHA256 or not MODEL_PROFILE.fullmatch(config["loc_profile"])
            or type(config["wider"]) is not bool):
        raise ValueError("unregistered M12 simulation configuration")
    points = config["route"].splitlines()
    # Full digest above pins all points, including the separate 1 km road.
    max_lines = 2002 if config.get("case") == "flat-60" else 1000
    if not 3 <= len(points) <= max_lines or points[0] != (straight.header if straight else "PROFILE M11-3"):
        raise ValueError("invalid route shape")
    route.write_text(config["route"])
    command = [str(args.native), "--native-solver-work", "1", "42", "7", str(actor),
               "--sim-horizon-ms", str(ticks * 10), "--route", str(route),
               "--speed-profile", config["loc_profile"],
               "--classical", f"{cap} 1 {json.dumps(str(depth))} {int(config['wider'])}"]
    if planner == "learned":
        command.extend(["--learned-control", f"{config['fault']} {json.dumps(str(args.learned))}"])
    return command


def pipe_write(stream, data):
    # No legacy native command exceeds PIPE/record bounds. Keep one total
    # watchdog while the local native child consumes the barrier transaction.
    fd = stream.fileno()
    os.set_blocking(fd, False)
    end = time.monotonic() + 4
    view = memoryview(data)
    with selectors.DefaultSelector() as wait:
        wait.register(fd, selectors.EVENT_WRITE)
        while view:
            remaining = end - time.monotonic()
            if remaining <= 0 or not wait.select(remaining):
                raise TimeoutError("native control write")
            try:
                sent = os.write(fd, view)
            except BlockingIOError:
                continue
            view = view[sent:]


def pipe_reply(stream):
    fd = stream.fileno()
    os.set_blocking(fd, False)
    end = time.monotonic() + 4
    raw = bytearray()
    with selectors.DefaultSelector() as wait:
        wait.register(fd, selectors.EVENT_READ)
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0 or not wait.select(remaining):
                raise TimeoutError("native control reply")
            try:
                chunk = os.read(fd, 8192)
            except BlockingIOError:
                continue
            if not chunk:
                raise EOFError("native ARM64 process stopped")
            raw.extend(chunk)
            if len(raw) > MAX_REPLY:
                raise ValueError("native control output bound")
            if b"\n" in raw:
                if raw.count(b"\n") != 1 or raw[-1] != 10:
                    raise ValueError("unexpected extra native output")
                if not isinstance(parse_json(raw), dict):
                    raise ValueError("expected a native barrier result")
                return raw


def pair_line(record, barrier, host_observed, host_state, *, active=False):
    capture, detections, _, _, _ = record
    owner = (capture.episode, capture.actor, capture.rgb_sensor, capture.depth_sensor)
    time_bound = capture.barrier_ns <= barrier < capture.expires_ns if active else capture.barrier_ns == barrier
    if (not time_bound or not max(capture.rgb_host_ns, capture.depth_host_ns, host_state) <= host_observed
            or len(detections) > 300):
        raise ValueError("incompatible camera delivery barrier")
    fields = ["PAIR", barrier, host_observed, host_state,
              42, capture.clock, 1, capture.frame, capture.source_ns, capture.rgb_host_ns,
              capture.revision, *owner, 42, capture.clock, capture.frame, capture.source_ns,
              capture.depth_host_ns, capture.revision, *owner, MODEL_SHA256, len(detections)]
    for cls, score, box in detections:
        fields.extend((cls, score, *box))
    return " ".join(map(str, fields))


def validate_inputs(lines, identity, frame, source, previous):
    if (type(frame) is not int or type(source) is not int or frame <= 0 or source <= 0
            or (previous and (frame != previous[0] + 1 or source <= previous[1]))):
        raise ValueError("native frame order")
    if not lines or any(len(line) > 20000 or "\x00" in line for line in lines):
        raise ValueError("native frame input bound")
    commands = [line.split(" ", 1)[0] for line in lines]
    expected = ["LOC", "WHEEL"] if previous is None else ["WORK", "LOC", "WHEEL"]
    if commands != expected:
        raise ValueError("expected original work, localization and wheel samples")
    wheel = lines[-1].split()
    location = lines[-2].split()
    if ([int(x) for x in wheel[1:6]] != [*SCOPE, DOMAIN, frame]
            or [int(x) for x in wheel[8:11]] != [identity[1], frame, source]
            or [int(x) for x in location[1:5]] != [42, DOMAIN, frame, source]):
        raise ValueError("native control source lineage")


def someip_config(path, run):
    config = dict(unicast="127.0.0.1", network=f"m12-{run}", routing="central",
                  applications=[dict(name=role, id=client, threads=2, max_dispatchers=1)
                                for role, client in (("central", "0x1311"), ("front", "0x1422"),
                                                     ("rear", "0x1522"))],
                  logging=dict(level="warning", console="false", dlt="false",
                               file={"enable": "true", "path": str(path.parent.resolve() / "someip.log")}),
                  services=[dict(service=hex(service), instance="0x0001")
                            for service in range(0x5344, 0x534c)])
    config["service-discovery"] = {"enable": "false"}
    config["max-payload-size-local"] = 1024
    config["endpoint-queue-limit-local"] = 8192
    path.write_text(json.dumps(config))


@contextmanager
def depth_channel(path, *, mapped):
    """Only the serialized S01 session may share a read-only view with its child."""
    if not mapped:
        with path.open("xb", buffering=0) as out:
            yield out, path, ()
        return
    import fcntl
    with os.fdopen(os.memfd_create("s01-depth", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING),
                   "wb", buffering=0) as out:
        out.truncate(WIDTH*HEIGHT*4)
        fcntl.fcntl(out, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
        with open(f"/proc/self/fd/{out.fileno()}", "rb", buffering=0) as reader:
            fd = reader.fileno()
            yield out, Path(f"/proc/self/fd/{fd}"), (fd,)


def serve(args, channel, slot, root, evidence):
    from vision import binding

    header, body = channel.receive({"init"})
    config = parse_json(body)
    if header["authority"] != "simulation-functional":
        raise ValueError("unsupported authority")
    mission = config.get("case") if config.get("case") in S01 else None
    if mission != straight_scope(os.environ.get("STRATADRIVE_M14_S01_SIL")):
        raise ValueError("S01 requires matching control and camera sessions")
    endurance = ENDURANCE_TICKS.get(config.get("case"), 0)
    if endurance != int(os.environ.get("STRATADRIVE_M12_ENDURANCE_TICKS", "0")):
        raise ValueError("endurance requires the matching bounded functional session scope")
    owner = (config["episode"], config["actor"], config["rgb_sensor"], config["depth_sensor"])
    if (any(type(x) is not int or x <= 0 for x in owner) or owner[2] == owner[3]
            or type(config["wall_enable"]) is not int or config["wall_enable"] <= 0):
        raise ValueError("invalid native owner identities")
    route, depth = root / "route.txt", root / "depth.bgra"
    active_camera = os.environ.get("STRATADRIVE_M12_ACTIVE_CAMERA") == "1"
    mapped = slot.mapped if slot is not None else None
    if (mapped is not None) != (mission is not None) or (mapped is not None and active_camera):
        raise ValueError("incompatible depth handoff")
    handoff = nullcontext(mapped) if mapped is not None else depth_channel(depth, mapped=False)
    with handoff as link, socket.create_connection(
            ("127.0.0.1", args.plant_port), timeout=5) as plant, (
            args.output / "native.stderr").open("x") as stderr, (args.output / "telemetry.jsonl").open("x") as telemetry:
        frames, source_path, inherited = link
        command = native_args(args, config, route, source_path)
        plant.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        env = dict(os.environ, STRATADRIVE_M12_PLANT_FD=str(plant.fileno()))
        if env.get("STRATADRIVE_M12_LIVE_SOMEIP") == "1":
            cfg = args.output / "carla-someip.json"
            someip_config(cfg, args.run)
            env["VSOMEIP_CONFIGURATION"] = str(cfg.resolve())
            env["STRATADRIVE_M12_SOMEIP_EVIDENCE"] = str(args.output)
        if env.get("STRATADRIVE_M12_FRONT_CAN"):
            env["STRATADRIVE_M12_CAN_TRACE"] = str(args.output / "socketcan.csv")
        env.pop("STRATADRIVE_M12_STREAM_PLANT", None)
        if os.environ.get("STRATADRIVE_M12_STREAM_PLANT") == "1":
            env["STRATADRIVE_M12_STREAM_PLANT"] = "1"
        env.pop("STRATADRIVE_M12_MERGE_BEGIN", None)
        if os.environ.get("STRATADRIVE_M12_MERGE_BEGIN") == "1":
            env["STRATADRIVE_M12_MERGE_BEGIN"] = "1"
        env.pop("STRATADRIVE_M13_CRUISE_REFERENCE", None)
        if config.get("cruise_reference"):
            env["STRATADRIVE_M13_CRUISE_REFERENCE"] = "1"
        if os.environ.get("STRATADRIVE_M12_TRACE_PLANT") == "1":
            if env.get("STRATADRIVE_M12_STREAM_PLANT") == "1":
                env["STRATADRIVE_M12_STREAM_NX_TRACE"] = str(args.output / "plant-wait-nx.csv")
            else:
                env["STRATADRIVE_M12_PLANT_NX_TRACE"] = str(args.output / "plant-rpc-nx.csv")
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                   pass_fds=(plant.fileno(), *inherited), env=env, bufsize=0)
        # The child alone owns its authenticated plant stream.
        plant.close()
        try:
            pipe_write(process.stdin, ("METRIC_INIT " + " ".join(map(str, (*owner, config["wall_enable"]))) + "\n").encode())
            previous = None
            channel.send("actual", dict(status="READY", authority="none"), b"{}")
            for index in range(config["ticks"] + 1):
                header, body = channel.receive({"input"})
                if (args.output / "evidence-storage-failed").exists():
                    raise RuntimeError("functional evidence transfer stopped")
                started = monotonic()
                frame, source = header["frame"], header["source_ns"]
                value = parse_json(body)
                if header["authority"] != "simulation-functional" or header["clock"] != DOMAIN:
                    raise ValueError("native barrier clock/authority")
                lines = value["lines"]
                validate_inputs(lines, owner, frame, source, previous)
                if config.get("fixture_stop_native_after") == index and 150 <= index < config["ticks"]:
                    process.kill()
                    raise RuntimeError("declared native control process termination")
                pair = value.get("pair")
                if pair:
                    if slot is None:
                        raise ValueError("shadow vision cannot supply native planning input")
                    record = slot.take(pair["frame"], pair["rgb_sha256"], pair["depth_sha256"], latest=active_camera)
                    if record is not None:
                        stamp = record[0]
                        eligible = stamp.barrier_frame <= frame if active_camera else stamp.barrier_frame == frame
                        if binding(stamp)[:4] != owner or not eligible:
                            raise ValueError("camera owner/barrier mismatch")
                        if mapped is None:
                            write_depth(frames, record[4])
                        lines = lines[:-1] + [pair_line(record, source, pair["host_observed_ns"],
                                                        pair["host_state_ns"], active=active_camera), lines[-1]]
                pipe_write(process.stdin, ("\n".join(lines) + "\n").encode())
                reply = pipe_reply(process.stdout)
                if (args.output / "evidence-storage-failed").exists():
                    raise RuntimeError("functional evidence transfer stopped")
                completed = monotonic()
                result = parse_json(reply)
                if mapped is not None and pair:
                    slot.consumed(record[0])
                authority = "native-proof-only" if result.get("next_frame") == frame+1 else "none"
                fields = dict(frame=frame, source_ns=source, clock=DOMAIN, application=42,
                              authority=authority, target_native_ns=completed-started)
                if active_camera and pair:
                    fields["camera_claim"] = pair["frame"]
                    fields["camera_admitted"] = stamp.frame if record is not None else None
                channel.send("actual", fields, reply)
                evidence.write(json.dumps(fields, separators=(",", ":")) + "\n")
                evidence.flush()
                observation = {key: result[key] for key in (
                    "localization", "classical_control", "admission", "settlement",
                    "speed_selection", "speed_control", "plan_supervisor", "plan_request",
                    "localization_protection_ns",
                ) if key in result}
                telemetry.write(json.dumps(dict(frame=frame, source_ns=source, clock=DOMAIN,
                                               observation=observation), separators=(",", ":"))+"\n")
                telemetry.flush()
                if authority == "none":
                    return
                previous = frame, source
            channel.receive({"end"})
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            evidence.write(json.dumps(dict(native_exit=process.returncode))+"\n")
