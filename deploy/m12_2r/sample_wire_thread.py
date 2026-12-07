"""Sample the opt-in Host wire writer by its run-specific argument and Linux TID."""
import argparse
import csv
import os
from pathlib import Path
import sys
import time


def find_writer(run):
    prefix = os.fsencode(run/'trial/native')
    for cmd in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            if prefix not in cmd.read_bytes().split(b'\0'):
                continue
            for task in (cmd.parent/'task').glob('[0-9]*'):
                if (task/'comm').read_text().strip() == 'm12-wire-write':
                    return task
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return None


def sample(run, timeout):
    deadline = time.monotonic() + timeout
    thread = find_writer(run)
    while thread is None:
        if time.monotonic() >= deadline:
            raise TimeoutError('Host wire writer not found')
        time.sleep(.1)
        thread = find_writer(run)
    out = csv.writer(sys.stdout)
    out.writerow(('ns','tid','state','wchan','run_ns','runqueue_ns','slices','cpu','block_ticks','minor','major'))
    while time.monotonic() < deadline:
        try:
            stat = (thread/'stat').read_text().rsplit(')',1)[1].split()
            wchan = (thread/'wchan').read_text().strip()
            schedule = (thread/'schedstat').read_text().split()
        except (FileNotFoundError, ProcessLookupError):
            return
        out.writerow((time.monotonic_ns(),thread.name,stat[0],wchan,*schedule,stat[36],stat[39],stat[7],stat[9]))
        time.sleep(.015)
    raise TimeoutError('Host wire writer still running')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path)
    p.add_argument('--timeout', type=float, default=150)
    args = p.parse_args()
    sample(args.run.resolve(),args.timeout)
