"""Negative dispatch tests against native S01 replay outputs, without live CAN or CARLA."""
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import random
import sys
from threading import Lock
from time import monotonic_ns


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_replay(path, live):
    results = json.loads(path.read_text())['results']
    normal = mutations = 0
    for answer in results:
        if not answer.get('active_stop'):
            require('stop_reference' not in answer, 'stop payload without stop')
            continue
        slot = answer['release_ns']
        data = answer['classical_audit']
        ref = live.terminal_reference(answer, slot, data)
        packet = live.ACTIVE.pack(4, *ref[:11], 0, 0, 0, *ref[11:])
        require(len(packet) == 176, 'unexpected local ABI')
        normal += 1
        for field, index in [('replay_selection', 0), *(('stop_reference', i) for i in (*range(11), 16))]:
            changed = deepcopy(answer)
            changed[field][index] += 1
            try:
                live.terminal_reference(changed, slot, data)
            except ValueError:
                mutations += 1
            else:
                raise ValueError(f'accepted modified {field}[{index}]')
    return len(results), normal, mutations


def check_ack(live):
    # Isolate the nonblocking dispatch critical section from the live receiver.
    sender = live.LivePlanning.__new__(live.LivePlanning)
    sender.dispatch_lock = Lock()
    sender.native_ack = (1, 2, True, 3)
    sent = []

    def offer(body):
        sent.append(body)
        return True

    for ack in (None, (1, 2, False, 3), (1, 2, True, 4)):
        require(not sender.send_reference(ack, monotonic_ns()+100_000_000, b'bad', offer)[0],
                'accepted stale acknowledgement')
    require(not sender.send_reference(sender.native_ack, monotonic_ns(), b'bad', offer)[0] and not sent,
            'expired dispatch reached sender')
    require(sender.send_reference(sender.native_ack, monotonic_ns()+100_000_000, b'ok', offer)[0]
            and sent == [b'ok'], 'valid dispatch failed')


def check_projection():
    from m12_1b_transport import restore_camera_box
    from m14_sampling import project_box

    rng = random.Random(121)
    require(restore_camera_box([0, 0, 960, 576]) == [0, 0, 960, 576], 'field of view')
    for _ in range(5000):
        x, u = sorted(rng.random()*960 for _ in range(2))
        y, v = sorted(rng.random()*576 for _ in range(2))
        box = [x, y, u, v]
        reference = [value*.375 for value in project_box(box, 1.)]
        require(math.dist(reference, restore_camera_box(box)) < 1e-9, 'projection mismatch')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='prepared obstacle or focus tree')
    parser.add_argument('replays', type=Path, nargs='+', help='m14_obstacle_replay.py play results')
    parser.add_argument('--focus', action='store_true')
    args = parser.parse_args()
    sys.path[:0] = [str(args.source / p) for p in ('deploy/m12_2r', 'tests/integration/carla', 'deploy', '.')]
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    import live_planning
    check_ack(live_planning)
    if args.focus:
        check_projection()
    count, stops, failures = map(sum, zip(*(check_replay(p, live_planning) for p in args.replays)))
    require(stops and failures == 13*stops, 'no terminal decision exercised')
    print(json.dumps(dict(results=count, stops=stops, rejected_mutations=failures)))
