"""Measure the actually staged normal command against original NX packet deadlines."""
import argparse
import json
from pathlib import Path

from clock_profile import Profile
from release_margins import distribution
from timing_contract import packet_limits


def measure(run):
    clock=Profile(run)
    trial=run/'trial'
    events=json.loads((trial/'events.json').read_text())
    reserve=next(int(e['response']['wall_preview_reserve_ns']) for e in events if e['op']=='wall_status')
    if reserve!=2_000_000:
        raise ValueError('staging reserve differs')
    margins, widths, failures=[],[],[]
    assigned={}
    with (trial/'trace.jsonl').open() as stream:
        for line in stream:
            r=json.loads(line)['receipt']
            proof=r['original_actual'].get('native',{})
            if not proof.get('normal'):
                continue
            packets=(*proof['actual'],*proof['commands'],*proof['release'],*proof['credit'],proof['permission'])
            _, limits, _, _=packet_limits(packets)
            expiry=min(limits.values())
            stage=int(r['wall_stage_admission_ns'])
            n=int(r.get('clock_stage_generation',0))
            lo,hi=clock.bounds(stage,n)
            end=clock.bounds(stage+10_000_000+reserve,n)[1]
            margins.append(expiry-1-end)
            widths.append(hi-lo)
            if clock.dynamic:
                apply=int(r['wall_applied_ns'])
                apply_n=int(r['clock_generation'])
                effective=int(r['original_nx_expiry'])
                bounds=clock.bounds(apply,apply_n)
                if 'clock_cap_generation' in r:
                    generation=int(r['clock_cap_generation'])
                    previous=assigned.get(effective)
                    cap=min(clock.first(effective,n),clock.first(effective,apply_n),
                            previous if previous is not None else 2**63-1)
                    actual_cap=int(r['clock_applied_cap_ns'])
                    if not (0<generation<=apply_n and actual_cap==clock.first(effective,generation)
                            and 0<actual_cap<=cap):
                        failures.append(r['frame'])
                    cap=assigned[effective]=actual_cap
                else:
                    cap=min(clock.deadline(effective,n),clock.deadline(effective,apply_n))
                if (not 0<n<=apply_n<=clock.count(apply) or n>clock.count(stage) or
                        effective>expiry or min(cap-1-apply-10_000_000,expiry-1-end)<0 or
                        bounds!=tuple(int(r[k]) for k in ('nx_apply_earliest_ns','nx_apply_latest_ns'))):
                    failures.append(r['frame'])
    return dict(selected=len(margins),margin_ms=distribution(margins),width_ms=distribution(widths),
                negative_margins=sum(m<0 for m in margins),certificate_failures=failures)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('run',type=Path)
    result=measure(p.parse_args().run)
    print(json.dumps(result,indent=2))
    raise SystemExit(int(not result['selected'] or bool(result['negative_margins'] or result['certificate_failures'])))
