"""Check the two independent wire captures against the active four-stamp envelope."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

from audit_integrated import records
from bounded_clock import Bridge, ClockError


def replay(run):
    trial = run/'trial'
    binding = json.loads((trial/'result.json').read_text())['binding']
    clock = Bridge()
    with (trial/'native-clock.csv').open() as stream:
        for row in csv.DictReader(stream):
            clock.observe(*(int(row[k]) for k in ('a1','b2','b3','a4')))
    peer = {key: (stamp, sha256(raw).digest()) for key, stamp, raw in
            records(run/'nx/carla-wire.bin', binding)}
    totals = [0, 0]
    outside = 0
    mismatch = []
    minimum = [None, None]
    for key, host, raw in records(trial/'native-wire.bin', binding):
        other = peer.pop(key, None)
        if other is None:
            if key[0] == 4:
                raise ValueError('received unpaired NX output')
            continue
        nx, digest = other
        if sha256(raw).digest() != digest:
            raise ValueError('mismatched wire pair')
        try:
            low, high = clock.bounds(host)
        except ClockError:
            outside += 1
            continue
        direction = key[0]-3
        gap = nx-low if direction == 0 else high-nx
        totals[direction] += 1
        if minimum[direction] is None or minimum[direction] > gap:
            minimum[direction] = gap
        if gap < 0:
            mismatch.append((key, host, nx, low, high))
    if any(key[0] == 3 for key in peer):
        raise ValueError('received unpaired Host observation')
    return dict(run=run.name, host_to_nx=totals[0], nx_to_host=totals[1],
                min_slack_ns=minimum, outside_qualified_time=outside, violations=len(mismatch),
                first_violation=mismatch[:1])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path, nargs='+')
    print(json.dumps([replay(folder) for folder in p.parse_args().run], indent=2))
