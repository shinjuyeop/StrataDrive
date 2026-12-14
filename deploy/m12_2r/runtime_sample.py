"""Sample only processes identified by the current CARLA/NX fixture."""
import argparse
from contextlib import nullcontext
import csv
import json
import os
from pathlib import Path
import time


CPU_FIELDS = ("cpufreq/scaling_cur_freq", "thermal_throttle/core_throttle_count",
              "thermal_throttle/core_throttle_total_time_ms", "thermal_throttle/package_throttle_count",
              "thermal_throttle/package_throttle_total_time_ms")


def cpu_samples(writer, root=Path("/sys/devices/system/cpu")):
    """Optional Host context. Counters are cumulative and may be absent or shared."""
    for cpu in root.glob("cpu[0-9]*"):
        if not cpu.name[3:].isdigit():
            continue
        begin = time.monotonic_ns()
        values = []
        for field in CPU_FIELDS:
            try:
                values.append(int((cpu / field).read_text()))
            except (OSError, ValueError):
                values.append("")
        writer.writerow((begin, time.monotonic_ns(), int(cpu.name[3:]), *values))


def thread_samples(proc, role, writer):
    for task in (proc / "task").glob("[0-9]*"):
        try:
            tid = int(task.name)
            stat = (task / "stat").read_text().rsplit(")", 1)[-1].split()
            status = dict(line.split(":", 1) for line in (task / "status").read_text().splitlines())
            try:
                sched = (task / "schedstat").read_text().split()
            except OSError:
                sched = []
            if len(sched) != 3:
                sched = ["", "", ""]
            try:
                migrations = next((line.split(":")[-1].strip() for line in (task / "sched").read_text().splitlines()
                                   if line.strip().startswith("se.nr_migrations ")), "")
            except OSError:
                migrations = ""
            writer.writerow((time.monotonic_ns(), role, proc.name, tid, status["Name"].strip(),
                             status["Cpus_allowed_list"].strip(), stat[36], os.sched_getscheduler(tid),
                             os.sched_getparam(tid).sched_priority, *sched, migrations, stat[7], stat[9],
                             status.get("voluntary_ctxt_switches","").strip(), status.get("nonvoluntary_ctxt_switches","").strip()))
        except (OSError, ValueError, KeyError, IndexError):
            continue  # Task may exit while /proc is being read.


def kernel_samples(irq, disk, devices):
    stamp = time.monotonic_ns()
    with Path("/proc/interrupts").open() as stream:
        cpus = len(stream.readline().split())
        for line in stream:
            name, _, rest = line.partition(":")
            counts = rest.split()
            if cpus and len(counts) >= cpus and all(x.isdigit() for x in counts[:cpus]):
                irq.writerow((stamp, name.strip(), " ".join(counts[:cpus]), " ".join(counts[cpus:])))
    for line in Path("/proc/diskstats").read_text().splitlines():
        fields = line.split()
        if len(fields) >= 14 and (int(fields[0]), int(fields[1])) in devices:
            disk.writerow((stamp, fields[2], fields[7], fields[9], fields[10], fields[12]))


def sample(folder,host_seconds):
    folder=folder.resolve()
    roles={}
    previous={}
    end=time.monotonic()+host_seconds
    until=None
    devices = set()
    for directory in (folder, os.environ.get("STRATADRIVE_M12_WAL_ROOT"), os.environ.get("STRATADRIVE_M12_WIRE_ROOT")):
        if directory:
            dev = os.stat(directory).st_dev
            devices.add((os.major(dev), os.minor(dev)))
    timing = os.environ.get("STRATADRIVE_M13_CAMERA_TIMING") == "1"
    with ((folder/"host-cpu.csv").open("x") if timing else nullcontext()) as cpu_file, \
         (folder/"resources.csv").open("x",buffering=1) as file, \
         (folder/"thread-scheduling.csv").open("x") as threads, \
         (folder/"irq-counts.csv").open("x") as interrupts, \
         (folder/"disk-writes.csv").open("x") as disks:
        scheduler, irq, disk = (csv.writer(f) for f in (threads, interrupts, disks))
        scheduler.writerow(("ns","role","pid","tid","name","allowed","cpu","policy","priority","runtime_ns",
                            "runqueue_wait_ns","timeslices","migrations","minor_faults","major_faults",
                            "voluntary_switches","involuntary_switches"))
        irq.writerow(("ns","irq","per_cpu_counters","source"))
        disk.writerow(("ns","device","writes","sectors_written","write_ms","io_busy_ms"))
        writer=csv.writer(file)
        writer.writerow(("ns","role","pid","cpu_s","cpu_percent","rss_bytes","write_bytes"))
        if timing:
            cpu_writer = csv.writer(cpu_file)
            cpu_writer.writerow(("begin_ns", "end_ns", "cpu", *(Path(p).name for p in CPU_FIELDS)))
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
                        elif (len(cmd) > 2 and Path(os.fsdecode(cmd[0])).parent == folder/"runtime/probe"
                              and cmd[2] == os.fsencode(folder/"trial/native")):
                            # The isolated probe copies a hash-pinned Plant under its build name.
                            roles[int(proc.parent.name)]="m12_remote_wall_plant"
                    except (IndexError,ValueError,OSError):continue
            kernel_samples(irq, disk, devices)
            if timing:
                cpu_samples(cpu_writer)
                cpu_file.flush()
            for pid,role in roles.items():
                proc=Path("/proc")/str(pid)
                try:
                    thread_samples(proc,role,scheduler)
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
            for stream in (threads, interrupts, disks):
                stream.flush()
            time.sleep(1)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    p.add_argument("seconds",type=int)
    a=p.parse_args()
    sample(a.folder,a.seconds)
