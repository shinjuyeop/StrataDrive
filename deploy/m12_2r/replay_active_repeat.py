"""Trace unused Controller roots against adjacent original allocation decisions.

A historical opportunity is not a prediction of a new grant, delivery or
physical admission. The replay never advances the observed controller.
"""
import argparse
from bisect import bisect_left
from collections import Counter
import json
from pathlib import Path

from audit_active_dispatch import allocation_path, can_defer_repeat, central_requests
from audit_active_plan import milliseconds
from audit_integrated import require
from controller_releases import period_ns
from timing_contract import MS


def compare(roots, batches):
    times = [b["command_ns"] for b, ready in batches]
    require(all(t < u for t, u in zip(times, times[1:])), "out of order command batches")
    used = {b["root_ns"] for b, ready in batches}
    require(used <= roots.keys(), "unknown parent")
    missing = sorted(roots.keys() - used)
    after, before, replaced, repeat, opportunities = [], [], 0, 0, []
    for stamp in missing:
        i = bisect_left(times, stamp)
        if not 0 < i < len(times):
            continue
        before.append(times[i] - stamp)
        after.append(stamp - times[i-1])
        successor = batches[i][0]["root_ns"]
        replaced += successor > stamp
        if i < 2:
            continue
        prev = batches[i-2][0]
        last, ready = batches[i-1]
        if prev["root_ns"] != last["root_ns"]:
            continue
        repeat += 1
        require(ready["previous_ns"] == prev["command_ns"] and
                ready["held_ns"] == prev["expiry_ns"] and ready["reason"] == 0 and
                ready["root_end_ns"] == roots[prev["root_ns"]]["deadline_ns"] and
                ready["at_ns"] <= last["command_ns"], "prior duplicate identity changed")
        if can_defer_repeat(ready) and ready["controller_ns"] <= stamp <= ready["controller_ns"] + 4_500_000:
            opportunities.append(dict(request_ns=stamp, repeated=last, ready=ready, next_root_ns=successor))
    return dict(requests=len(roots), missing=len(missing), bracketed=len(after),
                replaced_by_next_batch=replaced, preceded_by_repeat=repeat,
                after_previous_command_ms=milliseconds(after), before_next_command_ms=milliseconds(before),
                matching_deferral_window=len(opportunities), first=next(iter(opportunities), None))


def audit(run):
    require(period_ns(run) == 10*MS, "100 Hz Active only")
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    roots = central_requests(run, binding)
    batches = []
    for batch, changes in allocation_path(run / "nx", Counter()):
        if batch["root_ns"] in roots:
            require(changes and changes[-1]["reason"] == 0, "missing allocation approval")
            batches.append((batch, changes[-1]))
    require(batches, "no Active batches")
    return compare(roots, batches)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(audit(parser.parse_args().run), indent=2))
