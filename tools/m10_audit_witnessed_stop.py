"""Join a native stop admission, its original exposure, both clocks and CARLA Actuals."""
import argparse
import csv
import gzip
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests/integration/carla"))
from audit_m7_wall_carla import wire, frame


def stop_actual(receipt, role, stop):
    """Decode the physical brake or drive Actual back to the normal stop parent."""
    native=receipt["original_actual"]["native"]
    zone=0 if role==1 else 1
    packet=wire(native["commands"][role],zone,role+2,5)
    packet.get("IQQQI")
    command=frame(packet,role,False)
    if packet.get("B")!=1:
        raise ValueError("actuator command has no vehicle request")
    epoch,seq,source,expiry,accel,_,_,hold=packet.get("IIQQdddB")
    # NormalStop also bounds descendants by the 50 ms upstream source rule.
    expected_expiry=min(stop["expires_ns"],stop["accepted_ns"]+50_000_001)
    if epoch!=stop["epoch"] or expiry!=expected_expiry or source<stop["accepted_ns"] or accel>0 or not hold:
        return None
    actual=frame(wire(native["actual"][role],zone,7,9),role,True)
    applied=int(receipt["wall_applied_ns"])
    end=max(applied+int(receipt["model_step_ns"]),int(receipt["physics_acquisition_end_ns"]))
    if not (command["epoch"]==actual["epoch"]==epoch and actual["causal"]==command["seq"] and
            command["causal"]==seq and applied<end<expiry):
        raise ValueError("normal stop parent, Actual or whole-interval expiry")
    return dict(applied_ns=applied,interval_end_ns=end,parent_seq=seq,source_ns=source,expiry_ns=expiry,
                role="brake" if role==1 else "drive",target=command["value"],actual=actual["value"])


