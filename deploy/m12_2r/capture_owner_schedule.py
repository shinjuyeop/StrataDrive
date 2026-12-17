"""On the NX, retain a short MONOTONIC trace around a selected owner guard or quiescence."""
import argparse
import json
import os
import re
import signal
import struct
import sys
import time
from contextlib import ExitStack
from pathlib import Path


HEADER = struct.Struct('<QQQQIIQQ')
# Sent over stdin to the NX. Accept only the two native_execution_watch.hpp
# mappings, which share the same header and 10,000 finished/detected pairs.
SHARED_SIZE = HEADER.size + 2 * 10000 * 8
WATCH_SIZES = (SHARED_SIZE, SHARED_SIZE + struct.calcsize('<4Q'))
EVENT = re.compile(r'\[(\d+)\]\s+\S+\s+(\d+)\.(\d+):\s+(\w+):')
INSTANCES = Path('/sys/kernel/tracing/instances')


def wait_for_owners(run, deadline, include_plant=False, include_zone_owners=False):
    paths = {'front': ('front-1.signals.runtime.json', 'watch-front.bin'),
             'power': ('rear-1-power.pid.json', 'rear-1-power.watch')}
    if include_plant:
        paths['plant'] = ('plant-1.signals.runtime.json', 'watch-plant.bin')
    if include_zone_owners:
        paths.update({
            'rear': ('rear-1.signals.runtime.json', 'watch-rear.bin'),
            'brake': ('front-1-brake.pid.json', 'front-1-brake.watch'),
            'steering': ('front-1-steering.pid.json', 'front-1-steering.watch'),
            'drive': ('rear-1-drive.pid.json', 'rear-1-drive.watch'),
            'bms': ('rear-1-bms.pid.json', 'rear-1-bms.watch'),
        })
    while time.monotonic() < deadline:
        owners = {}
        try:
            for role, (name, channel) in paths.items():
                record = json.loads((run/name).read_text())
                if role in ('front', 'rear', 'plant'):
                    # The fixture's full process snapshot is taken after startup.
                    # Its signal worker publishes its TID before the owner starts.
                    status = (Path('/proc') / str(record['tid']) / 'status').read_text()
                    pid = int(re.search(r'^Tgid:\s+(\d+)$', status, re.MULTILINE)[1])
                else:
                    pid = int(record['pid'])
                task = Path('/proc') / str(pid)
                # The fixture's sil-io is on a private tmpfs in the process mount namespace.
                watch = task / 'root' / run.relative_to('/') / 'sil-io' / channel
                if watch.stat().st_size in WATCH_SIZES:
                    owners[role] = (pid, watch)
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        if len(owners) == len(paths):
            return owners
        time.sleep(.04)
    raise TimeoutError('owner PID and private watch channels')


def read_header(stream):
    generation, enable, stop, quiesced, epoch, fault_epoch, fault, deadline = HEADER.unpack(
        os.pread(stream.fileno(), HEADER.size, 0))
    return dict(generation=generation, enable=enable, stop=stop, quiesced=quiesced, epoch=epoch,
                fault_epoch=fault_epoch, fault=fault, deadline=deadline)


