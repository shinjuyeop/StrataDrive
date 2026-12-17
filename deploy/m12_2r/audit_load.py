"""Measure contention on one NX clock. The two vehicle fixtures have separate authorities."""
import argparse
import csv
import json
from pathlib import Path
import re

from audit_wall import distribution, require


def resource_peaks(path, *, include_means=False):
    ram = []
    gpu = []
    power = []
    tj = []
    cpu = []
    frequencies = []
    for line in path.read_text().splitlines():
        fields = re.search(r"RAM (\d+)/\d+MB.*CPU \[([^\]]+)\].*GR3D_FREQ (\d+)%", line)
        if not fields:
            continue
        ram.append(int(fields[1]))
        gpu.append(int(fields[3]))
        cores = re.findall(r"(\d+)%@(\d+)", fields[2])
        if cores:
            cpu.append(sum(int(v) for v, _ in cores)/len(cores))
            frequencies.extend(int(f) for _, f in cores)
        for pattern, out in ((r"tj@([\d.]+)C", tj), (r"VDD_IN (\d+)mW", power)):
            sample = re.search(pattern, line)
            if sample:
                out.append(float(sample[1]))
    require(all((ram, gpu, power, tj, cpu, frequencies)), "incomplete tegrastats")
    result = dict(samples=len(gpu), max_ram_mb=max(ram), max_gpu_percent=max(gpu), max_tj_c=max(tj),
                  peak_board_w=max(power)/1000, mean_board_w=sum(power)/len(power)/1000,
                  peak_mean_cpu_percent=max(cpu), min_cpu_mhz=min(frequencies), max_cpu_mhz=max(frequencies))
    if include_means:
        require(len(cpu) == len(gpu) == len(power) == len(tj), "partial board samples")
        result.update(mean_cpu_percent=sum(cpu)/len(cpu), mean_gpu_percent=sum(gpu)/len(gpu))
    return result


def audit(gpu, ecu, observer):
    data = json.loads((gpu / "m960.json").read_text())
    paced = data["paced"]
    frames = paced["results"]
    windows = [(r["capture_ns"] + r["queue_ns"], r["complete_ns"]) for r in frames]
    def overlap(begin, end):
        return any(a <= end and begin <= b for a, b in windows)
    central = json.loads((ecu / "central-1.json").read_text())
    stop = central["normal_stop_complete"] or central["protected_ns"]
    normal = [r for r in frames if central["armed_ns"] and central["armed_ns"] <= r["complete_ns"] <= stop]
    with (observer / "controller.jsonl").open() as stream:
        slots = [r for r in map(json.loads, stream) if overlap(r["nx_start"], r["nx_end"])]
    ecu_result = json.loads((ecu / "result.json").read_text())
    jobs = misses = 0
    for path in ecu.glob("*.watch.csv"):
        meta = json.loads(path.with_suffix(".json").read_text())
        with path.open() as stream:
            for r in csv.DictReader(stream):
                release, deadline, end = int(r["release"]), int(r["deadline"]), int(r["end"])
                if deadline <= meta["quiesced"] and overlap(release, deadline):
                    jobs += 1
                    misses += not end or end > deadline
    require(windows, "no GPU inference")
    return dict(runtime=data["runtime"], offered=paced["offered"], completed=paced["completed"],
                outcomes=paced["outcomes"], actual_hz=paced["accomplished_hz"],
                stages_ms={key: distribution([row["stages_ns"][i]/1e6 for row in frames],100)
                           for i,key in enumerate(("preprocess","inference","postprocess","total"))},
                gpu_frames_during_fixture_normal=len(normal), ecu_case_pass=ecu_result["pass"],
                scheduler_jobs_overlapping_gpu=jobs, overlapping_deadline_misses=misses,
                observer_releases_overlapping_gpu=len(slots), observer_skipped=sum(r["skipped"] for r in slots),
                resources=resource_peaks(gpu / "m960.tegrastats"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("gpu", "ecu", "observer"):
        p.add_argument(arg, type=Path)
    a = p.parse_args()
    print(json.dumps(audit(a.gpu,a.ecu,a.observer),indent=2))
