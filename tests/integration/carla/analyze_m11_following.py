#!/usr/bin/env python3
"""Compare causal F04 plans, controller requests and original CARLA response."""
import argparse
from bisect import bisect_left
import json
from pathlib import Path

from audit_m7_1q_native import frame, wire
from evidence_io import json_rows


MS = 1_000_000


def efforts(proof):
    result = {}
    for role, zone, name in ((1, 0, "friction_pa"), (2, 1, "drive_nm")):
        packets = proof.get("commands", [])
        if len(packets) <= role or not packets[role]:
            continue
        cmd = wire(packets[role], zone, role+2, 5)
        cmd.get("IQQQI")
        command = frame(cmd, role, False)
        actual = frame(wire(proof["actual"][role], zone, 7, 9), role, True)
        if actual["causal"] == command["seq"]:
            result[name] = dict(requested=command["value"], actual=actual["value"], controller_sequence=command["causal"],
                                command_ns=command["source"], actual_ns=actual["source"])
    return result


def read_run(run):
    trial = run / "trial"
    truth = {row["frame"]: row for row in json_rows(run / "audit/evaluation-only.jsonl")}
    observations = list(json_rows(trial / "metric-pairs.jsonl"))
    barrier = [row["barrier_source_ns"] for row in observations]
    controls, releases, learned, physical = {}, {}, {}, []
    classical_origins = {}
    applied, allocations = {}, {}
    first_protection = first_fallback = None
    learned_selected = False
    for row in json_rows(trial / "trace.jsonl"):
        native = row["native"]
        now = native["now_ns"]
        if release := native.get("classical"):
            releases[release["release_ns"]] = release
            if candidate := release["candidate"]:
                classical_origins[candidate["sequence"]] = release["release_ns"]
        if candidate := native.get("learned_shadow"):
            learned[candidate["release_ns"]] = candidate
        if supervisor := native.get("plan_supervisor"):
            if supervisor["authority"] == 2:
                learned_selected = True
            if supervisor["authority"] == 1 and learned_selected and first_fallback is None:
                first_fallback = supervisor
            if supervisor["authority"] == 3 and first_protection is None:
                first_protection = supervisor
        report = truth[row["frame"]]
        receipt = row.get("receipt", {}).get("original_actual", {})
        actual = receipt.get("admitted_actual", {})
        measured_relative = None if report["target_speed"] is None else report["target_speed"]-report["speed"]
        sample = dict(ns=now, t=report["t"], gap=report["gap"], progress=report["progress"],
                      relative_mps=measured_relative, speed=report["speed"],
                      drive_actual_nm=actual.get("torque_nm"), friction_actual_pa=actual.get("pressure_pa"),
                      normal=bool(actual.get("normal")))
        physical.append(sample)
        if actual.get("normal"):
            for role, effort in efforts(receipt["native"]).items():
                applied.setdefault(effort["controller_sequence"],{}).setdefault(role,dict(effort,applied_ns=now))
        if allocation := native.get("allocation_selection"):
            allocations.setdefault(allocation["request_sequence"],allocation)
        if control := native.get("speed_control"):
            stamp = control["release_ns"]
            if stamp in controls:
                continue
            selected = native.get("plan_request")
            if selected:
                desired = selected["target_mps"]
                release_ns = selected["release_ns"]
            else:
                release_ns = classical_origins.get(native.get("classical_control", [0])[0])
                plan = releases.get(release_ns, {}).get("candidate")
                desired = None
                if plan and release_ns<=stamp<plan["expiry_ns"]:
                    trajectory=plan["trajectory"]
                    x=1+(stamp-release_ns)/(100*MS)
                    i=int(x)
                    desired=min(plan["target_mps"],trajectory[i][3]+(x-i)*(trajectory[i+1][3]-trajectory[i][3]))
            controls[stamp] = dict(sample, release_ns=release_ns, desired=desired,sequence=control["sequence"],
                governor=control["target_mps"], pi=control["acceleration_mps2"], integral=control["integral"],
                wheel_speed=control["speed_mps"], saturation_used=native["saturation_used"],
                brake_saturation_used=native["braking_saturation_used"])
    for control in controls.values():
        allocation=allocations.get(control["sequence"],{})
        effort=applied.get(control["sequence"],{})
        control.update(propulsion_requested_nm=allocation.get("requested_propulsion_nm"),
            braking_requested_nm=allocation.get("requested_braking_nm"),
            drive_actual_nm=effort.get("drive_nm",{}).get("actual"),
            friction_actual_pa=effort.get("friction_pa",{}).get("actual"),selected=effort)
    timestamps = [row["ns"] for row in physical]
    for event in (first_fallback, first_protection):
        if event is not None:
            event["t"]=(event["decision_ns"]-timestamps[0])/1e9
    releases_out = []
    for instant, release in sorted(releases.items()):
        limits, scene = release["limits"], release["scene"]
        if not limits[9] or not scene:
            continue
        p = physical[min(len(physical)-1, bisect_left(timestamps, instant))]
        if p["speed"] < .3 or p["gap"] is None:
            continue
        raw = learned.get(instant, {})
        original = [tuple(raw["raw"][i:i+4]) for i in range(0, 84, 4)] if "raw" in raw else None
        trajectory = raw.get("adjusted") or original
        classical = release["candidate"]
        control = next((controls[t] for t in (instant,instant+10*MS,instant+20*MS,instant+30*MS)
                        if t in controls and controls[t]["release_ns"]==instant), None)
        after = physical[min(len(physical)-1, bisect_left(timestamps, p["ns"]+200*MS))]
        next_pair = bisect_left(barrier, instant+1)
        next_progress = None
        if next_pair < len(barrier):
            next_row = physical[min(len(physical)-1, bisect_left(timestamps, barrier[next_pair]))]
            next_progress = next_row["progress"]-p["progress"]
        def speeds(points):
            if points is None:
                return None
            v = [points[i][3] for i in range(3)]
            return dict(velocity=v, acceleration=[(b-a)*10 for a,b in zip(v, v[1:])])
        releases_out.append(dict(p, release_ns=instant, clear_m=limits[4], obstacle_gap_m=limits[5],
            stop_distance_m=limits[7], margin_m=min(limits[4:6])-limits[7]-1,
            metric_lead_mps=limits[8], scene_age_ms=(instant-scene["stamp"][3])/MS,
            next_barrier_progress_m=next_progress, speed_delta_after_200ms=after["speed"]-p["speed"],
            classical=speeds(classical["trajectory"] if classical else None),
            learned_raw=speeds(original), learned_final=speeds(trajectory), learned_status=raw.get("status"),
            control=control))
    return dict(releases=releases_out, controls=list(controls.values()), physical=physical,
                first_fallback=first_fallback, first_protection=first_protection)


