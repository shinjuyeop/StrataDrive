"""Decompose distributed functional SIL exchanges on original, matched control frames."""
import argparse
import csv
from collections import defaultdict
import hashlib
import json
from pathlib import Path

from audit_m14_timing import MS, check, summary
from evidence_io import json_rows, read_json
from m7_1p_bridge import DOMAIN


def elapsed(row, remote):
    native = row['native']
    check((remote['frame'], remote['source_ns'], remote['clock'], remote['application']) ==
          (row['frame'], native['now_ns'], DOMAIN, 42), 'control ledger identity')
    proposed = native.get('next_frame') == row['frame']+1
    check(remote['authority'] == ('native-proof-only' if proposed else 'none'), 'control ledger authority')
    begin, end = row['wall_control_begin_ns'], row['wall_control_end_ns']
    inside = remote['target_native_ns']
    check(all(type(v) is int for v in (begin, end, inside)) and 0 < inside <= end-begin and
          row['wall_native_begin_ns'] <= begin < end <= row['wall_native_end_ns'], 'exchange duration')
    # Only durations on the same clocks are subtracted from timestamps.
    # The residual includes serialization and both IPC paths as well as the network.
    return dict(exchange=end-begin, orin=inside, outside=end-begin-inside)


def joined(rows, controls, ticks):
    controls = iter(controls)
    previous = None
    count = 0
    for row in rows:
        control = next(controls, None)
        check(row['index'] == count and (previous is None or row['frame'] == previous+1)
              and control and 'target_native_ns' in control, 'control ledger coverage')
        yield row, elapsed(row, control)
        previous = row['frame']
        count += 1
    check(count == ticks+1 and next(controls, None) == {'native_exit': 0} and next(controls, None) is None,
          'incomplete control ledger')


def with_waits(pairs, waits, plant):
    """The initial frame publishes a boundary but consumes no completed interval."""
    waits, plant = iter(waits), iter(plant)
    for row, values in pairs:
        if row['index']:
            observed, owner = next(waits, None), next(plant, None)
            check(observed and owner and set(observed) == {
                'frame', 'batch_ns', 'revisions', 'revise_ns', 'seal_ns'}, 'plant wait coverage')
            check(all(v and v.isascii() and v.isdigit() for v in observed.values()), 'plant wait field')
            check(int(observed['frame']) == row['frame'] == int(owner['frame']) and
                  int(observed['revisions']) == int(owner['revisions']), 'plant wait identity')
            batch, revise, seal = (int(observed[k+'_ns']) for k in ('batch', 'revise', 'seal'))
            total = batch + revise + seal
            check(batch and seal and bool(revise) == bool(int(owner['revisions'])) and
                  total <= values['orin'], 'plant wait duration')
            values = dict(values, batch=batch, revise=revise, seal=seal,
                          plant_wait=total, other_orin=values['orin']-total)
        yield row, values
    check(next(waits, None) is None and next(plant, None) is None, 'extra plant intervals')


def evaluate(root):
    trial = root/'trial'
    cfg, audit = read_json(root/'bridge.json'), read_json(root/'audit/results.json')
    case, ticks = cfg['case'], cfg['expected_physical_intervals']
    check((case, ticks) in (('s01-20', 4500), ('s01-40', 8000), ('flat-60', 8000)) and cfg['planner'] == 'classical'
          and audit['case'] == case and audit['passed'], 'expected accepted functional run')
    barriers = {p['barrier_frame'] for p in json_rows(trial/'metric-pairs.jsonl')}
    check(len(barriers) == ticks//10, 'camera ledger')
    ledger = root/'nx/control.jsonl'
    groups = defaultdict(lambda: defaultdict(list))
    last_release = None
    pairs = joined(json_rows(trial/'trace.jsonl'), json_rows(ledger), ticks)
    hashes = {}
    waits, plant = root/'nx/plant-wait-nx.csv', root/'plant-stream.csv'
    if waits.exists():
        hashes = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in (waits, plant)}
        pairs = with_waits(pairs, csv.DictReader(waits.read_text().splitlines()),
                           csv.DictReader(plant.read_text().splitlines()))
    for row, values in pairs:
        native = row['native']
        release = (native.get('speed_control') or {}).get('release_ns')
        fresh = release is not None and release != last_release
        last_release = release
        seq, _, reason = native.get('classical_control', (0, 0, 0))
        receipt = row.get('receipt')
        if (not receipt or not seq or reason or native['speed_terminal']['trigger_ns'] or
                not receipt['original_actual']['admitted_actual']['normal']):
            continue
        group = ('new_request' if fresh else 'held_request') + ('_camera' if row['frame'] in barriers else '')
        for key, value in values.items():
            groups['all'][key].append(value)
            groups[group][key].append(value)
    check(len(groups['all']['exchange']) == audit['authority_audited_intervals'], 'different authority cohort')
    return dict(case=case, control_sha256=hashlib.sha256(ledger.read_bytes()).hexdigest(),
                **(dict(wait_sha256=hashes) if hashes else {}),
                realtime_evaluated=False, groups_ms={name: {
                    key: dict(summary(v), over_10ms=sum(t > 10*MS for t in v))
                    for key, v in columns.items()} for name, columns in groups.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    print(json.dumps(evaluate(parser.parse_args().run), indent=2, allow_nan=False))
