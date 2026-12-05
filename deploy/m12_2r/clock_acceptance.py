"""Audit four-stamp clock bounds and test an affine model on withheld exchanges."""
import argparse
import csv
import json
import math
from pathlib import Path

MS = 1_000_000
SECOND = 1_000_000_000


def affine_holdout(rows, seconds):
    origin = rows[0][0]
    calibration = [r for r in rows if r[3] - origin < seconds * SECOND]
    future = rows[len(calibration):]
    if len(calibration) < 8 or not future:
        return None
    # For f(t) = t + offset + rate*(t-origin), causality requires
    # f(a1) <= b2 and f(a4) >= b3. Eliminate the intercept pairwise.
    low, high = -math.inf, math.inf
    for _, _, c, d in calibration:
        for a, b, _, _ in calibration:
            dt, difference = d-a, (c-d)-(b-a)
            if dt > 0:
                low = max(low, difference/dt)
            elif dt < 0:
                high = min(high, difference/dt)
            elif difference > 0:
                return dict(fit=False, calibration_s=seconds)
    result = dict(calibration_s=seconds, calibration_samples=len(calibration),
                  future_samples=len(future), fit=low <= high)
    if not result["fit"]:
        return result
    if not math.isfinite(low) or not math.isfinite(high):
        raise ValueError("unbounded calibration slope")
    rate = (low+high)/2
    # Remove the large epoch difference before doing floating-point arithmetic.
    base = rows[0][1]-origin
    def endpoints(row):
        a, b, c, d = row
        return (c-d-base)-rate*(d-origin), (b-a-base)-rate*(a-origin)
    left, right = zip(*(endpoints(r) for r in calibration))
    lower, upper = max(left)-MS, min(right)+MS
    accepted = disjoint = longest = 0
    rejection = None
    for r in future:
        a, b = endpoints(r)
        if lower <= a and b <= upper:
            accepted += 1
            rejection = None
        else:
            if rejection is None:
                rejection = r[3]
            longest = max(longest, r[3]-rejection)
        disjoint += a > upper or b < lower
    return dict(result, rate_ppm=rate*1e6, width_ms=(upper-lower)/MS,
                contained=accepted, disjoint=disjoint, longest_rejected_span_s=longest/SECOND)


def audit(path):
    with path.open() as stream:
        rows = [tuple(int(row[k]) for k in ("a1","b2","b3","a4")) for row in csv.DictReader(stream)]
    if (len(rows) < 8 or any(d<a or c<b or c-b>d-a for a,b,c,d in rows)
            or any(current[0]<previous[3] for previous,current in zip(rows,rows[1:]))):
        raise ValueError("invalid four-stamp series")
    intervals = [(c-d,b-a) for a,b,c,d in rows]
    def bounds(group):
        return max(x for x,_ in group), min(y for _,y in group)
    a,b = bounds(intervals[:8])
    c,d = bounds(intervals[-8:])
    if a>b:
        raise ValueError("empty initial offset intersection")
    lo,hi = a-MS,b+MS
    accepted = [i for i,(x,y) in enumerate(intervals[8:],8) if lo<=x and y<=hi]
    disjoint = [i for i,(x,y) in enumerate(intervals[8:],8) if x>hi or y<lo]
    rtt = sorted((y-x)/MS for x,y in intervals)
    def elapsed(i):
        return (rows[i][3]-rows[0][0])/SECOND
    return dict(samples=len(rows), seconds=elapsed(-1), rtt_ms={
        k:rtt[round((len(rtt)-1)*p)] for k,p in (("p50",.5),("p95",.95),("p99",.99),("max",1))},
        fixed_width_ms=(hi-lo)/MS, initial_intersection_width_ms=(b-a)/MS,
        final_intersection_width_ms=(d-c)/MS, midpoint_shift_ms=(c+d-a-b)/(2*MS) if c<=d else None,
        minimum_shift_ms=max(0,c-b,a-d)/MS if c<=d else None, renewals_contained=len(accepted),
        renewals_measured=len(rows)-8, last_contained_at_s=elapsed(accepted[-1]) if accepted else None,
        first_disjoint_at_s=elapsed(disjoint[0]) if disjoint else None,
        affine_holdouts=[result for duration in (20,60,120) if (result:=affine_holdout(rows,duration))])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("four_stamps",type=Path)
    print(json.dumps(audit(p.parse_args().four_stamps),indent=2))
