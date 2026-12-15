"""Audit loss on this run's private Host/NX Plant, including physical stop and hold."""
import argparse
import csv
import json
import math
from pathlib import Path

from audit_integrated import proof_bytes, records
from bounded_clock import ClockError
from clock_profile import Profile


def bus_detection(run, rejected_or_down, detected):
    """Order the real bus event and Host selection using a shared original packet."""
    binding=json.loads((run/"trial/result.json").read_text())["binding"]
    previous=None
    last=None
    for key,arrival,raw in records(run/"trial/native-wire.bin",binding):
        if key[0]!=4:continue
        if arrival>detected:break
        previous,last=last,(key,arrival,raw)
    if not previous or not last:return None
    observed,flags,_,_=proof_bytes(last[2])
    previous_flags=proof_bytes(previous[2])[1]
    # The steering service/credit bit falls immediately after a healthy packet.
    if previous_flags[2:]!=(255,255,255) or flags[2]&4 or observed<rejected_or_down:return None
    for key,_,raw in records(run/"nx/carla-wire.bin",binding):
        if key==last[0] and raw==last[2]:
            return dict(sequence=key[1],nx_action_completed_ns=rejected_or_down,nx_observed_ns=observed,
                        host_packet_received_ns=last[1],host_detected_ns=detected)
    return None


def component_injection(run, rows):
    nx=run/"nx"
    fixture=json.loads((nx/"result.json").read_text())
    case=fixture["case"]
    causal_after=None
    if (nx/"sensor-loss.csv").exists():
        with (nx/"sensor-loss.csv").open() as stream:
            rec,=csv.DictReader(stream)
        name=rec["fault"]
        if name not in ("wheel","hv"):
            raise ValueError("unknown sensor loss")
        begin=end=int(rec["injected_nx_ns"])
    elif case in ("central-stop","zone-stop","leaf-stop"):
        action=fixture["injected_leaf" if case=="leaf-stop" else "injected_crash"]
        begin,end=action["ns"],action["returned_ns"]
        name=action.get("role",action.get("name"))+"-stop"
    elif case=="socketcan-bus-loss":
        name=case
        begin,end=fixture["bus_down_begin_ns"],fixture["bus_down_end_ns"]
        if not fixture["socketcan_bus_loss"]["pass"]:raise ValueError("missing actual SocketCAN loss")
        causal_after=end
    elif case=="socketcan-crc":
        with (nx/"front-1.transport.csv").open() as f:
            trace=list(csv.DictReader(f))
        injected,=[r for r in trace if r["event"]=="socketcan-crc-injected"]
        begin=int(injected["ns"])
        end=next(int(r["ns"]) for r in trace if r["event"]=="socketcan-command-sent"
                 and (r["peer"],r["token"])==(injected["peer"],injected["token"]))
        with (nx/"front-1-steering.transport.csv").open() as f:
            leaf=[r for r in csv.DictReader(f) if (r["epoch"],r["token"],r["original_source"])==
                  (injected["epoch"],injected["token"],injected["original_source"])]
        received,=[int(r["ns"]) for r in leaf if r["event"]=="socketcan-command-received"]
        rejected,=[int(r["ns"]) for r in leaf if r["event"]=="leaf-completed" and r["decision"]=="-1"]
        if not end<=received<=rejected:raise ValueError("missing causal Leaf rejection")
        causal_after=rejected
        name=case
    elif case=="service-withdraw":
        with (nx/"front-1.events.csv").open() as f:
            events={r["event"]:int(r["ns"]) for r in csv.DictReader(f) if r["event"].startswith("service-withdraw-")}
        begin,end=events["service-withdraw-begin"],events["service-withdraw-return"]
        name=case
    else:raise ValueError("missing component injection")
    if (nx/"carla-clock.csv").is_file():
        clock = Profile(run).bridge
        left = right = None
        for row in rows:
            host = int(row["physics_acquisition_end_ns"])
            try:
                low, high = clock.bounds(host)
            except ClockError:
                continue
            if high < begin:
                left = host
            if low > end:
                right = host
                break
        if left is None or right is None:
            raise ValueError("no certified clock bracket for component injection")
        earliest = clock.inverse(begin, left, right, True)
        latest = clock.inverse(end, left, right, False)
    else:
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
    detected=int(event["detected_host_ns"])
    chain=bus_detection(run,causal_after,detected) if causal_after is not None else None
    return name,earliest,latest,detected,motion,chain


