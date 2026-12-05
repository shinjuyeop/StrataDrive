"""Compare CARLA normal longitudinal response and replay observed Central speed requests."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean

from audit_integrated import frame, nx_wire


def report(run, target, kp, ki):
    with (run / "nx/carla-sensors.csv").open() as stream:
        offsets = {int(r["frame"]): int(r["lower_bits"]) for r in csv.DictReader(stream)}
    with (run / "nx/central-1.events.csv").open() as stream:
        requests = [r for r in csv.DictReader(stream) if r["event"] == "carla-speed-request"]
    if not requests:
        raise ValueError("no Central speed requests")
    wheels, roots, motion = {}, {}, []
    with (run / "trial/trace.jsonl").open() as stream:
        for line in stream:
            receipt = json.loads(line)["receipt"]
            number = int(receipt["frame"])
            state = receipt["physics"]
            left, right = (w["solver_omega_rad_s"] * .355 for w in state["wheels"][2:])
            wheel = (left + right) / 2
            if number in offsets:
                lo = offsets[number]
                if lo >= 1 << 63:
                    lo -= 1 << 64
                source = int(receipt["physics_acquisition_begin_ns"]) + lo
                wheels[source] = math.floor(max(0., wheel) / .355 * 100 + .5) * .01 * .355
            actual = receipt["original_actual"]["admitted_actual"]
            if not actual["normal"]:
                continue
            native = receipt["original_actual"]["native"]
            cmd = nx_wire(native["commands"][2], 1, 4, 5)
            cmd.get("IQQQI")
            drive = frame(cmd, 2, False)
            cmd.get("B")
            _, seq, issued, _, accel, *_ = cmd.get("IIQQdddB")
            roots[seq, issued] = accel
            motion.append(dict(frame=number, time_ns=int(receipt["wall_applied_ns"]),
                               nx=int(receipt["nx_apply_earliest_ns"]), body=state["body_forward_velocity_m_s"],
                               rear=wheel, left_minus_right=left-right, torque=actual["torque_nm"],
                               pressure=actual["pressure_pa"], drive_command=drive["value"],
                               root=seq, issued=issued, accel=accel))
    if not motion:
        raise ValueError("no normal physics receipts")
    peak = max(motion, key=lambda r: max(r["body"], r["rear"]))
    replay = {}
    last = integral = 0.
    matches = comparable = slew = amplitude = 0
    # The derived request uses a new logical release every 20 ms. Its original
    # expiry can be capped by the dependency. Use the first physical root's
    # (sequence, issue time) to recover the release origin, then join by both.
    first_seq, first_ns = min(roots)
    origin = first_ns - first_seq * 20_000_000
    missing = 0
    for seq, request in enumerate(requests):
        speed = wheels.get(int(request["value"]))
        if speed is None:
            missing += 1
            break  # State after a missing release cannot be reconstructed.
        error = target - speed
        proportional = kp * error
        raw = proportional + integral
        bounded = min(2., max(-5., raw))
        output = max(last-.04, min(last+.04, bounded))
        slew += output != bounded
        amplitude += bounded != raw
        issue = origin + seq * 20_000_000
        recorded = roots.get((seq, issue))
        if recorded is not None:
            comparable += 1
            matches += abs(recorded-output) < 1e-9
        if seq == peak["root"] and issue == peak["issued"]:
            replay = dict(rear_feedback_mps=speed, proportional=proportional, integral_before_step=integral,
                          calculated_accel=output, recorded_accel=recorded)
        if (raw-output)*error <= 0:
            integral += ki*error*.02
        last = output
    until = int(requests[-1]["ns"])
    drive = [r for r in motion if r["nx"] <= until]
    def first_above(threshold):
        return next((r["frame"] for r in drive if r["body"] >= target*threshold), None)
    low, high = first_above(.1), first_above(.9)
    # Every comparison uses the physical 10 ms grid. Stop demand ends the
    # settling interval. Peak checks above include every normal physical row.
    last_outside = max((i for i,r in enumerate(drive) if abs(r["body"]-target)>.05*target), default=-1)
    settled = drive[last_outside+1:] if drive else []
    if len(settled) < 100:
        settled = []
    band, best = [], []
    for r in drive:
        if abs(r["body"]-target) <= .05:
            band.append(r["body"])
        else:
            if len(band)>len(best): best=band
            band=[]
    if len(band)>len(best): best=band
    accelerations=[(b["body"]-a["body"])*100 for a,b in zip(motion,motion[1:]) if b["frame"]==a["frame"]+1]
    return dict(peak=peak, peak_time_s=(peak["frame"]-motion[0]["frame"])*.01,
                overshoot_percent=(max(peak["body"],peak["rear"])/target-1)*100,
                rise_10_90_s=(high-low)*.01 if low is not None and high is not None else None,
                settling_5pct_s=(settled[0]["frame"]-motion[0]["frame"])*.01 if settled else None,
                band_body_mae=mean(abs(v-target) for v in best) if best else None,
                band_body_peak_to_peak=max(best)-min(best) if best else None,
                settled_body_peak_to_peak=max(r["body"] for r in settled)-min(r["body"] for r in settled) if settled else None,
                body_accel_max=max(accelerations,default=None), body_accel_min=min(accelerations,default=None),
                requests=len(requests), first_missing_source=bool(missing), comparable_roots=comparable,
                matched_roots=matches, slew_limited_steps=slew, amplitude_limited_steps=amplitude,
                peak_replay=replay)


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path)
    p.add_argument("--target",type=float,default=.5)
    p.add_argument("--profile",choices=("reference","wall"),required=True)
    a=p.parse_args()
    gains=(1., .2) if a.profile=="reference" else (1.4, .08)
    print(json.dumps(report(a.run,a.target,*gains),indent=2))
