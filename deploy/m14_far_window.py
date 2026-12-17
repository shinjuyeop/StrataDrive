"""Audit original 60 km/h exposures and first box overlaps after the scripted trigger."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path

from audit_m11_metric_world import iou
from deploy.m14_camera_sequence import VETO_CASES
from deploy.m14_foveated import PROFILES, compare
from deploy.m14_sampling import WIDTH, HEIGHT


def first(rows, view, labels):
    origin = rows[0]['veto_exposure_ns']
    hits = []
    for row in rows:
        boxes = row[view] if view == 'reference' else row[view]['detections']
        hits.append(any(b['class_id'] in labels and iou(b['box'], row['box']) >= .30 for b in boxes))
    head = next((r for r, hit in zip(rows, hits) if hit), None)
    return dict(matches=sum(hits),
                beyond_102m=sum(hit and r['range_m'] >= 102 for r, hit in zip(rows, hits)),
                first_frame=head['frame'] if head else None,
                first_range_m=round(head['range_m'], 3) if head else None,
                barrier_after_trigger_ms=round((head['barrier_ns']-origin)/1e6, 3) if head else None,
                sequence=''.join('1' if hit else '0' for hit in hits))


def audit(folder, output, sampling):
    manifest = folder / 'manifest.json'
    compare(manifest, output, scales=PROFILES[sampling])
    records = json.loads(output.read_bytes())['rows']
    cases = {}
    seen = set()
    for case in sorted(VETO_CASES):
        rows = [r for r in records if r['case'] == case]
        if len(rows) != 30:
            raise ValueError('missing trigger window')
        for r in rows:
            name = r['file']
            if Path(name).name != name or r['sha256'] in seen:
                raise ValueError('invalid frame')
            with gzip.open(folder/name, 'rb') as stream:
                raw = stream.read(WIDTH*HEIGHT*4+1)
            if len(raw) != WIDTH*HEIGHT*4 or hashlib.sha256(raw).hexdigest() != r['sha256']:
                raise ValueError('unverified original')
            seen.add(r['sha256'])
        cases[case] = dict(
            next_barrier_ms=round((rows[1]['barrier_ns']-rows[0]['veto_exposure_ns'])/1e6, 3),
            first_frame=rows[0]['frame'], first_m=round(rows[0]['range_m'], 3),
            beyond_102m=sum(r['range_m'] >= 102 for r in rows),
            views={view: dict(car=first(rows, view, {2}), vehicle=first(rows, view, {2, 5, 7}))
                   for view in ('reference', sampling)})
    return dict(verified=len(seen), manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
                output_sha256=hashlib.sha256(output.read_bytes()).hexdigest(), cases=cases)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--sampling', choices=('quarter', 'square'), required=True)
    args = parser.parse_args()
    print(json.dumps(audit(**vars(args)), indent=2, allow_nan=False))