def audit(run, packets, physical, epoch_to_check=42):
    cap=run/"capture"
    def read(name):
        return json.loads((cap/name).read_bytes())
    def check(condition, message):
        if not condition:
            raise ValueError(message)
    handover=read("native-rejoin.json") if (cap/"native-rejoin.json").exists() else None
    stop=read("native-pedestrian-stop.json" if epoch_to_check==42 else "native-rejoined-stop.json")
    server=json.loads((run/"server.json").read_bytes())
    check(server.get("pedestrian_stop") and server["camera_period_ms"]==100 and stop, "missing 10 Hz native stop admission")
    f=stop["renderer_frame"]
    renderer=read("paired/renderer/result.json")
    boxes=next(r for r in renderer["inference"] if r["renderer_frame"]==f)
    image=next(r for r in renderer["mapped"] if r["renderer_frame"]==f)
    packet=next(r for r in packets["frames"] if r["renderer_frame"]==f)
    verdict=next(r for r in read("paired/source.json")["live_visual_comparisons"] if r["renderer_frame"]==f)
    expected=read("paired/catalog.json")["binding"]
    actual_ns=stop["accepted_ns"];expiry=stop["expires_ns"]
    check(any(d["class_id"]==0 for d in boxes["detections"]) and packet["sampled"] and
          packet["timing"]=="time_eligible" and packet["source_received_ns"]<=packet["received_ns"]<=actual_ns and
          verdict["sent"] and verdict["outcome"]=="matched" and
          expected["epoch"]==42 and stop["epoch"]==epoch_to_check==packet.get("epoch",42) and
          (epoch_to_check==42 or handover and handover["committed_ns"]<stop["acquired_ns"]) and image["physical_frame"]==stop["physical_frame"]==verdict["physical_frame"] and
          image["scene_sha256"]==verdict["scene_sha256"] and image["physical_source_ns"]==stop["source_ns"] and
          image["original_acquisition_begin_ns"]==stop["acquired_ns"] and
          boxes["callback_ns"]==stop["callback_ns"] and verdict["compared_ns"]<=actual_ns,
          "stop lacks original registered pedestrian and pose witnesses")
    with (cap/"native-render-releases.csv").open() as stream:
        release=next(r for r in csv.DictReader(stream) if int(r["sequence"])==stop["release"])
    check(int(release["service_begin_ns"])==actual_ns and int(release["renderer_frame"])==f and
          actual_ns<=stop["checked_ns"]<=int(release["checked_ns"])<expiry and
          expiry==min(stop[k] for k in ("acquired_ns","callback_ns","state_received_ns"))+100_000_000,
          "admitted result did not survive its original control service")
    with (cap/"native-perception.jsonl").open() as stream:
        state=next(s for line in stream if (s:=json.loads(line)["perception"])["observed_wall_ns"]==int(release["state_poll_ns"]))
    check(state["initialized"] and not state["state_fault"] and not state["disconnected"] and
          state["state_received_wall_ns"]==stop["state_received_ns"] and
          0<=state["state_source_ns"]-stop["source_ns"]<100_000_000, "release state and original source deadline")
    with (cap/"native.csv").open() as stream:
        jobs=list(csv.DictReader(stream))
    selection=next(int(row["protection"]) for row in jobs if int(row["protection"])>=actual_ns)
    expired_job=next(j for j in jobs if int(j["now"])>=actual_ns and
                     (int(j["now"])>=expiry or int(j["energy_end"])>=stop["source_ns"]+100_000_000))
    check(selection==int(expired_job["now"]),"protection must select at the first original expired service")
    before=brake=rest=renewed=None
    parent_actuals=[]
    epochs={}
    session_normal={}
    first_ack=peak_motion=None
    with gzip.open(cap/"trace.jsonl.gz","rt") as stream:
        for line in stream:
            r=json.loads(line)["receipt"]
            epoch=int(r["application"])
            applied=int(r["wall_applied_ns"])
            data=r["original_actual"]
            actual=data["admitted_actual"]
            if actual["normal"]:
                session_normal[epoch]=session_normal.get(epoch,0)+1
            if epoch==43 and first_ack is None and int(data["native"]["release_mask"])==255:
                first_ack=dict(enable_ns=int(data["native"]["enable_ns"]),frame=int(r["frame"]),
                               release=data["native"]["release"])
            speed=r["physics"]["body_forward_velocity_m_s"]
            epochs[epoch]=epochs.get(epoch,0)+1
            if epoch==43 and actual["normal"] and actual["torque_nm"]>0 and speed>0:
                if peak_motion is None or speed>peak_motion["speed_m_s"]:
                    peak_motion=dict(applied_ns=applied,frame=int(r["frame"]),speed_m_s=speed,torque_nm=actual["torque_nm"],
                                     rear_wheels_rad_s=[w["solver_omega_rad_s"] for w in r["physics"]["wheels"][2:]],
                                     position_m=r["physics"]["body_world_position_m"])
            if epoch==epoch_to_check and applied<actual_ns:
                before=dict(speed_m_s=speed,torque_nm=actual["torque_nm"],pressure_pa=actual["pressure_pa"],normal=actual["normal"])
            elif epoch==epoch_to_check and applied>=actual_ns and actual["normal"]:
                for role in (1,2):
                    linked=stop_actual(r,role,stop)
                    if linked:parent_actuals.append(linked)
            if epoch==epoch_to_check and applied>=selection and actual["protection"]:
                if brake is None and actual["torque_nm"]==0 and actual["pressure_pa"]>=900000:
                    brake=applied
                if rest is None and r["physics"]["sleeping"] and speed==0:rest=applied
            if epoch==43 and actual["normal"] and actual["torque_nm"]>0 and speed>.1 and renewed is None:
                renewed=dict(applied_ns=applied,speed_m_s=speed,torque_nm=actual["torque_nm"])
    check(before and before["normal"] and before["speed_m_s"]>0 and brake and rest,"missing approach, brake or stop")
    check(actual_ns<selection<=brake and selection<=rest,"control, protection and physical response order")
    moved_again=bool(renewed and handover and first_ack and rest<=handover["request_ns"]<=handover["barrier_ns"]
                     <=handover["committed_ns"]<=first_ack["enable_ns"]<renewed["applied_ns"])
    changed=any((a["role"]=="brake" and a["actual"]>before["pressure_pa"]) or
                (a["role"]=="drive" and a["actual"]<before["torque_nm"]) for a in parent_actuals)
    report=dict(actor=read("result.json")["binding"]["actor"],epoch=epoch_to_check,renderer_frame=f,release=stop["release"],
                scene_sha256=image["scene_sha256"],boxes=boxes["detections"],admission=stop,
                checked_age_ms=(stop["checked_ns"]-stop["acquired_ns"])/1e6,approach=before,normal_stop_actuals=parent_actuals,
                first_fault=read("native.json")["first_fault"],selection_ns=selection,
                selection_minus_wall_expiry_ms=(selection-expiry)/1e6,brake_after_selection_ms=(brake-selection)/1e6,
                rest_after_selection_ms=(rest-selection)/1e6,physical=physical["status"],intervals_by_epoch=epochs,
                normal_intervals_by_epoch=session_normal,rejoined_ack=first_ack,
                handover=handover,rejoined_peak_normal_motion=peak_motion,resumed_motion_over_0_1_m_s=renewed,reached_0_1_m_s_after_init=moved_again,
                normal_actuation_before_expiry=changed)
    if epoch_to_check==42:
        second_path=cap/"native-rejoined-stop.json"
        if second_path.exists() and json.loads(second_path.read_bytes()):
            second=audit(run,packets,physical,43)
            report["rejoined_response"]={k:second[k] for k in ("epoch","renderer_frame","release","scene_sha256","boxes",
                "admission","checked_age_ms","approach","normal_stop_actuals","normal_actuation_before_expiry",
                "selection_ns","selection_minus_wall_expiry_ms","brake_after_selection_ms","rest_after_selection_ms")}
        report["recovered_normal_control"]=bool(physical["status"]=="PASS_CASE_ONLY" and handover and first_ack and peak_motion
            and rest<=handover["request_ns"]<=handover["barrier_ns"]<=handover["committed_ns"]<=first_ack["enable_ns"]<peak_motion["applied_ns"]
            and all(rate>.1 for rate in peak_motion["rear_wheels_rad_s"]))
        any_normal_response=changed or report.get("rejoined_response",{}).get("normal_actuation_before_expiry",False)
        report["complete"]=bool(server["status"]=="EXECUTED_REQUIRES_AUDIT" and
                                report["recovered_normal_control"] and any_normal_response)
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("run","packets","physical","output"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    result=audit(args.run,json.loads(args.packets.read_bytes()),json.loads(args.physical.read_bytes()))
    with args.output.open("x") as stream:
        json.dump(result,stream,indent=2,allow_nan=False);stream.write("\n")
