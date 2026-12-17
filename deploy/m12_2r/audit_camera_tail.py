"""Compare physical camera releases, engine readiness and delivered pairs on one Host clock."""
import argparse
import json
from pathlib import Path

from audit_render_release import render_events
from audit_wall import require


def reconcile(first, last, period, received, events):
    require(0 < first <= last and period > 0 and received, 'no physical camera window')
    phase = received[0] % period
    scheduled = range(first + (phase-first) % period, last+1, period)
    require(received == sorted(set(received)) and all(f in scheduled for f in received),
            'unordered or unscheduled pairs')
    timings = {}
    for event in events:
        kind = event['phase']
        if kind not in ('rgb', 'depth') or not first <= event['frame'] <= last:
            continue
        frame = event['frame']
        require(frame in scheduled and (frame, kind) not in timings, 'unexpected camera marker')
        require(event['begin_ns'] <= event['submitted_ns'] <= event['end_ns'], 'invalid Host clock')
        timings[frame, kind] = event
    paired = set(received)
    missing = []
    for frame in scheduled:
        if frame in paired:
            continue
        entry = dict(frame=frame, after_last_pair=frame > received[-1])
        for kind in ('rgb', 'depth'):
            event = timings.get((frame, kind))
            entry[kind] = (dict(capture_to_ready_ns=event['end_ns']-event['begin_ns'],
                                submit_to_ready_ns=event['end_ns']-event['submitted_ns'])
                           if event else None)
        missing.append(entry)
    return dict(scheduled=len(scheduled), paired=len(received), markers=len(timings),
                missing_pairs=missing)


def audit(run):
    trial = run/'trial'
    result = json.loads((trial/'result.json').read_bytes())
    sensors = json.loads((trial/'sensors.json').read_bytes())
    identity = sensors['identity']
    require(identity['run'] == result['binding']['run'] and
            int(identity['ego']) == int(result['binding']['actor']) and
            int(identity['session']) == int(result['binding']['session']) and
            sensors['config']['frames'] == 'run', 'invalid camera binding')
    received = []
    with (trial/'shadow-pairs.jsonl').open() as stream:
        for pair in map(json.loads, stream):
            require(all(pair[k] == v for k, v in identity.items()), 'mixed camera exposures')
            received.append(pair['frame'])
    bound = int(result['binding']['frame'])
    report = reconcile(bound+1, bound+result['completed_physics'], sensors['config']['period_frames'],
                       received, render_events(run/'runtime/server.log'))
    delivery = json.loads((run/'shadow-delivery.json').read_bytes())
    require(report['scheduled'] == delivery['scheduled_over_run'] and
            report['paired'] == delivery['matched_physical'] == sensors['counts']['paired'],
            'delivery totals differ')
    return dict(run=identity['run'], counts=sensors['counts'], unmatched=sensors['unmatched'],
                delivery_complete=delivery['complete'], **report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    print(json.dumps(audit(parser.parse_args().run), indent=2))
