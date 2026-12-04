"""Verify frozen M8 test poses, actual NX route inputs and low-speed CARLA tracking."""
import argparse
import csv
import json
import math
import struct
import sys
from pathlib import Path

from audit_integrated import records

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"tests/integration/carla"))
from m8_route_contract import wall_route
from m8_route_oracle import RouteOracle


def audit(run,profile,target):
    definition=wall_route(profile)
    report=json.loads((run/"trial/result.json").read_text())
    normal=json.loads((run/"stability.json").read_text())
    check=dict(stability=normal["passed"])
    check["route_identity"]=all(report["route"][k]==definition[k] for k in report["route"])
    path=RouteOracle(definition)
    projection=[]
    poses={}
    peak_body=peak_wheel=peak_stop=steering=0.
    longest=current=0
    previous=None
    with (run/"trial/trace.jsonl").open() as f:
        for line in f:
            receipt=json.loads(line)["receipt"]
            frame=int(receipt["frame"])
            source=int(receipt["physics_acquisition_begin_ns"])
            pose=tuple(receipt["rear_axle_"+key] for key in ("x_m","y_m","yaw_rad"))
            poses[frame]=(source,pose)
            state=receipt["physics"]
            actual=receipt["original_actual"]["admitted_actual"]
            speed=state["body_forward_velocity_m_s"]
            if actual["normal"]:
                peak_body=max(peak_body,speed)
                peak_wheel=max(peak_wheel,.355*sum(w["solver_omega_rad_s"] for w in state["wheels"][2:])/2)
                steering=max(steering,abs(state["wheels"][0]["set_steer_right_rad"]))
                if frame%5==0:
                    q=path.project(dict(zip(("x_m","y_m","yaw_rad"),pose)),previous)
                    previous=q["progress_m"]
                    projection.append(q)
                    if abs(speed-target)<=.05 and q["route_curvature"]>=.001:current+=1
                    else:current=0
                    longest=max(longest,current)
            elif actual["normal_stop"]:peak_stop=max(peak_stop,abs(speed))
    with (run/"nx/carla-sensors.csv").open() as f:
        bits=int(next(csv.DictReader(f))["lower_bits"])
    lower=bits-(1<<64) if bits>=1<<63 else bits
    observed=set()
    check["wire_pose"]=True
    for (kind,_),_,raw in records(run/"nx/carla-wire.bin",report["binding"]):
        if kind!=3:continue
        frame,source,x,y,yaw=struct.unpack_from(">QQddd",raw,len(raw)-40)
        if poses.get(frame)!=(source,(x,y,yaw)):check["wire_pose"]=False
        observed.add(frame)
    check["all_frames"]=observed==poses.keys()
    with (run/"nx/central-1.events.csv").open() as f:
        events=list(csv.DictReader(f))
    control=[(int(r["value"]),int(r["deadline"])) for r in events if r["event"]=="carla-route-source"]
    check["nx_controller_sources"]=bool(control) and len(control)==sum(r["event"]=="carla-speed-request" for r in events) and all(
        a[0]<b[0] and a[1]<b[1] for a,b in zip(control,control[1:])) and all(
        frame in observed and source==poses[frame][0]+lower for frame,source in control)
    def rank(key,scale):
        values=sorted(abs(q[key])*scale for q in projection)
        return values[math.ceil(len(values)*.95)-1] if values else None
    cross=rank("cross_track_m",1)
    heading=rank("heading_error_rad",180/math.pi)
    check["path"]=cross is not None and cross<=.3 and heading<=3
    curved=definition["map"]=="Town04_Opt"
    check["curve_exposure"]=not curved or (longest>=200 and steering>0)
    overspeed=(max(peak_wheel,peak_body)/target-1)*100
    check["speed"]=overspeed<=10 and peak_stop*3.6<=1
    return dict(passed=all(check.values()),checks=check,controller_releases=len(control),
                samples_20hz=len(projection),target_mps=target,body_peak_mps=peak_body,
                rear_wheel_peak_mps=peak_wheel,overspeed_percent=overspeed,
                cross_track_p95_m=cross,heading_p95_deg=heading,progress_m=previous,
                curved_band_s=longest*.05,maximum_front_steer_rad=steering)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("profile",type=Path)
    parser.add_argument("target",type=float,choices=(.5,1.,2.))
    args=parser.parse_args()
    result=audit(args.run,args.profile,args.target)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["passed"] else 1)
