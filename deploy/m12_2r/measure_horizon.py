"""Join the original Host/NX records of a 2K S01 wall run, including failed runs."""
import argparse
import hashlib
import json
import math
from pathlib import Path


def require(valid, message):
    if not valid:
        raise ValueError(message)


def lines(path):
    with path.open() as stream:
        yield from map(json.loads, stream)


def distribution(ns):
    data = sorted(ns)
    require(data and data[0] >= 0 and all(math.isfinite(x) for x in data), "invalid duration")
    return {k: round(data[math.ceil(q * len(data)) - 1] / 1e6, 4)
            for k, q in (("p50", .5), ("p95", .95), ("max", 1))}


def join(pairs, observations, transfers):
    times = {k: [] for k in ("callback", "first_send", "verified_ack", "nx_restore_pair",
                             "nx_inference", "nx_metric")}
    fresh = available = previous = previous_source = 0
    for index, (pair, observation, packet) in enumerate(zip(pairs, observations, transfers, strict=True), 1):
        frame, source = pair["frame"], pair["source_ns"]
        require(frame > previous and source > previous_source and packet["seq"] == index and
                all((item["frame"], item["source_ns"]) == (frame, source)
                    for item in (observation, packet)), "exposure mismatch")
        previous, previous_source = frame, source
        require(all(pair[k] == observation[k] for k in
                    ("session", "run", "ego", "rgb_sensor", "depth_sensor", "pair_callback_ns")) and
                (pair["width"], pair["height"], pair["detector_shape"], pair["sampling"]) ==
                (2560, 1536, [960, 576], "horizon-half-v1"), "camera mismatch")
        require(all(pair[k] == packet[k] for k in ("rgb_sha256", "depth_sha256")) and
                all(len(bytes.fromhex(pair[k])) == 32 for k in
                    ("original_color_sha256", "rgb_sha256", "depth_sha256")) and
                observation["model_sha256"] == packet["model_sha256"], "digest mismatch")
        acquired = observation["physics_acquired_end_ns"]
        callback, ack = pair["pair_callback_ns"], observation["ack_ns"]
        # Before the split header, host_send_start_ns denoted compression start.
        send = packet.get("host_first_send_ns")
        if send is None:
            send = packet["host_send_start_ns"] + sum(packet["compress_ns"]) + packet["host_ready_wait_ns"]
        require(acquired and acquired <= callback <= send <= ack, "Host clock order")
        times["callback"].append(callback - acquired)
        times["first_send"].append(send - acquired)
        times["verified_ack"].append(ack - acquired)
        times["nx_restore_pair"].append(packet["rx_to_pair_ns"])
        times["nx_inference"].append(packet["inference_stages_ns"][-1])
        times["nx_metric"].append(packet["nx_metric_ns"])
        fresh += int(observation["fresh"])
        available += int(observation["planner_scene_available"])
    return dict(pairs=len(times["callback"]), fresh=fresh, available=available,
                ms={k: distribution(v) for k, v in times.items()})


def measure(run):
    def load(name):
        return json.loads((run / name).read_bytes())

    active = load("active-plan-audit.json")
    trial = load("trial/result.json")
    require(active["mode"] == "classical" and trial["completed_physics"] == 8000,
            "wrong mode or incomplete run")
    transport = join(lines(run / "trial/shadow-pairs.jsonl"), lines(run / "trial/shadow-observations.jsonl"),
                     load("trial/shadow-transport.json"))
    plans = list(lines(run / "nx/live-plan.jsonl"))
    late = [dict(frame=x["pose"][2] if x["pose"] else None, scene=x["scene"][2] if x["scene"] else None,
                 to_submit_ms=(x["native_submit_ns"]-x["slot"])/1e6,
                 to_decision_ms=(x["native_decision"]-x["slot"])/1e6)
            for x in plans if x["native_decision"] > x["slot"] + 10_000_000]
    inputs = ("trial/result.json", "trial/shadow-pairs.jsonl", "trial/shadow-observations.jsonl",
              "trial/shadow-transport.json", "nx/live-plan.jsonl", "active-plan-audit.json", "stability.json")
    return dict(transport=transport, protected=int(trial["close"]["wall_protected_intervals"]),
                skipped=trial["skipped_wall_releases"], plans=len(plans), late=late,
                controller_requests=active["requests_accepted"], target_band_s=active["longest_active_target_band_s"],
                peak_active_kmh=round(3.6 * active["peak_active_speed_m_s"], 4),
                plateau=active["plateau_verified"], stable=load("stability.json")["passed"],
                sha256={k: hashlib.sha256((run / k).read_bytes()).hexdigest() for k in inputs})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    paths = parser.parse_args().runs
    require(len(set(p.name for p in paths)) == len(paths), "duplicate run")
    print(json.dumps({p.name: measure(p) for p in paths}, allow_nan=False, indent=2))
