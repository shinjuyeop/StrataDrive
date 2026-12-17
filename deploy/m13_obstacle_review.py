"""Recheck 4302 functional SIL on the physical time series, with no model changes."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import mean


def require(ok, why):
    if not ok:
        raise ValueError(why)


def compare(series, begin, end):
    rows = [r for r in series if begin <= r['t'] < end]
    require(len(rows) >= 299 and all((r['normal'] or r is series[-1]) and r['gap'] is not None and
            r['selected_speed'] is not None and r['target_speed'] is not None for r in rows),
            'incomplete following window')
    gaps = sorted(r['gap'] for r in rows)
    # The published score includes the terminal snapshot. It carries no
    # further normal actuation and cannot establish a new control decision.
    normal = [r for r in rows if r['normal']]
    return dict(samples=len(rows), normal_samples=len(normal), gap_p95_m=gaps[math.ceil(.95*len(rows))-1],
                ego_mps=mean(r['speed'] for r in rows), lead_mps=mean(r['target_speed'] for r in rows),
                selected_mps=mean(r['selected_speed'] for r in normal),
                selected_vs_lead_mae=mean(abs(r['selected_speed']-r['target_speed']) for r in normal),
                ego_vs_selected_mae=mean(abs(r['speed']-r['selected_speed']) for r in normal),
                ego_vs_lead_mae=mean(abs(r['speed']-r['target_speed']) for r in rows))


def review(run, case):
    hashes = {}

    def read(name):
        raw = (run/name).read_bytes()
        hashes[name] = hashlib.sha256(raw).hexdigest()
        return raw

    audit = json.loads(read('planning-audit.json'))
    require(audit == json.loads(read('audit-arm64/results.json')) and audit['case'] == case,
            'planning audit mismatch')
    require(json.loads(read('exits.json')) == dict(carla=0, host_plant=0, nx=0, evidence=0),
            'incomplete evidence')
    rows = list(map(json.loads, read('audit-arm64/evaluation-only.jsonl').splitlines()))
    require(len(rows) == audit['frames'] and all(b['frame'] == a['frame']+1 and
            abs(b['ns']-a['ns']-10_000_000) <= 1 and
            abs((b['ns']-rows[0]['ns'])/1e9-b['t']) < 1e-8 for a, b in zip(rows, rows[1:])),
            'physics discontinuity')
    gap = min(r['gap'] for r in rows if r['gap'] is not None)
    require(gap == audit['minimum_gap_m'] and not any(r['protection'] for r in rows)
            and audit['protection_intervals'] == 0, 'gap or protection mismatch')
    result = dict(simulation_s=rows[-1]['t'], minimum_gap_m=gap, original_pass=audit['passed'],
                  sha256=hashes)
    if case == 'f04-30':
        early, late = (compare(rows, t, t+3) for t in (18, 27))
        require(early['gap_p95_m'] == audit['plateau_gap_p95_m'] and
                math.isclose(late['ego_vs_lead_mae'], audit['lead_deceleration']['speed_mae_mps']),
                'following metrics changed')
        result.update(steady=early, deceleration=late)
        return result
    intent = audit['first_stop_plan_ns']
    proof = audit['first_causal_brake']
    brake, = (r for r in rows if r['frame'] == proof['frame'])
    stop = next(r for r in rows if r['ns'] >= intent and abs(r['speed']) <= .05)
    delay = (brake['ns']-intent)/1e6
    elapsed = (stop['ns']-intent)/1e9
    require(brake['ns'] == proof['applied_ns'] and brake['pressure_pa'] == proof['value'] > 0
            and delay == audit['brake_response_ms'] and math.isclose(elapsed, audit['stop_response_s'])
            and 0 < delay <= 230 and audit['passed'], 'unverified response')
    require(audit['stop_ack'] and audit['bms_off'] and audit['final_hold'] and
            all(abs(r['speed']) <= .05 for r in rows[-100:]), 'missing final hold')
    if case == 'f03-pedestrian':
        require(any((r['target_speed'] or 0) > .1 for r in rows) and
                all(r['target_speed'] is not None and r['target_speed'] < .05 for r in rows[-100:]),
                'unverified crossing')
    result.update(brake_frame=brake['frame'], brake_ms=delay, stop_s=elapsed)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    root = parser.parse_args().root
    cases = {'car': 'f03-car', 'pedestrian': 'f03-pedestrian', 'follow-retry': 'f04-30'}
    print(json.dumps({k: review(root/('functional-4302-'+k), v) for k, v in cases.items()},
                     indent=2, allow_nan=False))
