"""Bind the split RGB workers and final digest to the original NX exposure."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path

from audit_active_plan import milliseconds, rows
from audit_camera_shadow import exposures
from audit_integrated import require


def interval(stage, lo, hi):
    begin, end, cpu = (stage[k] for k in ("begin_ns", "end_ns", "cpu_ns"))
    require(lo <= begin <= end <= hi and stage["tid"] > 0 and cpu >= 0,
            "invalid RGB thread interval")
    # Includes preemption and runtime waits. It is not a scheduler counter.
    return end - begin, cpu, end - begin - cpu


def stages(wire, prefix_hash):
    start = wire["nx_begin_ns"]
    rgb, depth = wire["rx_ns"]
    ready = start + wire["rx_to_rgb_ready_ns"]
    trace = wire["rgb_restore_timing"]
    top, bottom = trace["halves"]
    verify = trace["verify"]
    require(0 <= start <= top["received_ns"] <= bottom["received_ns"] <= start + rgb
            <= start + rgb + depth <= verify["begin_ns"] <= ready
            <= wire["nx_inference_end_ns"] <= wire["nx_result_ns"] <= wire["nx_metric_end_ns"],
            "RGB receive or verification order")
    sizes = [part["size"] for part in (top, bottom)]
    require(min(sizes) > 0 and sum(sizes)+4 == wire["rgb_bytes"], "split RGB length mismatch")
    require(("prefix" in top) == prefix_hash and "prefix" not in bottom, "unexpected RGB hash mode")
    values = {"rgb_ready": ready-start, "rgb_receive": rgb, "depth_receive": depth,
              "through_metric": wire["nx_metric_end_ns"]-start}
    joined = start + rgb + depth
    for name, part, cost in zip(("top", "bottom"), (top, bottom), wire["rgb_half_restore_ns"], strict=True):
        decode = part["decode"]
        wait = decode["begin_ns"] - part["received_ns"]
        elapsed, cpu, residual = interval(decode, part["received_ns"], verify["begin_ns"])
        require(0 <= cost <= elapsed and decode["tid"] != verify["tid"], "unbound RGB decode")
        values.update({name+"_start_delay": wait, name+"_decode": elapsed,
                       name+"_cpu": cpu, name+"_non_cpu": residual})
        end = decode["end_ns"]
        if "prefix" in part:
            prefix = part["prefix"]
            require(prefix["tid"] == decode["tid"], "RGB prefix owner changed")
            values["prefix"], values["prefix_cpu"], _ = interval(prefix, end, verify["begin_ns"])
            end = prefix["end_ns"]
        joined = max(joined, end)
    if prefix_hash:
        # Time during which the receiver could not yet have joined without
        # the prefix. This is overlap, not a counterfactual speedup.
        other_ready = max(start + rgb + depth, bottom["decode"]["end_ns"])
        prefix = top["prefix"]
        values["prefix_overlap"] = max(0, min(prefix["end_ns"], other_ready) - prefix["begin_ns"])
        values["prefix_exposed"] = values["prefix"] - values["prefix_overlap"]
    require(wire["restore_ns"][0] == max(wire["rgb_half_restore_ns"]), "wrong RGB restoration cost")
    values["join_delay"] = verify["begin_ns"] - joined
    values["verify"], values["verify_cpu"], values["verify_non_cpu"] = interval(verify, joined, ready)
    return values


def owners(trace, cpus):
    parts = [trace, *trace["halves"]]
    if cpus is None:
        require(all("allowed" not in part for part in parts), "unexpected RGB affinity")
        return None
    require(len(cpus) == len(set(cpus)) == 3 and all(type(c) is int and c >= 0 for c in cpus)
            and [part.get("allowed") for part in parts] == [[c] for c in cpus], "wrong RGB affinity")
    tids = [trace["verify"]["tid"], *(part["decode"]["tid"] for part in trace["halves"])]
    require(len(set(tids)) == 3, "shared RGB thread")
    return tids


def planning_ipc(wire, values):
    camera, planner, sent, arrived, end, returned = wire["planning_ipc"]
    require(camera > 0 and planner > 0 and camera != planner, "shared camera and planning process")
    require(wire["nx_result_ns"] <= sent <= arrived <= end == wire["nx_metric_end_ns"] <= returned
            and end - sent == wire["nx_metric_ns"], "invalid interprocess timing")
    values.update(depth_handoff=arrived-sent, native_ingest=end-arrived,
                  admission_and_reply=returned-end)
    return [camera, planner]


def scheduler_stages(wire):
    """Keep scheduler delay distinct from time waiting for I/O, libraries or the GIL."""
    trace = wire["rgb_restore_timing"]
    top, bottom = trace["halves"]
    parts = dict(top=top["decode"], bottom=bottom["decode"], verify=trace["verify"])
    if "prefix" in top:
        parts["prefix"] = top["prefix"]
    inference = wire["inference_timing"]
    names = ("health", "prepare", "model", "decode")
    require(set(inference) == set(names), "incomplete detector timing")
    ready = wire["nx_begin_ns"] + wire["rx_to_rgb_ready_ns"]
    parallel = wire.get("parallel_health", False)
    health = inference["health"]
    require((health["tid"] != trace["verify"]["tid"]) == parallel, "wrong image health owner")
    interval(health, ready, inference["model"]["begin_ns"])
    parts["health"] = health
    prior = ready if parallel else health["end_ns"]
    for name in names[1:]:
        part = inference[name]
        require(part["tid"] == trace["verify"]["tid"], "detector owner changed")
        interval(part, prior, wire["nx_inference_end_ns"])
        prior = part["end_ns"]
        parts[name] = part
    prep, model, decode, total = wire["inference_stages_ns"]
    require(min(prep, model, decode) >= 0 and prep+model+decode == total
            and total <= wire["nx_inference_end_ns"]-ready,
            "unbound detector duration")
    return scheduler_counters(parts)


def host_scheduler_stages(raw, wire):
    """Host preparation and compression can overlap the previous inference."""
    prep = raw["host_preparation"]
    start = wire["host_send_start_ns"]
    rgb, tail = wire["compress_ns"]
    parts = wire["host_compression"]
    require(set(parts) == {"rgb", "depth"} and prep["tid"] == parts["rgb"]["tid"],
            "changed Host preparation or compression owner")
    interval(prep, raw["pair_callback_ns"], start)
    interval(parts["rgb"], start, start + rgb)
    interval(parts["depth"], start, start + rgb + tail)
    measured = dict(preparation=prep, **parts)
    if "host_hash" in wire:
        measured.update({kind + "_hash": part for kind, part in wire["host_hash"].items()})
    return scheduler_counters(measured)


def hash_overlap(raw, wire):
    """Union of actual hash intervals inside the codec window, never double count."""
    start = wire["host_send_start_ns"]
    end = start + sum(wire["compress_ns"])
    sent = end + wire["host_ready_wait_ns"]
    parts, prep = wire["host_hash"], raw["host_preparation"]
    require(set(parts) == {"rgb", "depth"} and start <= end <= sent and
            raw["pair_callback_ns"] <= prep["begin_ns"] <= prep["end_ns"] <= start,
            "unbound Host hash interval")
    busy = 0
    cursor = start
    for part in sorted(parts.values(), key=lambda p: p["begin_ns"]):
        interval(part, prep["end_ns"], sent)
        require(part["tid"] != prep["tid"], "hash ran on the preparation thread")
        begin, finish = max(cursor, part["begin_ns"]), min(end, part["end_ns"])
        busy += max(0, finish - begin)
        cursor = max(cursor, finish)
    return dict(hash_overlap=busy, hash_after_compression=max(0, max(
        p["end_ns"] for p in parts.values()) - end), callback_to_ready=end-raw["pair_callback_ns"],
        callback_to_send=sent-raw["pair_callback_ns"])


def scheduler_counters(parts):
    result = {}
    for name, part in parts.items():
        require(all(type(part.get(k)) is int and part[k] >= 0 for k in
                    ("cpu_ns", "runqueue_ns", "voluntary", "involuntary")), "missing scheduler counter")
        elapsed = part["end_ns"] - part["begin_ns"]
        wait = part["runqueue_ns"]
        require(0 <= wait <= elapsed, "scheduler delay outside interval")
        # Samples are sequential, not atomic. Retain small signed residuals.
        result[name] = dict(elapsed_ns=elapsed, cpu_ns=part["cpu_ns"], runqueue_ns=wait,
                            residual_ns=elapsed-part["cpu_ns"]-wait,
                            voluntary=part["voluntary"], involuntary=part["involuntary"])
    return result


def summarize_scheduler(samples):
    result = {}
    for name, events in samples.items():
        frame = max(events, key=lambda n: events[n]["elapsed_ns"])
        timings = {k[:-3]: milliseconds([e[k] for e in events.values()])
                   for k in ("elapsed_ns", "cpu_ns", "runqueue_ns", "residual_ns")}
        result[name] = dict(ms=timings, slowest=dict(frame=frame, **events[frame]),
                            negative_residuals=sum(e["residual_ns"] < 0 for e in events.values()),
                            with_voluntary=sum(e["voluntary"] > 0 for e in events.values()),
                            with_involuntary=sum(e["involuntary"] > 0 for e in events.values()))
    return result


def audit(trial, prefix_hash=False, retain=0, cpus=None, isolated=False, scheduler=False,
          parallel_health=False, host_scheduler=False, parallel_hash=False):
    require(type(retain) is int and 0 <= retain <= 4, "invalid slow pair limit")
    packets = json.loads((trial / "shadow-transport.json").read_text())
    observed = rows(trial / "shadow-observations.jsonl")
    metrics = defaultdict(list)
    schedule = defaultdict(dict)
    host_schedule = defaultdict(dict)
    workers, health_workers = set(), set()
    by_frame = {}
    threads = None
    processes = None
    for index, (raw, wire, obs) in enumerate(zip(exposures(trial), packets, observed, strict=True), 1):
        n = raw["frame"]
        require(wire["seq"] == index and (raw["width"], raw["height"]) == (960, 576)
                and all(raw[k] == wire[k] == obs[k] for k in ("frame", "source_ns"))
                and raw["run"] == obs["run"] and all(raw[k] == wire[k] for k in ("rgb_sha256", "depth_sha256")),
                "RGB exposure identity mismatch")
        require(wire["start_to_ack_ns"] >= 0 and
                wire["host_send_start_ns"] + wire["start_to_ack_ns"] == obs["ack_ns"], "unbound Host ACK")
        values = stages(wire, prefix_hash)
        require(("host_hash" in wire) == parallel_hash, "wrong Host hash mode")
        if parallel_hash:
            values.update(hash_overlap(raw, wire))
        if host_scheduler:
            for name, counters in host_scheduler_stages(raw, wire).items():
                host_schedule[name][n] = counters
        require(wire.get("parallel_health", False) is parallel_health, "wrong image health mode")
        require(("inference_timing" in wire) == scheduler, "wrong camera scheduler mode")
        if scheduler:
            for name, counters in scheduler_stages(wire).items():
                schedule[name][n] = counters
            if parallel_health:
                workers.update(half["decode"]["tid"] for half in wire["rgb_restore_timing"]["halves"])
                health, prepare = (wire["inference_timing"][k] for k in ("health", "prepare"))
                health_workers.add(health["tid"])
                values["health_overlap"] = max(0, min(health["end_ns"], prepare["end_ns"])
                                               - max(health["begin_ns"], prepare["begin_ns"]))
        require(("planning_ipc" in wire) == isolated, "wrong planning process mode")
        if isolated:
            pair = planning_ipc(wire, values)
            require(index == 1 or processes == pair, "camera or planning process changed")
            processes = pair
        current = owners(wire["rgb_restore_timing"], cpus)
        require(index == 1 or threads == current, "RGB owner changed")
        threads = current
        if obs["physics_acquired_end_ns"]:
            values["capture_to_ack"] = obs["ack_ns"] - obs["physics_acquired_end_ns"]
            require(wire["host_send_start_ns"] >= obs["physics_acquired_end_ns"], "send before exposure")
        for key, value in values.items():
            metrics[key].append(value)
        by_frame[n] = values
    ranked = sorted((n for n, value in by_frame.items() if "capture_to_ack" in value),
                    key=lambda n: -by_frame[n]["capture_to_ack"])
    folder = trial / "slowest-pairs"
    expected = {f"{n}-{kind}.bgra" for n in ranked[:retain] for kind in ("rgb", "depth")}
    require({p.name for p in folder.glob("*.bgra")} == expected, "incomplete or unexpected slow pairs")
    for packet in packets:
        if packet["frame"] in ranked[:retain]:
            for kind in ("rgb", "depth"):
                pixels = (folder / f"{packet['frame']}-{kind}.bgra").read_bytes()
                require(len(pixels) == 960*576*4 and hashlib.sha256(pixels).hexdigest() == packet[kind+"_sha256"],
                        "changed slow pair")
    require(health_workers <= workers, "image health outside RGB pool")
    details = dict(scheduler=summarize_scheduler(schedule)) if scheduler else {}
    if host_scheduler:
        details["host_scheduler"] = summarize_scheduler(host_schedule)
    if parallel_hash:
        details["hash_overlapping_frames"] = sum(t > 0 for t in metrics["hash_overlap"])
        details["hash_finished_by_compression"] = sum(t == 0 for t in metrics["hash_after_compression"])
    if parallel_health:
        details["parallel_health"] = True
    return dict(frames=len(packets), prefix_hash=prefix_hash, retained=ranked[:retain], **details,
                cpus=cpus, threads=threads, processes=processes,
                fully_overlapped=sum(v == 0 for v in metrics.get("prefix_exposed", ())),
                latency_ms={key: milliseconds(values) for key, values in metrics.items()},
                slowest_ns={n: by_frame[n] for n in ranked[:4]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--prefix-hash", action="store_true")
    parser.add_argument("--retain-slowest-pairs", type=int, default=0)
    parser.add_argument("--cpus", nargs=3, type=int, metavar=("RECEIVER", "TOP", "BOTTOM"))
    parser.add_argument("--isolated", action="store_true")
    parser.add_argument("--scheduler", action="store_true")
    parser.add_argument("--host-scheduler", action="store_true")
    parser.add_argument("--parallel-hash", action="store_true", help="verify concurrent Host hashing and compression")
    parser.add_argument("--parallel-health", action="store_true")
    args = parser.parse_args()
    print(json.dumps(audit(args.trial, args.prefix_hash, args.retain_slowest_pairs, args.cpus,
                           args.isolated, args.scheduler, args.parallel_health, args.host_scheduler,
                           args.parallel_hash), indent=2))
