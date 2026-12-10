"""Join NX kernel switches and wakeups to each observed owner on its MONOTONIC clock."""
import argparse
import csv
import json
import re
from pathlib import Path

from capture_owner_schedule import EVENT


def records(capture):
    for line in capture['events']:
        m = EVENT.search(line)
        caller = re.search(r'-(\d+)\s+$', line[:m.start()])
        cpu, seconds, fraction, event = m.groups()
        ns = int(seconds)*1_000_000_000 + int(fraction.ljust(9, '0'))
        yield ns, int(cpu), int(caller[1]), event, line[m.end():]


def longest(rows, key):
    known = [row for row in rows if row.get(key) is not None]
    return max(known, key=lambda row: row[key]) if known else None


def owner_intervals(capture, tid):
    blocked = None
    syscall = None
    intervals = []
    for stamp, cpu, caller, event, payload in records(capture):
        if caller == tid and event == 'sys_enter':
            syscall = int(re.search(r'NR (\d+)', payload)[1])
        elif caller == tid and event == 'sys_exit':
            syscall = None
        elif event == 'sched_wakeup' and blocked and re.search(rf'\bpid={tid}\b', payload):
            if blocked['wake_ns'] is None:
                blocked['wake_ns'] = stamp
        elif event == 'sched_switch':
            if re.search(rf'\bnext_pid={tid}\b', payload) and blocked:
                wake = blocked['wake_ns']
                ready = blocked['out_ns'] if blocked['state'].startswith('R') else wake
                intervals.append(dict(**blocked, in_ns=stamp, duration_us=(stamp-blocked['out_ns'])/1000,
                                      ready_us=(stamp-ready)/1000 if ready is not None else None))
                blocked = None
            if re.search(rf'\bprev_pid={tid}\b', payload):
                blocked = dict(out_ns=stamp, cpu=cpu, state=re.search(r'prev_state=(\S+)',payload)[1],
                               syscall=syscall, wake_ns=None)
    return intervals


def irq_activity(capture):
    pending, totals = {}, {}
    for stamp, cpu, _, event, payload in records(capture):
        if event not in ('irq_handler_entry','irq_handler_exit','softirq_entry','softirq_exit'):
            continue
        source = re.search(r'(?:irq|vec)=(\d+)',payload)[1]
        key = (cpu, event.rsplit('_',1)[0], source)
        if event.endswith('entry'):
            pending[key] = stamp
        elif key in pending:
            elapsed = stamp-pending.pop(key)
            row = totals.setdefault(key,dict(cpu=cpu,kind=key[1],source=int(source),count=0,max_us=0))
            row['count'] += 1
            row['max_us'] = max(row['max_us'], elapsed/1000)
    return sorted(totals.values(),key=lambda r: (r['cpu'], -r['max_us']))


def scheduled_during(capture, cpu, begin, end):
    """Attribute only intervals bounded by two matching context switches."""
    scheduled = {}
    prior = None
    for stamp, event_cpu, _, event, payload in records(capture):
        if event_cpu != cpu or event != 'sched_switch':
            continue
        before = int(re.search(r'\bprev_pid=(\d+)', payload)[1])
        if prior and prior[1] == before:
            overlap = min(stamp, end) - max(prior[0], begin)
            if overlap > 0:
                scheduled[before] = scheduled.get(before, 0) + overlap
        if stamp >= end:
            break
        prior = stamp, int(re.search(r'\bnext_pid=(\d+)', payload)[1])
    return dict(scheduled_ns_by_tid=scheduled, unattributed_ns=end-begin-sum(scheduled.values()))


