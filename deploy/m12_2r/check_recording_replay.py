"""Replay the same closed-session inputs with and without the optional publication CSV."""
import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from audit_integrated import evaluate
from audit_wall import audit as audit_wall
from audit_stability import check_run
from runtime_verdict import recording_state


def compare(source, ticks, plateau, target):
    source = source.resolve()
    with (source/'trial/native-publication.csv').open() as stream:
        eligible = sum(1 for _ in csv.DictReader(stream))
    if not eligible:
        raise ValueError('expected a nonempty Audit publication export')
    expected = evaluate(source)
    legacy = check_run(source, ticks, plateau, target, audit=expected)
    with TemporaryDirectory() as folder:
        view = Path(folder)
        for entry in source.iterdir():
            if entry.name != 'trial':
                (view/entry.name).symlink_to(entry)
        trial = view/'trial'
        trial.mkdir()
        for entry in (source/'trial').iterdir():
            if entry.name not in ('native-publication.csv', 'native-recording.json'):
                (trial/entry.name).symlink_to(entry)
        summary = dict(profile='runtime', publication_eligible=eligible, publication_formatted=0,
                       publication_omitted=eligible, publication_highwater=0, writer_failed=False)
        (trial/'native-recording.json').write_text(json.dumps(summary))
        recording_state(trial, 'runtime')
        observed = evaluate(view)
        after = check_run(view, ticks, plateau, target, audit=observed)
        if observed != expected or after != legacy:
            raise ValueError('changed packet, physics, clock, settlement, guard or joint outcome')
        # Each negative uses a private trace; all original artifacts stay read-only.
        trace = trial/'trace.jsonl'
        trace.unlink()
        with (source/'trial/trace.jsonl').open() as stream:
            first, second, third = (next(stream) for _ in range(3))
        rejected = {}
        for name, lines in (('missing', [first, third]), ('duplicate', [first, first]),
                            ('reordered', [second, first])):
            trace.write_text(''.join(lines))
            try:
                audit_wall(trial)
            except ValueError as exc:
                if str(exc) != 'missing/out-of-order physical frame':
                    raise
                rejected[name] = str(exc)
            else:
                raise ValueError('invalid required receipt sequence accepted: '+name)
    return dict(run=source.name, publication_rows_withheld=eligible, frames=expected['physics']['frames'],
                verified_source_recoveries=expected['verified_source_recoveries'],
                original_packets=expected['original_packet_comparison'], protected=expected['host_brake_frames'],
                journal=expected['physics']['journal'], legacy_joint=legacy['passed'], identical=True, rejected=rejected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--ticks', type=int, required=True)
    parser.add_argument('--plateau-ms', type=int, required=True)
    parser.add_argument('--target-mps', type=float, default=.5)
    args = parser.parse_args()
    print(json.dumps(compare(args.run, args.ticks, args.plateau_ms, args.target_mps), indent=2))
