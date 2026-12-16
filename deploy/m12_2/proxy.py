"""Host-to-NX native barrier adapter for the existing CARLA plant driver."""
import json
import os
from pathlib import Path
import shlex
import signal
import sys
import time

from replay import connect
from wire import DOMAIN, ENDURANCE_TICKS, check_s01, Session, fixed_json, parse_json


def sever_tunnels(mode):
    guard = Path(os.environ["STRATADRIVE_M12_PROTECT_DIR"])
    links = json.loads((guard / "fixture-links.json").read_text())
    severed = []
    for lane in links if mode == "all" else ("actual",):
        pid, started = links[lane]
        try:
            pidfd = os.pidfd_open(pid)
            try:
                stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
                if stat[19] != started:
                    raise ValueError("fixture SSH process identity")
                signal.pidfd_send_signal(pidfd, signal.SIGTERM)
            finally:
                os.close(pidfd)
        except (FileNotFoundError, ProcessLookupError):
            pass
        severed.append(lane)
    (guard / "severed-links.json").write_text(json.dumps(severed))


def main(config_file, argv):
    local = json.loads(Path(config_file).read_text())
    if argv[1:5] != ["--native-solver-work", "1", "42", "7"] or len(argv) not in (14, 16):
        raise ValueError("distributed probe requires the M11 solver-work fixture")
    options = dict(zip(argv[6::2], argv[7::2], strict=True))
    expected = {"--sim-horizon-ms", "--route", "--speed-profile", "--classical"}
    if len(argv) == 16:
        expected.add("--learned-control")
    if options.keys() != expected:
        raise ValueError("unexpected distributed fixture options")
    init = sys.stdin.readline().split()
    if len(init) != 6 or init[0] != "METRIC_INIT":
        raise ValueError("missing CARLA camera binding")
    _, episode, actor, rgb, depth, wall_enable = init
    if actor != argv[5]:
        raise ValueError("camera/native actor mismatch")
    cap, near, _, wider = shlex.split(options["--classical"])
    cap = float(cap)
    case = local.get("case")
    endurance = case in ENDURANCE_TICKS
    if (case != "s01-20" and cap not in ((.5,) if endurance else (1.5, 2.0))) or near != "1" or wider not in ("0", "1"):
        raise ValueError("unregistered planning fixture")
    learned = "--learned-control" in options
    learned_fault = "none"
    if learned:
        learned_fault, _ = shlex.split(options["--learned-control"])
    planner = "learned" if learned else "classical"
    horizon = int(options["--sim-horizon-ms"])
    if (horizon % 10 or local.get("expected_physical_intervals", horizon // 10) != horizon // 10
            or local.get("planner", planner) != planner):
        raise ValueError("simulation horizon or planner differs from the run declaration")
    config = dict(episode=int(episode), actor=int(actor), rgb_sensor=int(rgb), depth_sensor=int(depth),
                  wall_enable=int(wall_enable), wider=bool(int(wider)), ticks=horizon//10,
                  loc_profile=options["--speed-profile"], route=Path(options["--route"]).read_text(),
                  model_sha256=local["model_sha256"], fault=learned_fault,
                  planner=planner, speed_cap_mps=cap, case=case,
                  cruise_reference=local.get("cruise_reference", False))
    if case == "s01-20":
        config["gnss_hz"] = local.get("gnss_hz")
        check_s01(config)
    cut = int(os.environ.get("STRATADRIVE_M12_CUT_AFTER", "0"))
    mode = os.environ.get("STRATADRIVE_M12_CUT_LANES", "control")
    if mode not in ("control", "actual", "all", "central") or (
        mode != "control" and (not cut or not os.environ.get("STRATADRIVE_M12_PROTECT_DIR"))
    ):
        raise ValueError("independent fault fixture requires a declared cut")
    if mode == "central":
        config["fixture_stop_native_after"] = cut
    if cut and not 150 <= cut < config["ticks"]:
        raise ValueError("control disconnect must be at a completed driving barrier")
    with connect(local["control_port"]) as stream:
        session = Session(stream, local["run"], "control", timeout_s=5)
        session.send("init", {"authority": "simulation-functional"}, fixed_json(config))
        header, _ = session.receive({"actual"})
        if header.get("status") != "READY" or header["authority"] != "none":
            raise ValueError("unexpected distributed handshake")
        lines = []
        pair = None
        count = 0
        for text in sys.stdin:
            if len(text) > 20001 or not text.endswith("\n"):
                raise ValueError("legacy native line bound")
            line = text[:-1]
            if line.startswith("M12_PAIR "):
                if pair is not None:
                    raise ValueError("duplicate camera result")
                pair = parse_json(line[9:])
                continue
            lines.append(line)
            if not line.startswith("WHEEL "):
                if len(lines) > 2:
                    raise ValueError("too many pending inputs")
                continue
            values = line.split()
            frame, source = int(values[5]), int(values[10])
            metadata = dict(frame=frame, source_ns=source, clock=DOMAIN, authority="simulation-functional")
            if cut and count == cut:
                print(f"Injected {mode} loss before frame {frame}, previous completed barriers {count}",
                      file=sys.stderr, flush=True)
                if guard := os.environ.get("STRATADRIVE_M12_PROTECT_DIR"):
                    (Path(guard) / "fault.json").write_text(json.dumps(dict(
                        mode=mode, frame=frame, last_completed=count, wall_ns=time.monotonic_ns())))
                if mode in ("actual", "all"):
                    sever_tunnels(mode)
                if mode in ("control", "all"):
                    session.close()
                    return
            session.send("input", metadata, fixed_json(dict(lines=lines, pair=pair)))
            header, payload = session.receive({"actual"})
            if any(header[k] != metadata[k] for k in ("frame", "source_ns", "clock")) or header["application"] != 42:
                raise ValueError("stale native result")
            reply = parse_json(payload)
            proposed = reply.get("next_frame") == frame + 1
            if proposed != (header["authority"] == "native-proof-only"):
                raise ValueError("native proof disagrees with the barrier")
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
            lines, pair = [], None
            count += 1
        if lines or pair is not None or count != config["ticks"] + 1:
            raise ValueError("distributed control ended at a partial barrier")
        session.send("end", {"authority": "none"})


if __name__ == "__main__":
    main(os.environ["STRATADRIVE_M12_BRIDGE"], sys.argv[1:])