def closest(rows, reference):
    # Require the candidate to come from the closing phase. Scale each
    # coordinate so time and the post-stop return of a gap cannot determine it.
    return min((r for r in rows if r["relative_mps"] is not None and r["relative_mps"] < -.2), key=lambda r:
               ((r["gap"]-reference["gap"])/.10)**2+
               ((r["relative_mps"]-reference["relative_mps"])/.10)**2+
               ((r["margin_m"]-reference["margin_m"])/.15)**2)


def summarize(runs):
    output = {}
    for name, run in runs.items():
        rows = run["releases"]
        physical = run["physical"]
        brake = next((physical[i] for i in range(len(physical)-9) if physical[i]["t"]>=8.5 and
                      all(r["normal"] and (r["friction_actual_pa"] or 0)>=30_000 for r in physical[i:i+10])), None)
        baseline = [r for r in rows if r["t"]>=8.5 and (not run["first_protection"] or
                    r["ns"] < run["first_protection"]["decision_ns"])]
        reference = min((r for r in rows if r["relative_mps"] is not None),
                        key=lambda r: abs(r["gap"]-5.45)+abs(r["relative_mps"]+1))
        match = {label: closest(other["releases"], reference) for label,other in runs.items()}
        first_decel = next((r for r in rows if r["t"]>=8.5 and r["learned_status"] in (None,10) and
                           (velocity:=(r["learned_final"] or r["classical"])) and
                           velocity["velocity"][0]-velocity["velocity"][2]>=.06), None)
        output[name] = dict(first_fallback=run["first_fallback"], first_protection=run["first_protection"],
            first_plan_v2_reduction_ge_006=first_decel, first_sustained_friction_actual=brake,
            min_release_margin_m=min((r["margin_m"] for r in baseline),default=None),
            samples_at_time={str(t):min(rows,key=lambda r:abs(r["t"]-t)) for t in (8.8,9.2,9.6,9.8,10.,10.6,11.)},
            matched_state=match)
    return output


def plot(runs, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure,axes=plt.subplots(3,2,figsize=(11,8),layout="constrained")
    for name,run in runs.items():
        r,c,p=run["releases"],run["controls"],run["physical"]
        color=axes[0,0].plot([x["t"] for x in p],[x["speed"] for x in p],label=name)[0].get_color()
        axes[0,1].plot([x["t"] for x in c],[x["governor"] for x in c],color=color)
        axes[1,0].plot([x["t"] for x in c],[x["pi"] for x in c],color=color)
        axes[1,1].plot([x["t"] for x in p],[None if x["friction_actual_pa"] is None else x["friction_actual_pa"]/1000 for x in p],color=color)
        axes[2,0].plot([x["t"] for x in p],[x["gap"] for x in p],color=color)
        axes[2,1].plot([x["t"] for x in r],[x["margin_m"] for x in r],color=color)
    for ax,title in zip(axes.flat,("Physical speed (m/s)","Governed target (m/s)","SpeedPI (m/s²)",
                                "Friction Actual (kPa)","GT gap (m)","Release stopping margin (m)")):
        ax.set(title=title,xlabel="Simulation time (s)",xlim=(8,21))
        ax.grid(alpha=.25)
    axes[0,0].axhline(1,color="#555",linestyle=":",linewidth=.8,label="Lead speed")
    axes[0,0].legend(fontsize=8)
    axes[1,1].set_yscale("symlog",linthresh=20)
    axes[1,1].set_yticks([0,20,100,200,1000],labels=["0","20","100","200","1000"])
    for gap in (1,5):
        axes[2,0].axhline(gap,color="#555",linestyle=":",linewidth=.8)
    axes[2,1].axhline(0,color="black",linewidth=.6)
    figure.savefig(output,dpi=135)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs",nargs="+",help="LABEL=RUN, with its audit/evaluation-only.jsonl")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--plot",type=Path)
    args=parser.parse_args()
    runs={}
    for item in args.runs:
        name,path=item.split("=",1)
        runs[name]=read_run(Path(path))
    args.output.write_text(json.dumps(summarize(runs),indent=2)+"\n")
    if args.plot:
        plot(runs,args.plot)


if __name__=="__main__":
    main()
