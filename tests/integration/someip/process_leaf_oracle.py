"""Independent per-PID audit for the split ARM64 SimpleVehicle fixture."""
import csv
import json
import math
from pathlib import Path


def schedule(jobs):
    if not jobs:
        raise ValueError("empty ECU schedule")
    for lane in {r["owner"] for r in jobs}:
        releases = [r for r in jobs if r["owner"] == lane]
        if any(b["slot"] != a["slot"] + 1 or b["release"] - a["release"] != 2_000_000
               for a, b in zip(releases, releases[1:])):
            raise ValueError("missing or discontinuous 2ms release")
    complete = [r for r in jobs if r["end"] >= r["start"] > 0]
    def timing(values):
        if not values:
            return {}
        v = sorted(values)
        return {"p50": v[(len(v)-1)//2], "p95": v[math.ceil(len(v)*.95)-1],
                "p99": v[math.ceil(len(v)*.99)-1], "max": v[-1]}
    return {"absent_starts": sum(not r["start"] for r in jobs),
            "release_to_start_ns": timing([r["start"]-r["release"] for r in complete]),
            "elapsed_ns": timing([r["end"]-r["start"] for r in complete]),
            "thread_cpu_ns": timing([r["cpu"] for r in complete]),
            "off_cpu_upper_ns": timing([max(0, r["end"]-r["start"]-r["cpu"]) for r in complete])}


def audit(folder):
    folder = Path(folder)
    central = json.loads((folder / "central-1.json").read_text())
    normal = (central["armed_ns"], central["normal_stop_complete"])
    members = {role: json.loads((folder / f"{role}.runtime.json").read_text())["pid"]
               for role in ("central", "front", "rear")}
    rows = {}
    for leaf, zone in (("steering", "front"), ("brake", "front"), ("drive", "rear"),
                       ("bms", "rear"), ("power", "rear")):
        prefix = f"{zone}-1-{leaf}"
        pid = json.loads((folder / (prefix + ".pid.json")).read_text())
        end = json.loads((folder / (prefix + ".end.json")).read_text())
        watch = json.loads((folder / (prefix + ".watch.json")).read_text())
        if pid["parent"] != members[zone] or pid["pid"] in members.values():
            raise ValueError("unexpected process lineage " + leaf)
        members[leaf] = pid["pid"]
        with (folder / (prefix + ".watch.csv")).open() as stream:
            jobs = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(stream)]
        active = [r for r in jobs if r["deadline"] <= watch["quiesced"]]
        misses = [r for r in active if not r["end"] or r["end"] > r["deadline"]]
        if not active or any(r["deadline"] - r["release"] != 4_000_000 for r in active):
            raise ValueError("missing original 4ms deadline " + leaf)
        rows[leaf] = dict(pid=pid["pid"], cpu=pid["runtime"]["allowed_cpus"],
                          fifo=pid["runtime"]["policy"] == 1, commands=end["commands"],
                          can_rx=end["can_rx"], can_tx=end["can_tx"], jobs=len(active),
                          startup_misses=sum(r["release"] < normal[0] for r in misses),
                          driving_misses=sum(normal[0] <= r["release"] <= normal[1] for r in misses),
                          shutdown_misses=sum(r["release"] > normal[1] for r in misses),
                          misses=len(misses), timing=schedule(active))
    passed = normal[1] > normal[0] > 0 and central["release_ack_mask"] == 255
    passed &= all(r["fifo"] and r["can_tx"] > 0 and r["misses"] == 0 for r in rows.values())
    passed &= all(rows[leaf]["commands"] >= 10 and rows[leaf]["can_rx"] >= rows[leaf]["commands"]
                  for leaf in ("steering", "brake", "drive"))
    return {"pass": passed, "pids": members, "leaves": rows}