def capture(run, timeout, include_plant=False, include_zone_owners=False, include_monitor_cpu=False):
    deadline = time.monotonic() + timeout
    owners = wait_for_owners(run, deadline, include_plant, include_zone_owners)
    instance = INSTANCES / f'stratadrive-{os.getpid()}'
    cpus = {2, 6}
    if include_plant:
        cpus.add(3)
    if include_zone_owners:
        cpus.update((4, 5, 7))
    if include_monitor_cpu:
        cpus.add(0)
    cpus = tuple(sorted(cpus))
    cpu_filter = ' || '.join(f'CPU == {cpu}' for cpu in cpus)
    wake_filter = ' || '.join(f'target_cpu == {cpu}' for cpu in cpus)
    pid_filter = ' || '.join(f'common_pid == {pid}' for pid, _ in owners.values())
    filters = {'sched/sched_switch': cpu_filter, 'sched/sched_wakeup': wake_filter,
               'irq/irq_handler_entry': cpu_filter, 'irq/irq_handler_exit': cpu_filter,
               'irq/softirq_entry': cpu_filter, 'irq/softirq_exit': cpu_filter,
               'raw_syscalls/sys_enter': pid_filter, 'raw_syscalls/sys_exit': pid_filter}
    before_ns, after_ns = 12_000_000, 6_000_000
    if include_zone_owners or include_monitor_cpu:
        # The integrated run can make many nonblocking I/O calls per turn.
        # Limit syscall tracing to AArch64 futex and clock_nanosleep here.
        if include_monitor_cpu:
            pid_filter = f'CPU == 0 || ({pid_filter})'
        blocked_calls = f'({pid_filter}) && (id == 98 || id == 115)'
        filters['raw_syscalls/sys_enter'] = blocked_calls
        filters['raw_syscalls/sys_exit'] = blocked_calls
        filters['power/cpu_idle'] = cpu_filter
        before_ns, after_ns = 20_000_000, 20_000_000
    with ExitStack() as stack:
        channels = {role: stack.enter_context(path.open('rb')) for role, (_, path) in owners.items()}
        instance.mkdir()
        stack.callback(instance.rmdir)
        on = instance/'tracing_on'
        on.write_text('0')
        stack.callback(on.write_text, '0')
        (instance/'trace_clock').write_text('mono')
        (instance/'buffer_size_kb').write_text('2048')
        for name, expression in filters.items():
            event = instance/'events'/name
            (event/'filter').write_text(expression)
            (event/'enable').write_text('1')
        start = time.monotonic_ns()
        on.write_text('1')
        while time.monotonic() < deadline:
            state = {role: read_header(stream) for role,stream in channels.items()}
            faults = [s['fault'] for s in state.values() if s['fault']]
            closed = [s['quiesced'] for s in state.values() if s['quiesced']]
            if faults or closed:
                # On clean exit sample before quiescence. On failure include both guard detections.
                anchor = min(faults) if faults else min(closed)-30_000_000
                trigger = 'guard' if faults else 'quiescence'
                break
            time.sleep(.02)
        else:
            raise TimeoutError('guard or owner quiescence')
        time.sleep(after_ns / 1_000_000_000 + .002)
        on.write_text('0')
        end = time.monotonic_ns()
        stats = {d.name: (d/'stats').read_text() for d in sorted((instance/'per_cpu').iterdir())}
        window = [anchor-before_ns, anchor+after_ns]
        rows, ranges = [], {}
        with (instance/'trace').open() as stream:
            for line in stream:
                match = EVENT.search(line)
                if not match:
                    continue
                cpu, seconds, fraction, _ = match.groups()
                t = int(seconds)*1_000_000_000 + int(fraction.ljust(9,'0'))
                bounds = ranges.setdefault(int(cpu), [t,t])
                bounds[1] = t
                if window[0] <= t <= window[1]:
                    rows.append(line.rstrip())
        complete = all(cpu in ranges and ranges[cpu][0] <= window[0] and ranges[cpu][1] >= window[1]
                       for cpu in cpus)
        return dict(run=run.name, target_cpus=cpus, clock='mono', trigger=trigger, anchor_ns=anchor, window_ns=window,
                    started_ns=start, stopped_ns=end, filters=filters, states=state, covering_target_cpus=complete,
                    tids={role: pid for role,(pid,_) in owners.items()}, retained_ranges=ranges, stats=stats, events=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--timeout', type=float, default=170)
    parser.add_argument('--plant', action='store_true', help='also trace the NX Plant owner on CPU 3')
    parser.add_argument('--zone-owners', action='store_true', help='also trace Rear, Brake, Steering, Drive and BMS')
    parser.add_argument('--monitor-cpu', action='store_true', help='also trace the watchdog threads on CPU 0')
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    report = capture(args.run.resolve(), args.timeout, args.plant, args.zone_owners, args.monitor_cpu)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report['covering_target_cpus'] else 1)
