"""Collect original Host/NX monotonic four-stamp exchanges over the existing SSH alias."""
import argparse
import csv
import json
import resource
import shlex
import subprocess
import time
from pathlib import Path


REMOTE = """import sys,time
for line in sys.stdin:
    receive = time.monotonic_ns()
    raw = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
    print(line.strip(), receive, raw, time.monotonic_ns(), flush=True)
"""


def observe(output, seconds, period_ms):
    start = time.monotonic_ns()
    deadline = start + int(seconds * 1e9)
    period = period_ms * 1_000_000
    with output.open("x") as csvfile, subprocess.Popen(
            ["ssh", "-T", "-o", "BatchMode=yes", "orin", "python3 -u -c " + shlex.quote(REMOTE)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as peer:
        writer = csv.writer(csvfile)
        writer.writerow(("a1", "b2", "b3", "a4", "host_raw_before_a1", "nx_raw_between_b2_b3"))
        target = start
        while True:
            raw = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
            a = time.monotonic_ns()
            print(a, file=peer.stdin, flush=True)
            line = peer.stdout.readline()
            d = time.monotonic_ns()
            echo, b, nx_raw, c = map(int, line.split())
            if echo != a or c < b or d < a or c-b > d-a:
                raise ValueError("invalid timestamp exchange")
            writer.writerow((a, b, c, d, raw, nx_raw))
            csvfile.flush()
            if d >= deadline:
                break
            target += period
            if target < d:
                target += ((d-target)//period+1)*period
            time.sleep(max(0, (target-time.monotonic_ns())/1e9))
        peer.stdin.close()
        if peer.wait() != 0:
            raise RuntimeError("peer clock sampler failed")
    usage = resource.getrusage(resource.RUSAGE_SELF)
    print(json.dumps(dict(elapsed_s=(d-start)/1e9, user_s=usage.ru_utime,
                          system_s=usage.ru_stime, max_rss_kib=usage.ru_maxrss)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=330)
    parser.add_argument("--period-ms", type=int, default=250)
    args = parser.parse_args()
    if args.seconds < 1 or args.period_ms < 1:
        parser.error("positive duration and interval required")
    observe(args.output, args.seconds, args.period_ms)
