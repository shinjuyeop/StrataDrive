"""Inspect continuous Host stop requests and their original physical command parents."""
import argparse
from bisect import bisect_right
import csv
import gzip
import json
import math
from pathlib import Path

from m10_audit_witnessed_stop import frame, wire


def integer_rows(path):
    with path.open() as stream:
        return [{k: int(v) for k, v in row.items()} for row in csv.DictReader(stream)]


def audit(run, wire_report):
    cap = run / "capture"
    def read(name):
        return json.loads((cap/name).read_bytes())
    profile = json.loads((Path(__file__).resolve().parents[1]/"profiles/m10-continuous-stop-host-v1.json").read_bytes())
    renderer = read("paired/renderer/result.json")
    boxes = {r["renderer_frame"]: r for r in renderer["inference"]}
    packets = {r["renderer_frame"]: r for r in wire_report["frames"]}
    original = {r["renderer_frame"]: r for r in read("paired/source.json")["live_visual_comparisons"]}
    requests = integer_rows(cap/"native-stop-requests.csv")
    states = integer_rows(cap/"native-stop-states.csv")
    results = []
    with gzip.open(cap/"trace.jsonl.gz","rt") as stream:
        receipts = [json.loads(line)["receipt"] for line in stream]
    faults = []
    for epoch in (42,43):
        samples = [r for r in receipts if int(r["application"]) == epoch]
        if not samples:
            continue
        protected = [r for r in samples if r["original_actual"]["admitted_actual"]["protection"]]
        if protected:
            selected = int(protected[0]["original_actual"]["native"]["protection_since_ns"])
            full = next((int(r["wall_applied_ns"]) for r in protected
                         if r["original_actual"]["admitted_actual"]["torque_nm"] == 0 and
                         r["original_actual"]["admitted_actual"]["pressure_pa"] >= 1_000_000),None)
            rest = next((int(r["physics_acquisition_end_ns"]) for r in protected
                         if r["physics"]["sleeping"] and r["physics"]["body_forward_velocity_m_s"] == 0 and
                         all(w["solver_omega_rad_s"] == 0 for w in r["physics"]["wheels"])),None)
            faults.append(dict(epoch=epoch,selection_ns=selected,full_brake_ms=(full-selected)/1e6 if full else None,
                              rest_ms=(rest-selected)/1e6 if rest else None))
        roots = [r for r in requests if r["epoch"] == epoch]
        if not roots:
            continue
        first = roots[0]
        timings = [r["service_ns"] for r in roots]
        for i,r in enumerate(roots):
            f = r["renderer_frame"]
            box, packet, visual = boxes[f], packets[f], original[f]
            if "current_state_ns" in r and not (
                    r["received_ns"] == packet["received_ns"] and r["source_witness_ns"] == packet["source_received_ns"]
                    and visual["compared_ns"] <= r["visual_witness_ns"] <= r["service_ns"]
                    and r["current_state_ns"] <= r["service_ns"] < r["current_state_ns"]+100_000_000
                    and r["request_expiry_ns"] <= r["current_state_ns"]+100_000_000):
                raise ValueError("request lacks original visual or live native state")
            if not (packet["epoch"] == epoch and packet["sampled"] and packet["timing"] == "time_eligible"
                    and packet["source_received_ns"] and packet["received_ns"] <= r["service_ns"]
                    and visual["sent"] and visual["outcome"] == "matched" and visual["compared_ns"] <= r["service_ns"]
                    and box["physical_frame"] == r["physical_frame"] and box["original_acquisition_ns"] == r["acquired_ns"]
                    and r["person"] == any(d["class_id"] == 0 for d in box["detections"])
                    and (i or r["person"]) and (not i or roots[i-1]["renderer_frame"] <= f)
                    and r["sequence"] == first["sequence"]+i and r["release"] == first["release"]+i
                    and r["service_ns"] <= r["checked_ns"] < r["request_expiry_ns"] <= r["scene_deadline_ns"]
                    <= r["acquired_ns"] + profile["scene_age_ms"]*1_000_000
                    and r["request_expiry_ns"] <= r["service_ns"] + 60_000_000):
                raise ValueError(f"unverified request {epoch}/{i}")
        before = [r for r in samples if int(r["physics_acquisition_end_ns"]) < timings[0]]
        approach = before[-1]
        pos = lambda r: r["physics"]["body_world_position_m"]
        actual = lambda r: r["original_actual"]["admitted_actual"]
        matches = []
        for r in samples:
            applied = int(r["wall_applied_ns"])
            if applied < timings[0] or not actual(r)["normal"]:
                continue
            native = r["original_actual"]["native"]
            for role in (1,2):
                zone = int(role == 2)
                command = wire(native["commands"][role],zone,role+2,5)
                command.get("IQQQI")
                c = frame(command,role,False)
                if command.get("B") != 1:
                    raise ValueError("missing vehicle parent")
                e,seq,source,expiry,accel,_,_,hold = command.get("IIQQdddB")
                if source < timings[0] or accel > 0 or not hold:
                    continue
                root = roots[bisect_right(timings, source)-1]
                if expiry != min(root["request_expiry_ns"], root["service_ns"]+50_000_001):
                    raise ValueError("parent expiry differs from controller root")
                a = frame(wire(native["actual"][role],zone,7,9),role,True)
                end = max(applied+int(r["model_step_ns"]),int(r["physics_acquisition_end_ns"]))
                if not (e == a["epoch"] == c["epoch"] == epoch and seq == c["causal"] and c["seq"] == a["causal"]
                        and source <= c["source"] <= a["source"] <= applied < end < expiry):
                    raise ValueError("invalid causal identity or expired physical interval")
                matches.append(dict(role=role,applied_ns=applied,root=root["sequence"],vehicle_seq=seq,
                                    command_seq=c["seq"],actual_seq=a["seq"],value=a["value"],target=c["value"]))
        brakes = [m for m in matches if m["role"]==1 and m["value"] > actual(approach)["pressure_pa"]]
        drives = [m for m in matches if m["role"]==2 and m["value"] < actual(approach)["torque_nm"]]
        renewed_roots = {r["sequence"] for r in roots if r["renderer_frame"] != first["renderer_frame"]}
        renewed_brake = next((m for m in brakes if m["root"] in renewed_roots
                              and m["applied_ns"] >= first["scene_deadline_ns"]), None)
        protected = [r for r in samples if actual(r)["protection"] and int(r["wall_applied_ns"]) >= timings[0]]
        protection_ns = next((f["selection_ns"] for f in faults if f["epoch"]==epoch),None)
        next_epoch = next((int(r["wall_applied_ns"]) for r in receipts if int(r["application"])>epoch),2**63)
        phases = {}
        for s in states:
            if timings[0] <= s["now"] < min(next_epoch,protection_ns or next_epoch):
                phases.setdefault(s["state"],s["now"])
        stationary = [r for r in samples if int(r["wall_applied_ns"]) >= timings[0]
                      and not actual(r)["protection"] and abs(r["physics"]["body_forward_velocity_m_s"]) <= .001
                      and all(w["solver_omega_rad_s"]==0 for w in r["physics"]["wheels"])]
        t = timings[0]
        ms = lambda ns: (ns-t)/1e6 if ns is not None else None
        protection_brake = next((int(r["wall_applied_ns"]) for r in protected if actual(r)["torque_nm"]==0 and actual(r)["pressure_pa"]>=1_000_000),None)
        protection_rest = next((int(r["wall_applied_ns"]) for r in protected if r["physics"]["sleeping"] and not r["physics"]["body_forward_velocity_m_s"] and all(w["solver_omega_rad_s"]==0 for w in r["physics"]["wheels"])),None)
        results.append(dict(epoch=epoch,requests=len(roots),unique_exposures=len({r["renderer_frame"] for r in roots}),
            renewed_after_first_scene_expiry=any(r["service_ns"]>=first["scene_deadline_ns"] for r in roots),
            approach_m_s=approach["physics"]["body_forward_velocity_m_s"],displacement_m=math.dist(pos(samples[0]),pos(approach)),
            approach_rear_wheel_mean_rad_s=sum(w["solver_omega_rad_s"] for w in approach["physics"]["wheels"][2:])/2,
            acquisition_to_inference_ms=(boxes[first["renderer_frame"]]["end_ns"]-first["acquired_ns"])/1e6,
            acquisition_to_receive_ms=(packets[first["renderer_frame"]]["received_ns"]-first["acquired_ns"])/1e6,
            acquisition_to_admission_ms=(first["checked_ns"]-first["acquired_ns"])/1e6,
            linked_actuals=len(matches),first_brake=brakes[0] if brakes else None,first_drive=drives[0] if drives else None,
            first_brake_ms=ms(brakes[0]["applied_ns"]) if brakes else None,
            first_renewed_brake_after_scene_expiry_ms=ms(renewed_brake["applied_ns"]) if renewed_brake else None,
            first_renewed_brake_after_scene_expiry=renewed_brake,
            first_normal_rest_ms=ms(int(stationary[0]["physics_acquisition_end_ns"])) if stationary else None,
            phases_from_request_ms={k:ms(v) for k,v in phases.items()},protection_ns=protection_ns,
            protection_to_full_brake_ms=(protection_brake-protection_ns)/1e6 if protection_brake and protection_ns else None,
            protection_to_rest_ms=(protection_rest-protection_ns)/1e6 if protection_rest and protection_ns else None))
    return dict(receipts=len(receipts),first_fault=read("native.json")["first_fault"],sessions=results,protective_responses=faults)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    p.add_argument("wire",type=Path)
    args=p.parse_args()
    print(json.dumps(audit(args.run,json.loads(args.wire.read_bytes())),indent=2))
