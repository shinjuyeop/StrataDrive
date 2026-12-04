"""Audit loss on this run's private Host/NX Plant, including physical stop and hold."""
import argparse
import csv
import json
from pathlib import Path


def component_injection(run, rows):
    nx=run/"nx"
    fixture=json.loads((nx/"result.json").read_text())
    case=fixture["case"]
    if case in ("central-stop","zone-stop","leaf-stop"):
        action=fixture["injected_leaf" if case=="leaf-stop" else "injected_crash"]
        begin,end=action["ns"],action["returned_ns"]
        name=action.get("role",action.get("name"))+"-stop"
    elif case=="socketcan-bus-loss":
        name=case
        begin,end=fixture["bus_down_begin_ns"],fixture["bus_down_end_ns"]
    elif case=="socketcan-crc":
        with (nx/"front-1.transport.csv").open() as f:
            trace=list(csv.DictReader(f))
        injected,=[r for r in trace if r["event"]=="socketcan-crc-injected"]
        begin=int(injected["ns"])
        end=next(int(r["ns"]) for r in trace if r["event"]=="socketcan-command-sent"
                 and (r["peer"],r["token"])==(injected["peer"],injected["token"]))
        name=case
    elif case=="service-withdraw":
        with (nx/"front-1.events.csv").open() as f:
            events={r["event"]:int(r["ns"]) for r in csv.DictReader(f) if r["event"].startswith("service-withdraw-")}
        begin,end=events["service-withdraw-begin"],events["service-withdraw-return"]
        name=case
    else:raise ValueError("missing component injection")
    with (nx/"carla-sensors.csv").open() as f:
        bounds={(int(r["lower_bits"]),int(r["upper_bits"])) for r in csv.DictReader(f)}
    (lo,hi),=bounds
    def signed(x):return x-(1<<64) if x>=1<<63 else x
    earliest,latest=begin-signed(hi),end-signed(lo)
    if begin>end or earliest>latest:raise ValueError("invalid injection interval")
    motion=next(r for r in reversed(rows) if int(r["physics_acquisition_end_ns"])<=earliest)
    if earliest-int(motion["physics_acquisition_end_ns"])>20000000:raise ValueError("no recent physical receipt at injection")
    with (run/"trial/native-detection.csv").open() as f:
        event,=csv.DictReader(f)
    return name,earliest,latest,int(event["detected_host_ns"]),motion


def audit(run):
    trial = run / "trial"
    joint=json.loads((run/"integrated-audit.json").read_text())
    report=json.loads((trial/"result.json").read_text())
    limits=json.loads((Path(__file__).resolve().parents[2]/"profiles/m6_sil_response_v1.json").read_text())
    with (trial/"trace.jsonl").open() as stream:
        rows=[json.loads(line)["receipt"] for line in stream]
    if (trial/"native-injection.csv").exists():
        with (trial/"native-injection.csv").open() as f:
            rec,=csv.DictReader(f)
        name=rec["fault"]
        injected=latest=int(rec["injected_ns"])
        detected=int(rec["detected_ns"])
        motion=next(r for r in rows if int(r["frame"])==int(rec["frame"]))
    else:
        name,injected,latest,detected,motion=component_injection(run,rows)
    local=[r for r in rows if "host_protection_selected_ns" in r["original_actual"]]
    if not local:raise ValueError("no Host protective physics")
    selected=int(local[0]["original_actual"]["host_protection_selected_ns"])
    def zero(r):
        return all(abs(w["set_drive_nm"])<=limits["torque_tolerance_nm"] for w in r["physics"]["wheels"])
    def stopped(r):
        p=r["physics"]
        return p["sleeping"] and all(v==0 for k in ("com_velocity_world_m_s","angular_velocity_world_rad_s") for v in p[k]) and all(w["solver_omega_rad_s"]==0 for w in p["wheels"])
    torque=next(int(r["wall_applied_ns"]) for r in local if zero(r))
    pressure=next(int(r["wall_applied_ns"]) for r in local if zero(r) and
                  r["original_actual"]["admitted_actual"]["pressure_pa"]>=limits["brake_floor_pa"])
    first_stop=next(int(r["physics_acquisition_end_ns"]) for r in local if stopped(r))
    tail=local[-100:]
    checks=dict(moving=motion["original_actual"]["admitted_actual"]["normal"] and
                motion["original_actual"]["admitted_actual"]["torque_nm"]>10 and motion["physics"]["body_forward_velocity_m_s"]>0.05,
                detected=latest<=detected<=injected+limits["loss_detection_ns"],
                selected=0<=selected-detected<=limits["local_selection_ns"],
                response=selected<=torque<=pressure<=selected+limits["selection_to_observed_complete_ns"],
                latched=len(local)==int(rows[-1]["frame"])-int(local[0]["frame"])+1 and all(zero(r) for r in local),
                stop_hold=len(tail)==100 and all(stopped(r) and all(r["physics"][k]==tail[-1]["physics"][k]
                          for k in ("body_world_position_m","body_quaternion_xyzw")) for r in tail),
                physical=joint["physics"]["frames"]==report["completed_physics"]==800 and report["skipped_wall_releases"]==0,
                ev=joint["physics"]["journal"]=="PASS" and joint["physics"]["expired"]==0,
                authority=joint["original_packet_comparison"]=="PASS" and joint["nx_normal_intervals"]>=50)
    return dict(passed=all(checks.values()),fault=name,checks=checks,physical_speed_mps=motion["physics"]["body_forward_velocity_m_s"],
                injection_latest_host_ns=latest,
                injection_ns=injected,detection_ns=detected,authority_closed_and_protect_selected_ns=selected,
                first_zero_wheel_torque_ns=torque,first_1mpa_at_zero_ns=pressure,first_stopped_ns=first_stop,
                protected_physics=len(local),stationary_physics=sum(stopped(r) for r in local),
                exits=json.loads((run/"exits.json").read_text()),host_plant_exit=report["native_exit"])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    result=audit(p.parse_args().run)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["passed"] else 1)
