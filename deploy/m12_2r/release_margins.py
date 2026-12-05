"""Separate captured candidates, actual staged authority and delayed availability on the recorded releases."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

MS = 1000000


def distribution(values):
    if not values:
        return {"count": 0}
    v = sorted(values)
    # Nearest rank on the measured ns, including negative and zero values.
    def rank(p):
        return v[max(0, (len(v)*p+99)//100-1)]/MS
    bins = Counter(x//MS for x in v)
    return dict(count=len(v), min_ms=v[0]/MS, p1_ms=rank(1), p5_ms=rank(5),
                p50_ms=rank(50), p95_ms=rank(95), max_ms=v[-1]/MS,
                histogram_ms_floor=dict(sorted(bins.items())))


def measure(run, staged):
    with (staged / "proof.csv").open() as f:
        proofs = list(csv.DictReader(f))
    times = [int(p["arrival_host"]) for p in proofs]
    with (run / "nx/central-1.events.csv").open() as f:
        stop = next((int(e["ns"]) for e in csv.DictReader(f) if e["event"]=="normal-stop-requested"), None)
    with (run / "trial/trace.jsonl").open() as f:
        traces = [json.loads(line)["receipt"] for line in f]
    applied = [int(r["wall_applied_ns"]) for r in traces]
    groups = defaultdict(lambda: defaultdict(list))
    delays = [0, 250000, 500000, 1000000]
    replay = {str(d): dict(releases=0, with_candidate=0, span=[]) for d in delays}
    for i, p in enumerate(proofs):
        at = times[i]
        frame = traces[max(0,bisect_right(applied,at)-1)]
        phase = ("braking" if stop and int(p["assembled_nx"])>=stop else
                 "at_target" if 0.45<=frame["physics"]["body_forward_velocity_m_s"]<=0.55 else "acceleration")
        span = int(p["margin_ns"])
        for bucket in (groups["all"], groups[phase]):
            bucket["candidates"].append(span)
            if p["shape_valid"]=="True":
                bucket["shape_valid_candidates"].append(span)
        if not p["frame"]:
            continue
        earliest, latest = int(p["stage_earliest_host"]), int(p["stage_latest_host"])
        # The clamped NX gate can yield an interval for Host stage time. Require
        # arrival by its earliest end and validity through its latest end.
        for bucket in (groups["all"], groups[phase]):
            bucket["physically_selected_stage_lower_bound"].append(int(p["selected_margin_ns"]) if p.get("selected_margin_ns") else span-(latest-at))
        for d in delays:
            result = replay[str(d)]
            result["releases"] += 1
            end = bisect_right(times, earliest-d)
            for j in range(end-1,-1,-1):
                q = proofs[j]
                if latest-times[j] > 4000000:
                    break  # every NX observation predates its Host arrival
                if q["shape_valid"]=="True" and latest < int(q["last_start_exclusive_host"]):
                    result["with_candidate"] += 1
                    result["span"].append(int(q["margin_ns"])-(latest-times[j]))
                    break
    for result in replay.values():
        result["latest_selectable_margin"] = distribution(result.pop("span"))
    return dict(margins={phase:{kind:distribution(v) for kind,v in series.items()}
                         for phase,series in groups.items()},
                added_delay_ns_on_recorded_normal_releases=replay,
                scheduled_local_protection=sum("host_protection_selected_ns" in r["original_actual"] for r in traces))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    p.add_argument("timing_directory",type=Path)
    a=p.parse_args()
    print(json.dumps(measure(a.run,a.timing_directory),indent=2))
