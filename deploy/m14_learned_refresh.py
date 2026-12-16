"""Count Learned refresh opportunities on the recorded 10 ms decision grid.

These are input and scheduler statistics. They do not replace the Active,
physical interval, timing, or operating-end audits.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

SLOT_NS = 10_000_000


def measure(path):
    counts = Counter()
    duplicates = []
    previous = reference = None
    inference = []
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for line in stream:
            digest.update(line)
            row = json.loads(line)
            slot = row['slot']
            if previous and slot != previous['slot'] + SLOT_NS:
                raise ValueError('not a continuous 10 ms grid')
            counts['slots'] += 1
            if row.get('inference_wall_ns'):
                counts['inferences'] += 1
                inference.append(row['inference_wall_ns'])
            if row.get('empty_phase'):
                counts['empty'] += 1
            if row.get('history_only'):
                counts['sample'] += 1
            request = row.get('controller_request')
            # Reference fields are the exported pose, plan, model, and scene
            # identities from m11_classical_replay. Use the last offered plan,
            # not a newer candidate still waiting for export.
            if (reference and reference[7] and row['scene'] and row['pose'] and
                    row['scene'][3] == reference[8] and request and row.get('classical_ready')):
                age = slot - reference[3]
                reserve = min(reference[4], request[-1]) - row['classical_ready']
                same_pose = row['pose'] == previous['pose']
                if (age == 2 * SLOT_NS and reference[4] < row['scene_expiry'] and
                        not same_pose and not row['classical_reason'] and request[1] == reference[7]
                        and 2 * SLOT_NS < reserve <= 4 * SLOT_NS):
                    counts['second_short'] += 1
                    counts['second_short_history' if row.get('history_only') else 'second_short_decision'] += 1
                if same_pose and row['classical_reason'] == 2:
                    duplicates.append(dict(seq=row['learned_sequence'], frame=row['pose'][2],
                                           after_release_ns=age, remaining_ns=reserve,
                                           controller=request[:2], plan=reference[6:8],
                                           empty=bool(row.get('empty_phase')), selected=row.get('supervisor')))
            if row.get('active_reference') and row['active_offered']:
                reference = row['active_reference']
            previous = row
    if not inference:
        raise ValueError('no Learned inference')
    return dict(counts=counts, attempts_per_100_slots=100 * len(inference) / counts['slots'],
                compute_p95_ms=sorted(inference)[math.ceil(.95 * len(inference)) - 1] / 1e6,
                duplicates=duplicates, sha256=digest.hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    print(json.dumps(measure(parser.parse_args().run / 'nx/live-plan.jsonl'), indent=2, allow_nan=False))
