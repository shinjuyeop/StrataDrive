"""Log raw tegrastats with NX monotonic read time while the specified child runs."""

import argparse
import json
from pathlib import Path
import subprocess
import threading
import time


def run(output, command):
    with (
        output.open("x", buffering=1) as stream,
        subprocess.Popen(
            ["tegrastats", "--interval", "500"], stdout=subprocess.PIPE, text=True
        ) as sampler,
    ):

        def record():
            for line in sampler.stdout:
                stream.write(
                    json.dumps(dict(ns=time.monotonic_ns(), raw=line.rstrip())) + "\n"
                )

        worker = threading.Thread(target=record)
        worker.start()
        try:
            return subprocess.run(command).returncode
        finally:
            sampler.terminate()
            sampler.wait(timeout=5)
            worker.join()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("command", nargs=argparse.REMAINDER)
    args = cli.parse_args()
    if not args.command:
        cli.error("missing command")
    raise SystemExit(run(args.output, args.command))
