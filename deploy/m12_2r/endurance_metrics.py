"""Measure a recorded CARLA plateau, original actuator ages and resource use."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
import re

from release_margins import distribution
from timing_contract import packet_limits, PERIOD
from audit_integrated import records, proof_bytes


def resources(path):
    groups=defaultdict(list)
    with path.open() as stream:
        for row in csv.DictReader(stream):
            groups[row["role"]].append(row)
    result={}
    for role, rows in groups.items():
        cpu=[float(r["cpu_percent"]) for r in rows if r["cpu_percent"]]
        rss=[int(r["rss_bytes"]) for r in rows]
        writes=[int(r["write_bytes"]) for r in rows if r["write_bytes"]]
        result[role]=dict(samples=len(rows),cpu_mean_percent=mean(cpu) if cpu else None,
                          cpu_max_percent=max(cpu,default=None),rss_first=rss[0],
                          rss_last=rss[-1],rss_peak=max(rss),
                          write_bytes_delta=writes[-1]-writes[0] if writes else None)
    return result


def measure(run,target=.5):
    joint=json.loads((run/"integrated-audit.json").read_text())
    reserve=joint["preview_reserve_ns"]
    if reserve!=2000000:raise ValueError("unexpected staging reserve")
    best=[];current=[];margins=[];actual_age=[];command_age=[]
    with (run/"trial/trace.jsonl").open() as trace:
        for line in trace:
            r=json.loads(line)["receipt"]
            a=r["original_actual"]["admitted_actual"]
            t=int(r["wall_applied_ns"])
            speed=r["physics"]["body_forward_velocity_m_s"]
            if a["normal"] and abs(speed-target)<=.05:
                current.append((t,abs(speed-target)))
            else:
                if len(current)>len(best):best=current
                current=[]
            if a["normal"]:
                state=r["original_actual"]["native"]
                packets=tuple(state["actual"]+state["commands"]+state["release"]+state["credit"]+[state["permission"]])
                commands,limits,*_=packet_limits(packets)
                high=int(r["nx_apply_latest_ns"])
                # Clamp can make precise stage time unknowable. Use the later bound.
                width=joint["clock_width_ns"]
                gated=int(a["command_checked_through_ns"])-PERIOD
                latest=min(high,gated+width)
                margins.append(min(limits.values())-1-latest-PERIOD-reserve)
                actual_age.extend(high-c["actual_nx"] for c in commands)
                command_age.extend(high-c["command_nx"] for c in commands)
    if len(current)>len(best):best=current
    with (run/"nx/carla-sensors.csv").open() as sensors:
        upper=int(next(csv.DictReader(sensors))["upper_bits"])
        if upper>=1<<63:upper-=1<<64
    binding=json.loads((run/"trial/result.json").read_text())["binding"]
    candidate_margins=[]
    for (kind,_),arrival,raw in records(run/"trial/native-wire.bin",binding):
        if kind!=4:continue
        _,flags,packets,_=proof_bytes(raw)
        if flags[1]:
            _,limits,*_=packet_limits(tuple(packets))
            candidate_margins.append(min(limits.values())-1-arrival-upper-PERIOD-reserve)
    temp=defaultdict(list)
    with (run/"nx/tegrastats.log").open() as stats:
        for line in stats:
            for sensor,value in re.findall(r"\b(cpu|gpu|tj)@([\d.]+)C",line):
                temp[sensor+"_C"].append(float(value))
            v=re.search(r"\bVDD_IN (\d+)mW",line)
            if v:temp["input_mW"].append(int(v[1]))
    queues={}
    for name in ("central","front","rear"):
        node=json.loads((run/"nx"/(name+"-1.json")).read_text())
        queues[name]={k:node[k] for k in ("rx_highwater","authority_highwater","sdk_evidence_highwater","overflow")}
    root=run.resolve()
    raw_bytes=sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink())
    for link in (root/"trial/native-ev.sqlite",root/"trial/native-wire.bin"):
        if link.is_symlink():
            target=link.resolve(strict=True)
            if root not in target.parents:
                raw_bytes+=target.stat().st_size
                if target.name.endswith(".sqlite"):
                    raw_bytes+=sum(p.stat().st_size for p in target.parent.glob(target.name+"-*") if p.is_file())
    events=json.loads((run/"trial/events.json").read_text())
    stamps=[e["wall_ns"] for e in events if "wall_ns" in e]
    return dict(physics=joint["physics"],bind_to_close_ratio=joint["physics"]["frames"]*PERIOD/(max(stamps)-min(stamps)),
                normal=len(margins),band_frames=len(best),
                band_s=(best[-1][0]-best[0][0])/1e9 if best else 0,
                band_mae_mps=mean(x[1] for x in best) if best else None,
                band_max_error_mps=max((x[1] for x in best),default=None),
                received_candidate_span=distribution(candidate_margins),
                selected_stage_lower_bound=distribution(margins),actual_age_upper=distribution(actual_age),
                command_age_upper=distribution(command_age),queues=queues,
                host=resources(run/"resources.csv"),nx=resources(run/"nx/resources.csv"),
                nx_thermal={k:dict(mean=mean(v),max=max(v)) for k,v in temp.items()},
                raw_bytes=raw_bytes)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    p.add_argument("--target-mps",type=float,choices=(.5,1.,2.),default=.5)
    args=p.parse_args()
    print(json.dumps(measure(args.run,args.target_mps),indent=2))