def active_link(run, rows, binding, rec, motion):
    from audit_active_boundary import central_requests, learned_command
    trial = run / "trial"
    if ((run / "planner-authority-profile.txt").read_text().strip() != "learned" or
            rec["fault"] != "link" or (trial / "imu-loss.csv").exists() or (run / "sensor-loss.txt").exists()):
        raise ValueError("expected a single private Plant interruption during Learned Active SIL")
    with (trial / "native-detection.csv").open() as stream:
        detection, = csv.DictReader(stream)
    with (trial / "native-first-boundary.csv").open() as stream:
        boundary, = csv.DictReader(stream)
    first = int(rec["frame"])
    last = int(boundary["last_frame"])
    if (detection["detected_host_ns"] != rec["detected_ns"] or
            boundary["predicate"] not in ("Plant_trip", "NX_authority") or
            int(motion["physics_acquisition_end_ns"]) > int(rec["injected_ns"]) or
            not first <= last < int(rows[-1]["frame"]) or
            not all(int(r["frame"]) == int(binding["frame"]) + i for i, r in enumerate(rows, 1))):
        raise ValueError("unbound private Plant interruption")
    return dict(injected_frame=first, last_normal=last, trigger=boundary["predicate"],
                **learned_command(motion, binding, central_requests(run, binding)))


