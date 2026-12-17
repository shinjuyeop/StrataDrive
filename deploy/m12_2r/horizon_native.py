"""Interpret the isolated Horizon planner clock samples on one NX timeline."""
from audit_active_plan import milliseconds
from audit_integrated import require

STAGES = ("accounting", "parse", "plan", "gate", "relative")


def sample(row):
    """Bracket native work without adding run queue time to elapsed time."""
    trace = row["native_phases"]
    require(isinstance(trace, list) and len(trace) == 17 and
            all(type(v) is int and v >= 0 for v in trace), "invalid native counters")
    wall, cpu = trace[:12:2], trace[1:12:2]
    wait, voluntary, involuntary, first, last = trace[12:]
    slot, submit, read, ready, decision = (row[k] for k in (
        "slot", "native_submit_ns", "classical_input_ns", "classical_ready", "native_decision"))
    edges = [slot, submit, read, *wall[:-1], ready, wall[-1], decision]
    require(all(type(v) is int and v > 0 for v in edges) and edges == sorted(edges),
            "native sample outside release")
    require(cpu == sorted(cpu), "reversed native CPU counter")
    # A CPU sample follows each wall sample. The two reads can straddle
    # preemption. Keep the signed difference and both raw spans.
    wall_ns = {key: wall[i+1]-wall[i] for i, key in enumerate(STAGES)}
    cpu_ns = {key: cpu[i+1]-cpu[i] for i, key in enumerate(STAGES)}
    elapsed = wall[-1]-wall[0]
    work = cpu[-1]-cpu[0]
    return dict(pose=row["latest_loc_frame"], slot=slot, decision_ns=decision-slot,
                native_ns=ready-read, measured_ns=elapsed, cpu_ns=work, difference_ns=elapsed-work,
                queue_ns=wait, voluntary=voluntary, involuntary=involuntary, cores=[first, last],
                phase_ns=wall_ns, phase_cpu_ns=cpu_ns)


def summarize(plans):
    require(bool(plans), "missing native plans")
    run = plans[0]["run"]
    epoch = plans[0]["epoch"]
    previous = previous_cpu = 0
    records = []
    incomplete = 0
    for row in plans:
        require((row["run"], row["epoch"]) == (run, epoch) and previous < row["slot"],
                "mixed or unordered native releases")
        previous = row["slot"]
        require("native_phases" in row, "mixed measurement profiles")
        trace = row["native_phases"]
        complete = all(row[k] is not None for k in ("pose", "capture_pose", "scene", "force"))
        require((trace is not None) == complete, "missing or unexpected native timing")
        if not complete:
            incomplete += 1
            continue
        entry = sample(row)
        require(trace[1] >= previous_cpu, "native worker CPU clock reset")
        previous_cpu = trace[11]
        records.append(entry)
    require(bool(records), "no complete native inputs")
    def stages(key):
        return {name: milliseconds([r[key][name] for r in records]) for name in STAGES}

    return dict(measured=len(records), incomplete=incomplete,
                elapsed_ms=stages("phase_ns"), cpu_ms=stages("phase_cpu_ns"),
                distribution_ms={k: milliseconds([r[k+"_ns"] for r in records])
                                 for k in ("native", "measured", "cpu", "difference", "queue")},
                voluntary=sum(r["voluntary"] for r in records),
                involuntary=sum(r["involuntary"] for r in records),
                changed_core=sum(r["cores"][0] != r["cores"][1] for r in records),
                slowest=max(records, key=lambda r: r["native_ns"]),
                late=[r for r in records if r["decision_ns"] > 10_000_000])
