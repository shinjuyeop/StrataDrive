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


def measure(run):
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
            if a["normal"] and abs(speed-.5)<=.05:
                current.append((t,abs(speed-.5)))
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
    def bytes_in_tree(path):return sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())
    events=json.loads((run/"trial/events.json").read_text())
    stamps=[e["wall_ns"] for e in events if "wall_ns" in e]
    return dict(physics=joint["physics"],bind_to_close_ratio=joint["physics"]["frames"]*PERIOD/(max(stamps)-min(stamps)),
                normal=len(margins),band_frames=len(best),
                band_s=(best[-1][0]-best[0][0])/1e9 if best else 0,
                band_mae_mps=mean(x[1] for x in best) if best else None,
                band_max_error_mps=max((x[1] for x in best),default=None),
                selected_stage_lower_bound=distribution(margins),actual_age_upper=distribution(actual_age),
                command_age_upper=distribution(command_age),queues=queues,
                host=resources(run/"resources.csv"),nx=resources(run/"nx/resources.csv"),
                nx_thermal={k:dict(mean=mean(v),max=max(v)) for k,v in temp.items()},
                raw_bytes=bytes_in_tree(run.resolve()))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    print(json.dumps(measure(p.parse_args().run),indent=2))
