"""Measure clock offset intervals independently of the video/control TCP lanes."""
import argparse
import json
from pathlib import Path
import time

from replay import connect
from vision import sample_clock
from wire import Session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("port", type=int)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--period", type=float, default=1)
    args = parser.parse_args()
    if not (1 <= args.count <= 3600 and 0 <= args.period < 4):
        parser.error("clock probe duration or interval")
    with connect(args.port) as conn, args.output.open("x") as output:
        lane = Session(conn, args.run, "clock", timeout_s=5)
        for i in range(args.count):
            if i:
                time.sleep(args.period)
            row, = sample_clock(lane, 1)
            output.write(json.dumps(row, separators=(",", ":"))+"\n")
            output.flush()


if __name__ == "__main__":
    main()
