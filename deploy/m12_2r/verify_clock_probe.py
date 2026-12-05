"""Compare the independent C++ estimator's decisions and integer bounds with Python."""
import argparse
import csv
import json
from pathlib import Path
import subprocess

from bounded_clock import Bridge, ClockError


def verify(binary, path):
    with path.open() as f:
        rows = [tuple(int(r[k]) for k in ('a1','b2','b3','a4')) for r in csv.DictReader(f)]
    native = subprocess.run([str(binary)], input=''.join('%d %d %d %d\n'%r for r in rows),
                            text=True, capture_output=True, check=True)
    output = native.stdout.splitlines()
    oracle = Bridge()
    checked = 0
    failure = None
    for row, line in zip(rows, output):
        decision, count, *bounds = map(int,line.split())
        checked += 1
        try:
            update = oracle.observe(*row)
        except ClockError as exc:
            if decision < 2 or count != len(oracle.history) or bounds:
                raise ValueError(f'native closure differs at {checked}') from exc
            failure = str(exc)
            break
        if (decision != int(update) or count != len(oracle.history) or
                list(oracle.bounds(row[3]) if count else ()) != bounds):
            raise ValueError(f'native projection differs at {checked}')
    if len(output)!=checked or (failure is None and checked!=len(rows)):
        raise ValueError('native replay ended unexpectedly')
    return dict(path=str(path), checked=checked, generations=len(oracle.history), closure=failure)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('binary',type=Path)
    p.add_argument('sources',type=Path,nargs='+')
    a = p.parse_args()
    print(json.dumps([verify(a.binary,s) for s in a.sources],indent=2))
