"""Chronological model qualification from original Host/NX exchanges."""
import argparse
import csv
import hashlib
import json
import math
import time
from pathlib import Path

from bounded_clock import Bridge, ClockError, LIMIT, SECOND, spread
from clock_acceptance import affine_holdout, audit

MS = 1_000_000


def distribution(values):
    data = sorted(values)
    if not data:
        return None
    return {k: data[round((len(data)-1)*p)] for k, p in
            (("min", 0), ("p50", .5), ("p95", .95), ("p99", .99), ("max", 1))}


def report(rows, start, evaluate):
    """Continue diagnostic predictions after closure; never count as live authority."""
    last = rows[start-1][3]
    closure = None
    longest = rejected = accepted = disjoint = 0
    widths = []
    runtimes = []
    for row in rows[start:]:
        d = row[3]
        if d-last >= SECOND and closure is None:
            closure = (last+SECOND-rows[0][0])/SECOND
        then = time.process_time_ns()
        good, separate, width = evaluate(row)
        runtimes.append(time.process_time_ns()-then)
        if width is not None:
            widths.append(width/MS)
        disjoint += separate
        if good:
            accepted += 1
            last = d
            rejected = 0
        else:
            rejected += 1
            longest = max(longest, d-last)
    return dict(accepted=accepted, tested=len(rows)-start,
                success_pct=100*accepted/(len(rows)-start), disjoint=disjoint,
                longest_since_renewal_at_rejection_s=longest/SECOND,
                first_freshness_expiry_s=closure, predicted_width_ms=distribution(widths),
                cpu_us=distribution(t/1000 for t in runtimes))


def fixed_cal(rows, window, rate):
    origin = window[0][0]
    base = window[0][1]-origin
    def endpoints(row):
        a,b,c,d = row
        return c-d-base-rate*(d-origin), b-a-base-rate*(a-origin)
    intervals = [endpoints(row) for row in window]
    low = max(pair[0] for pair in intervals)-MS
    high = min(pair[1] for pair in intervals)+MS
    def evaluate(row):
        l, u = endpoints(row)
        return low <= l and u <= high, l > high or u < low, high-low
    return evaluate


def rolling_fit(window, row, affine):
    # Offset intercept eliminated using all send/receive inequalities of the
    # previous eight samples only. Keep the full feasible slope range.
    a,b,c,d = row
    low_rate, high_rate = -.0012, .0012
    if affine:
        for _,_,ci,di in window:
            for aj,bj,_,_ in window:
                delta, gap = (ci-di)-(bj-aj), di-aj
                if gap > 0:
                    low_rate = max(low_rate, delta/gap)
                elif gap < 0:
                    high_rate = min(high_rate, delta/gap)
                elif delta > 0:
                    return False, True, None
    else:
        low_rate = high_rate = 0
    if low_rate > high_rate:
        return False, True, None
    # Subtract the large common epoch before operating on small float deltas.
    base = window[0][1]-window[0][0]
    low = max(ci-di-base + math.floor(low_rate*(d-di)) for _,_,ci,di in window)-MS
    high = min(bj-aj-base + math.ceil(high_rate*(d-aj)) for aj,bj,_,_ in window)+MS
    measured_low = c-d-base
    measured_high = b-a-base+math.ceil(high_rate*(d-a))
    return (low <= measured_low <= measured_high <= high and high-low <= LIMIT,
            low > high or low > measured_high or high < measured_low,
            high-low if low <= high else None)


def run(path):
    with path.open() as f:
        records = list(csv.DictReader(f))
    rows = [tuple(int(r[k]) for k in ('a1','b2','b3','a4')) for r in records]
    legacy = audit(path)
    results = dict(A=report(rows, 8, fixed_cal(rows, rows[:8], 0)))
    fit = affine_holdout(rows, 20)
    if fit and fit['fit']:
        n = fit['calibration_samples']
        results['B'] = report(rows, n, fixed_cal(rows, rows[:n], fit['rate_ppm']/1e6))
        results['B']['fit_ppm'] = fit['rate_ppm']
    else:
        results['B'] = dict(unavailable='no 20s chronological holdout or no feasible calibration')
    for key in ('C', 'D'):
        window = rows[:8]
        def step(row):
            result = rolling_fit(window, row, key == 'D')
            window.pop(0)
            window.append(row)
            return result
        results[key] = report(rows, 8, step)
    bridge = Bridge()
    last_widths, future, costs = [], [], []
    first_error = None
    initialized = False
    rejected_wait = 0
    successes = 0
    for i, row in enumerate(rows):
        try:
            then = time.process_time_ns()
            if initialized:
                last = bridge.history[-1]
                width = last.bounds(row[3])
                last_widths.append((width[1]-width[0])/MS)
            renewed = bridge.observe(*row)
            costs.append((time.process_time_ns()-then)/1000)
            if initialized:
                successes += renewed
                if not renewed:
                    rejected_wait = max(rejected_wait, row[3]-last.at)
            initialized = bool(bridge.history)
            if initialized:
                l, u = bridge.interval(row[3], row[3]+12*MS)
                future.append((u-l-12*MS)/MS)
        except ClockError as exc:
            first_error = dict(row=i+1, reason=str(exc), at_s=(row[3]-rows[0][0])/SECOND,
                               prior_age_s=(row[3]-bridge.history[-1].at)/SECOND if initialized else None)
            break
    results['E'] = dict(accepted=successes, tested=len(rows)-8, success_pct=100*successes/(len(rows)-8),
                        generations=len(bridge.history), predicted_width_ms=distribution(last_widths),
                        prospective_extra_12ms=distribution(future), closed=first_error,
                        longest_since_renewal_at_rejection_s=rejected_wait/SECOND,
                        cpu_us=distribution(costs))
    # Largest necessary relative offset rate between any ordered pair of
    # one-sided constraints. It is a lower bound on peak rate, not an estimate
    # of the instantaneous hardware rate.
    needed = 0
    for i,(a,b,c,d) in enumerate(rows):
        for aa,bb,cc,dd in rows[:i]:
            needed = max(needed, ((c-d)-(bb-aa))/(d-aa),
                         ((cc-dd)-(b-a))/(a-dd) if a>dd else 0)
    raw = {}
    if 'host_raw_before_a1' in records[0]:
        # End-to-end slopes. Exclude the first echo (SSH process creation).
        for key,k in [('host_raw_before_a1',0), ('nx_raw_between_b2_b3',1)]:
            raw_delta = int(records[-1][key])-int(records[1][key])
            raw[key+'_mono_over_raw_ppm'] = ((rows[-1][k]-rows[1][k])-raw_delta)*1e6/raw_delta
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(), legacy=legacy,
                necessary_peak_rate_ppm=needed*1e6, local_rate=raw, models=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, nargs='+')
    print(json.dumps([run(path) for path in parser.parse_args().capture], indent=2))