def audit(run, capture):
    if capture['run'] != run.name or capture['clock'] != 'mono':
        raise ValueError('schedule capture run or clock mismatch')
    result = {}
    # An overwrite before the retained window is expected for this circular trace.
    # A dropped event or commit overrun cannot establish a complete switch interval.
    loss = {}
    for cpu, stats in capture['stats'].items():
        counters = dict(line.split(':', 1) for line in stats.splitlines() if ':' in line)
        loss[cpu] = {key: int(counters[key]) for key in ('dropped events', 'commit overrun')}
    targets = capture.get('target_cpus', (2, 6))
    reported_cpus = {f'cpu{cpu}' for cpu in targets} | {f'cpu{cpu}' for cpu in capture['retained_ranges']}
    complete = (capture['covering_target_cpus'] and reported_cpus <= loss.keys()
                and not any(any(v.values()) for v in loss.values()))
    prefixes = {'front': 'front-1.native', 'power': 'rear-1-power', 'plant': 'plant-1.native',
                'rear': 'rear-1.native', 'brake': 'front-1-brake', 'bms': 'rear-1-bms',
                'steering': 'front-1-steering', 'drive': 'rear-1-drive'}
    for role in capture['tids']:
        prefix = prefixes[role]
        watch = json.loads((run/'nx'/f'{prefix}.watch.json').read_bytes())
        tid = capture['tids'][role]
        if tid != watch['owner']['tid']:
            raise ValueError(f'{role} owner identity mismatch')
        with (run/'nx'/f'{prefix}.wake.csv').open() as stream:
            gaps = [dict((k,int(v)) for k,v in row.items()) for row in csv.DictReader(stream)]
        begin, end = capture['window_ns']
        spans = owner_intervals(capture,tid)
        result[role] = dict(watch_fault_ns=watch['fault_ns'], deadline_ns=watch['fault_deadline'],
                            wake_gap_rows=len(gaps), observed_intervals=len(spans),
                            longest_off_cpu=longest(spans,'duration_us'), longest_ready=longest(spans,'ready_us'),
                            # AArch64 115 is clock_nanosleep, used for the absolute release grid.
                            longest_known_non_sleep=longest([s for s in spans if s['syscall'] not in (None,115)],'duration_us'),
                            overlapping_wake_gaps=[g for g in gaps if g['prior_start']<=end and g['actual']>=begin])
        if complete and watch['fault_deadline']:
            with (run/'nx'/f'{prefix}.watch.csv').open() as stream:
                by_role = {('monitor' if row['owner'] == '9' else 'owner'): {k: int(v) for k, v in row.items()}
                           for row in csv.DictReader(stream) if int(row['deadline']) == watch['fault_deadline']}
            slot = by_role.get('owner')
            if slot is None:
                result[role]['fault_slot_error'] = 'no exported owner row for this deadline'
                continue
            release, deadline = slot['release'], slot['deadline']
            if begin <= release < deadline <= end:
                result[role]['deadline_rows'] = {
                    name: dict(row, within_deadline=release <= row['start'] <= row['end'] <= deadline)
                    for name, row in by_role.items()
                }
                result[role]['fault_slot'] = dict(
                    slot=slot,
                    **scheduled_during(capture, watch['owner']['observed_cpu'], release, deadline))
                monitor_cpu = watch['monitor']['observed_cpu']
                if monitor_cpu in targets:
                    result[role]['monitor_scheduling'] = scheduled_during(capture, monitor_cpu, release, deadline)
                    monitor_spans = owner_intervals(capture, watch['monitor']['tid'])
                    result[role]['monitor_off_cpu'] = [
                        span for span in monitor_spans if span['out_ns'] < deadline and span['in_ns'] > release
                    ]
    return dict(run=run.name, trigger=capture['trigger'], window_ns=capture['window_ns'],
                covering_target_cpus=capture['covering_target_cpus'], owners=result,
                lost_events=loss,
                complete_window=complete,
                irq_intervals=irq_activity(capture))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run',type=Path)
    p.add_argument('capture',type=Path)
    args = p.parse_args()
    print(json.dumps(audit(args.run,json.loads(args.capture.read_bytes())),indent=2))
