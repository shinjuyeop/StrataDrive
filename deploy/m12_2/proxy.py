"""Host-to-NX native barrier adapter for the existing CARLA plant driver."""
import json
import os
from pathlib import Path
import shlex
import sys

from replay import connect
from wire import DOMAIN, Session, fixed_json, parse_json


def main(config_file, argv):
    local = json.loads(Path(config_file).read_text())
    if argv[1:5] != ["--native-solver-work", "1", "42", "7"] or len(argv) != 16:
        raise ValueError("distributed probe requires the M11 solver-work fixture")
    options = dict(zip(argv[6::2], argv[7::2], strict=True))
    expected = {"--sim-horizon-ms", "--route", "--speed-profile", "--classical", "--learned-control"}
    if options.keys() != expected:
        raise ValueError("unexpected distributed fixture options")
    init = sys.stdin.readline().split()
    if len(init) != 6 or init[0] != "METRIC_INIT":
        raise ValueError("missing CARLA camera binding")
    _, episode, actor, rgb, depth, wall_enable = init
    if actor != argv[5]:
        raise ValueError("camera/native actor mismatch")
    cap, near, _, wider = shlex.split(options["--classical"])
    if (float(cap), near, wider in ("0", "1")) != (2.0, "1", True):
        raise ValueError("unregistered planning fixture")
    learned_fault, _ = shlex.split(options["--learned-control"])
    horizon = int(options["--sim-horizon-ms"])
    if horizon % 10:
        raise ValueError("simulation horizon must use 10ms steps")
    config = dict(episode=int(episode), actor=int(actor), rgb_sensor=int(rgb), depth_sensor=int(depth),
                  wall_enable=int(wall_enable), wider=bool(int(wider)), ticks=horizon//10,
                  loc_profile=options["--speed-profile"], route=Path(options["--route"]).read_text(),
                  model_sha256=local["model_sha256"], fault=learned_fault)
    cut = int(os.environ.get("STRATADRIVE_M12_CUT_AFTER", "0"))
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
                print(f"Injected control disconnect before frame {frame}, previous completed barriers {count}",
                      file=sys.stderr, flush=True)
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
