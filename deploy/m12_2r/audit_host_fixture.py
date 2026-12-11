"""Reconstruct the established fixture audit from verified NX originals on the Host."""
import argparse
import csv
import json
from pathlib import Path
import struct
import sys

from evidence_stream import AFTER_CLOSE, WATCH_INPUT

COLUMNS = 'owner,slot,release,deadline,start,end,cpu,detected,requested'.split(',')
JOB = struct.Struct('<9Q')
INDEX = struct.Struct('<2Q')
PERIOD = 2_000_000
DEADLINE = 4_000_000


def rolling_rows(raw, index, count, role, origin, quiesced, fault_deadline, fault_stamp):
    """Decode the LP64 NX writer, preserving its slot, release and original timestamps."""
    if raw.stat().st_size != count * JOB.size or index.stat().st_size != count * INDEX.size:
        raise ValueError(f'Watchdog evidence extent differs: {raw.name}')
    with raw.open('rb') as jobs, index.open('rb') as offsets:
        def completed():
            for position in range(count):
                if INDEX.unpack(offsets.read(INDEX.size)) != (position * JOB.size, JOB.size):
                    raise ValueError(f'Watchdog evidence index differs: {raw.name}')
                yield JOB.unpack(jobs.read(JOB.size))

        pending = iter(completed())
        row = next(pending, None)
        for slot, release in enumerate(range(origin, quiesced, PERIOD)):
            deadline = release + DEADLINE
            if row is not None and row[1] == slot:
                owner, _, requested_release, due, start, end, cpu, _, requested = row
                if (owner, requested_release, due) != (role, release, deadline):
                    raise ValueError(f'Watchdog source identity differs: {raw.name} slot {slot}')
                row = next(pending, None)
            else:
                start = end = cpu = requested = 0
            yield role, slot, release, deadline, start, end, cpu, fault_stamp if deadline == fault_deadline else 0, requested
        if row is not None:
            raise ValueError(f'Watchdog contains extra or out-of-order rows: {raw.name}')


def export_watches(folder, sizes):
    for path in sorted(folder.glob('*.watch.json')):
        metadata = json.loads(path.read_text())
        raw = metadata['raw']
        name = raw['file']
        if not name.endswith(f'-{metadata["origin"]}') or not (
                AFTER_CLOSE.fullmatch(name + '.owner') or WATCH_INPUT.fullmatch(name + '.owner')):
            raise ValueError(f'Invalid Watchdog evidence name: {path.name}')
        start = metadata['origin'] + 100_000_000
        stop = min(metadata['stop'], metadata['quiesced'])
        temp = path.with_suffix('.csv.tmp')
        try:
            with temp.open('x', newline='') as stream:
                writer = csv.writer(stream, lineterminator='\n')
                writer.writerow(COLUMNS)
                for suffix, role in (('owner', raw['role']), ('monitor', 9)):
                    log = folder / f'{name}.{suffix}'
                    index = folder / f'{name}.{suffix}.idx'
                    count = raw[f'{suffix}_rows']
                    if count < 0 or any(sizes.get(file.name, 0) != file.stat().st_size for file in (log, index)):
                        raise ValueError(f'Watchdog evidence lacks a verified extent: {log.name}')
                    writer.writerows(rolling_rows(log, index, count, role, start, stop,
                                                 metadata['fault_deadline'], metadata['fault_ns']))
            temp.replace(path.with_suffix('.csv'))
        finally:
            temp.unlink(missing_ok=True)


def audit(run):
    # Load the same oracles used by the NX fixture. No live fixture is started.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests/integration/someip'))
    from front_run import AUDIT_SETTINGS, finish_audits

    folder = run / 'nx'
    capture = json.loads((folder / 'fixture-exit.json').read_text())
    if capture['version'] != 1 or set(capture['settings']) - set(AUDIT_SETTINGS):
        raise ValueError('Unknown NX fixture audit contract')
    export_watches(folder, json.loads((run / 'evidence-storage.json').read_text())['sizes'])
    result = capture['result']
    finish_audits(folder, result, capture['settings'])
    with (folder / 'result.json').open('x') as result_file:
        json.dump(result, result_file, indent=2)
        result_file.write('\n')
    return 0 if result['pass'] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    args = parser.parse_args()
    try:
        return audit(args.run)
    except (OSError, KeyError, TypeError, ValueError, struct.error) as error:
        print(f'Host fixture audit incomplete: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
