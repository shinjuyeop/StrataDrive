"""Check the first late Host ACK against the actual NX scene deadline.

The Host trigger retains a pair of exposures. Only the original offered plan
and the next independent Metric completion can establish a replacement gap.
"""
import argparse
import hashlib
import json
from pathlib import Path

from audit_active_plan import rows
from audit_integrated import require


def first_crossing(observations):
    previous = None
    for row in observations:
        if previous and row["ack_ns"] >= previous["physics_acquired_end_ns"] + 200_000_000:
            return previous, row
        previous = row if row.get("physics_acquired_end_ns") and row.get("planner_scene_available") else None
    return ()


def stage(observation, wire, folder):
    n, source = observation["frame"], observation["source_ns"]
    require((wire["frame"], wire["source_ns"]) == (n, source), "camera identity changed")
    scene = wire["nx_metric"]
    if scene["accepted"]:
        require((scene["frame"], scene["source_ns"]) == (n, source), "wrong Metric original")
    capture, callback = observation["physics_acquired_end_ns"], observation["pair_callback_ns"]
    start, ack = wire["host_send_start_ns"], observation["ack_ns"]
    ready = start + sum(wire["compress_ns"])
    wait = wire.get("host_ready_wait_ns", 0)
    require(capture and capture <= callback <= start <= ready <= ready + wait <= ready + wait + wire["send_ns"] <= ack
            and start + wire["start_to_ack_ns"] == ack, "bad Host exposure timing")
    require(wire["nx_begin_ns"] <= wire["nx_inference_end_ns"] <= wire["nx_result_ns"]
            <= wire["nx_metric_end_ns"] - wire["nx_metric_ns"], "bad NX timing")
    result = dict(frame=n, source_ns=source, acquired_ns=capture, ack_ns=ack,
                  nx_accepted=scene["accepted"], nx_metric_end_ns=wire["nx_metric_end_ns"],
                  rgb_bytes=wire["rgb_bytes"], depth_bytes=wire["depth_bytes"],
                  ms=dict(capture_to_callback=(callback-capture)/1e6, callback_to_transport=(start-callback)/1e6,
                          compression=(ready-start)/1e6, ready_wait=wait/1e6, transmit_and_barrier=wire["send_ns"]/1e6,
                          receive_to_rgb=wire["rx_to_rgb_ready_ns"]/1e6, inference=wire["inference_stages_ns"][-1]/1e6,
                          metric=wire["nx_metric_ns"]/1e6, capture_to_ack=(ack-capture)/1e6))
    if folder:
        prep, parts = observation["host_preparation"], wire["host_compression"]
        require(prep["tid"] == parts["rgb"]["tid"], "camera preparation owner changed")
        for name, interval, lo, hi in (("prepare", prep, callback, start), ("rgb", parts["rgb"], start, ready),
                                        ("depth", parts["depth"], start, ready)):
            require(lo <= interval["begin_ns"] <= interval["end_ns"] <= hi
                    and interval["cpu_ns"] >= 0, "invalid camera thread timing")
            result[name] = interval
        for kind in ("rgb", "depth"):
            raw = (folder / f"{n}-{kind}.bgra").read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            require(len(raw) == 960 * 576 * 4 and digest == wire[kind+"_sha256"], "wrong retained image")
            result[kind+"_sha256"] = digest
    return result


def audit(run, retained=False):
    trial = run / "trial"
    folder = trial / "replacement-pairs"
    window = first_crossing(rows(trial / "shadow-observations.jsonl"))
    if not window:
        require(not folder.exists(), "unexpected replacement evidence")
        return dict(crossing=None)
    prior, current = window
    require(prior["run"] == current["run"] and prior["frame"] < current["frame"], "unrelated exposures")
    first, second = (o["frame"] for o in window)
    wire = json.loads((trial / "shadow-transport.json").read_text())
    pair = [w for w in wire if first <= w["frame"] <= second]
    require(len(pair) == 2 and pair[1]["seq"] == pair[0]["seq"]+1, "nonadjacent transport")
    if retained or folder.exists():
        require({p.name for p in folder.glob("*.bgra")} ==
                {f"{n}-{k}.bgra" for n in (first, second) for k in ("rgb", "depth")}, "missing or extra pair")
    old, new = [stage(o, w, folder if folder.exists() else None) for o, w in zip(window, pair)]
    result = dict(crossing=[old, new], retained=folder.exists(),
                  host_ack_after_prior_capture_ns=current["ack_ns"]-prior["physics_acquired_end_ns"],
                  scene_deadline_ns=None, replacement_margin_ns=None)
    for plan in rows(run / "nx/live-plan.jsonl"):
        ref = plan.get("active_reference")
        if not ref or not plan["active_offered"] or plan["scene"][2] != first:
            continue
        require(plan["run"] == prior["run"] and old["nx_accepted"] and
                plan["native_metric_ack"] == [first, prior["source_ns"], True, old["nx_metric_end_ns"]]
                and plan["scene"][3] == ref[8] and ref[9]-ref[8] == 200_000_000 and
                ref[8] <= old["nx_metric_end_ns"] <= ref[3] < ref[4] <= ref[9], "unbound prior scene")
        require(result["scene_deadline_ns"] in (None, ref[9]), "prior scene lifetime changed")
        result["scene_deadline_ns"] = ref[9]
        if new["nx_accepted"]:
            result["replacement_margin_ns"] = ref[9] - new["nx_metric_end_ns"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--require-retained", action="store_true", help="check both images when an ACK crosses")
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.require_retained), indent=2, allow_nan=False))
