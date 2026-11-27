"""Read Linux interrupt counters at the boundaries of a profiled Host case."""
from pathlib import Path
import time


def sample_gpu_irq():
    begin = time.monotonic_ns()
    devices = {}
    try:
        header, *rows = Path("/proc/interrupts").read_text().splitlines()
        cpus = [int(column.removeprefix("CPU")) for column in header.split()]
        for row in rows:
            fields = row.split()
            if fields and fields[-1] == "nvidia":
                irq = str(int(fields[0].rstrip(":")))
                counts = list(map(int, fields[1 : 1 + len(cpus)]))
                mask = Path("/proc/irq", irq, "effective_affinity_list").read_text().strip()
                devices[irq] = dict(effective_affinity=mask, counts=dict(zip(cpus, counts)))
        return dict(begin_ns=begin, end_ns=time.monotonic_ns(), devices=devices)
    except (OSError, ValueError) as error:
        return dict(begin_ns=begin, end_ns=time.monotonic_ns(), error=str(error), devices={})
