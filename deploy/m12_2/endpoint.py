"""Launch one isolated session of the M12-2 camera/clock endpoints on Orin NX."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import socket

from vision import VisionWorker, serve_clock
from wire import Session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane", choices=("vision", "clock"))
    parser.add_argument("run")
    parser.add_argument("port", type=int)
    parser.add_argument("count", type=int)
    parser.add_argument("output", type=Path)
    for name in ("model", "manifest", "resize", "codec"):
        parser.add_argument(f"--{name}", type=Path)
    args = parser.parse_args()
    if not 1 <= args.count <= 10_000:
        parser.error("count must bound the duration")
    with ExitStack() as stack:
        if args.lane == "vision":
            if not all((args.model, args.manifest, args.resize, args.codec)):
                parser.error("vision requires the reference and native libraries")
            worker = VisionWorker(args.model, args.manifest, args.resize)
            stack.callback(worker.close)
        evidence = stack.enter_context(args.output.open("x"))
        listener = stack.enter_context(socket.create_server(("127.0.0.1", args.port), backlog=1))
        listener.settimeout(15)
        print("ready", flush=True)
        connection, _ = listener.accept()
        stack.enter_context(connection)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        channel = Session(connection, args.run, args.lane, timeout_s=5)
        if args.lane == "vision":
            worker.serve(channel, args.codec, evidence, args.count)
        else:
            serve_clock(channel, args.count)


if __name__ == "__main__":
    main()