def audit(run, *, imu_loss=None, learned_link=False):
    trial = run / "trial"
    joint=json.loads((run/"integrated-audit.json").read_text())
    report=json.loads((trial/"result.json").read_text())
    limits=json.loads((Path(__file__).resolve().parents[2]/"profiles/m6_sil_response_v1.json").read_text())
    with (trial/"trace.jsonl").open() as stream:
        rows=[json.loads(line)["receipt"] for line in stream]
    chain=None
    expected_ticks=800
    extras={}
    if learned_link and (imu_loss is not None or not (trial/"native-injection.csv").is_file()):
        raise ValueError("missing or ambiguous private Plant link injection")
    if imu_loss is not None:
        from audit_imu_loss import evidence
        after,expected_ticks=imu_loss
        name="imu"
        injected,latest,detected,motion,info=evidence(run, report["binding"], rows, after, expected_ticks)
        extras["imu_loss"]=info
    elif (trial/"native-injection.csv").exists():
        with (trial/"native-injection.csv").open() as f:
            rec,=csv.DictReader(f)
        name=rec["fault"]
        injected=latest=int(rec["injected_ns"])
        detected=int(rec["detected_ns"])
        motion=next(r for r in rows if int(r["frame"])==int(rec["frame"]))
        if learned_link:
            expected_ticks=2950
            extras["learned_link"]=active_link(run, rows, report["binding"], rec, motion)
    else:
        name,injected,latest,detected,motion,chain=component_injection(run,rows)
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
                detected=injected<=detected<=injected+limits["loss_detection_ns"] and
                         (bool(chain) if name.startswith("socketcan-") else latest<=detected),
                selected=0<=selected-detected<=limits["local_selection_ns"],
                response=selected<=torque<=pressure<=selected+limits["selection_to_observed_complete_ns"],
                latched=len(local)==int(rows[-1]["frame"])-int(local[0]["frame"])+1 and all(zero(r) for r in local),
                stop_hold=len(tail)==100 and all(stopped(r) and all(r["physics"][k]==tail[-1]["physics"][k]
                          for k in ("body_world_position_m","body_quaternion_xyzw")) for r in tail),
                physical=joint["physics"]["frames"]==report["completed_physics"]==expected_ticks and report["skipped_wall_releases"]==0,
                ev=joint["physics"]["journal"]=="PASS" and joint["physics"]["expired"]==0,
                authority=joint["original_packet_comparison"]=="PASS" and joint["nx_normal_intervals"]>=50)
    start_pos=motion["physics"]["body_world_position_m"]
    history=[r["physics"]["body_world_position_m"] for r in rows if int(motion["frame"])<int(r["frame"])
             and int(r["physics_acquisition_end_ns"])<=first_stop]
    distance=sum(math.dist(a,b) for a,b in zip([start_pos,*history],history))
    final_open=int(rows[-1]["coil_bits"]) & 7 == 0
    terminal=False
    if (trial/'native-end.csv').exists() and (run/'nx/plant.json').exists():
        with (trial/'native-end.csv').open() as stream:
            end,=csv.DictReader(stream)
        nx=json.loads((run/'nx/plant.json').read_text())
        terminal=bool(nx['pass'] and int(end['frame'])==int(end['durable'])==nx['durable_frame']==int(rows[-1]['frame'])
                      and int(end['count'])==nx['sensor_frames']==len(rows)
                      and int(end['ack_ns'])>=int(end['sent_ns'])>0)
    if name in ('wheel','hv','coil'):
        from runtime_verdict import drive_contract
        contract=drive_contract(run)
        fixture=json.loads((run/'nx/result.json').read_text())
        processes=fixture["processes"]
        leaf_ends=[json.loads(path.read_text()) for path in (run/'nx').glob('*-1-*.end.json')]
        exits_ok=({p["role"] for p in processes}=={"plant","central","front","rear"}
                  and len(leaf_ends)==5 and all(end["closed_ns"]>0 for end in leaf_ends)
                  and not fixture["forced_cleanup"]
                  and all(p["exit"]==0 for p in processes))
        expected=run/'sensor-loss.txt'
        if expected.exists() and expected.read_text().strip()!=name:
            raise ValueError("observed sensor loss differs from requested injection")
        with (run/'nx/carla-sensors.csv').open() as stream:
            final_sample=next(reversed(list(csv.DictReader(stream))))
        from audit_terminal_power import audit as audit_power
        lifecycle = audit_power(run, local, report["binding"])
        hv_off = lifecycle["verified"] and 0 <= float(final_sample['bus_v']) <= 30
        extras['terminal_power'] = lifecycle
        extras['sensor_loss_qualification'] = dict(final_nx_bus_v=float(final_sample['bus_v']), drive_contract=contract, parent_exits_and_leaf_end_records=exits_ok, physical_response=all(checks.values()),
            final_contactors_open=final_open, matching_end_ack=terminal,
            confirmed_hv_off=hv_off, complete=all(checks.values()) and final_open and hv_off and terminal and report['native_exit']==0 and exits_ok and bool(contract))
    return dict(stop_distance_from_motion_sample_m=distance, **extras,
                final_contactors_open=final_open,
                passed=extras.get('sensor_loss_qualification', {}).get('complete', all(checks.values())),fault=name,checks=checks,physical_speed_mps=motion["physics"]["body_forward_velocity_m_s"],
                causal_bus_observation=chain,injection_latest_host_ns=latest,
                injection_ns=injected,detection_ns=detected,authority_closed_and_protect_selected_ns=selected,
                first_zero_wheel_torque_ns=torque,first_1mpa_at_zero_ns=pressure,first_stopped_ns=first_stop,
                protected_physics=len(local),stationary_physics=sum(stopped(r) for r in local),
                exits=json.loads((run/"exits.json").read_text()),host_plant_exit=report["native_exit"])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    fault=p.add_mutually_exclusive_group()
    fault.add_argument("--imu-loss", type=int, nargs=2, metavar=("AFTER_CALLBACKS", "TICKS"),
                       help="verify an intentional common IMU loss during Learned Active SIL")
    fault.add_argument("--learned-link", action="store_true",
                       help="verify a private Plant disconnect in the 2950-tick Learned Active fixture")
    args=p.parse_args()
    run=args.run
    try:
        result=audit(run, imu_loss=args.imu_loss, learned_link=args.learned_link)
    except (ValueError, FileNotFoundError, StopIteration) as error:
        requested=run/"sensor-loss.txt"
        if not requested.exists():
            raise
        result=dict(passed=False, requested=requested.read_text().strip(),
                    audit_error=str(error) or type(error).__name__)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["passed"] else 1)
