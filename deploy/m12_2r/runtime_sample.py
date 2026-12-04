"""Sample only processes identified by the current CARLA/NX fixture."""
import argparse
import csv
import json
import os
from pathlib import Path
import time


def sample(folder,host_seconds):
    folder=folder.resolve()
    roles={}
    previous={}
    end=time.monotonic()+host_seconds
    until=None
    with (folder/"resources.csv").open("x",buffering=1) as file:
        writer=csv.writer(file)
        writer.writerow(("ns","role","pid","cpu_s","cpu_percent","rss_bytes","write_bytes"))
        while time.monotonic()<end:
            if (folder/"stop-central").exists() or (folder/"trial/native-end.csv").exists():
                until=until or time.monotonic()+1
            if until and time.monotonic()>=until:break
            for path in (*folder.glob("*.pid.json"), *folder.glob("*.runtime.json")):
                try:
                    pid=int(json.loads(path.read_text())["pid"])
                    roles[pid]=path.name.split(".")[0]
                except (KeyError,ValueError,OSError):continue
            if (folder/"trial").is_dir():
                for proc in Path("/proc").glob("[0-9]*/cmdline"):
                    try:
                        cmd=proc.read_bytes().split(b"\0")
                        name=Path(os.fsdecode(cmd[0])).name
                        if name in ("UE4Editor","m12_remote_wall_plant") and any(os.fsencode(folder) in arg for arg in cmd):
                            roles[int(proc.parent.name)]=name
                    except (IndexError,ValueError,OSError):continue
            for pid,role in roles.items():
                proc=Path("/proc")/str(pid)
                try:
                    fields=(proc/"stat").read_text().rsplit(")",1)[-1].split()
                    cpu=(int(fields[11])+int(fields[12]))/os.sysconf("SC_CLK_TCK")
                    rss=int(fields[21])*os.sysconf("SC_PAGE_SIZE")
                    stamp=time.monotonic_ns()
                    prev=previous.get(pid)
                    percent=100e9*(cpu-prev[1])/(stamp-prev[0]) if prev else ""
                    try:io=next(line.split()[1] for line in (proc/"io").read_text().splitlines() if line.startswith("write_bytes:"))
                    except (OSError,StopIteration):io=""
                    writer.writerow((stamp,role,pid,cpu,percent,rss,io))
                    previous[pid]=stamp,cpu
                except (OSError,ValueError,IndexError):continue
            time.sleep(1)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    p.add_argument("seconds",type=int)
    a=p.parse_args()
    sample(a.folder,a.seconds)
