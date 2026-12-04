"""Advance verified CARLA protection with the original Host Plant after loss."""

import json
import math
import os
from pathlib import Path
import struct
import time

from audit_m7_1r_work import f32, validate

import receipt_ledger


def wait_sample(path):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        try:
            return json.loads(path.read_bytes())
        except FileNotFoundError:
            time.sleep(.002)
    raise TimeoutError("independent Host protective sample")


def run(guard, ledger, last, rpc, output, detected_ns):
    previous = {"receipt": last}
    original = last["original_actual"]
    retired_source = original["native"]["observed_ns"]
    retired_expiry = original["admitted_actual"]["exclusive_expiry_ns"]
    protect_key = os.environ["STRATADRIVE_M12_PROTECT_KEY"]
    initial_speed = last["physics"]["body_forward_velocity_m_s"]
    if not original["admitted_actual"]["normal"] or not math.isfinite(initial_speed) or initial_speed <= .2:
        raise ValueError("independent protection requires original normal motion")
    brake = None
    first = None
    hold = 0
    settled = 0
    try:
        with (output / "host-protection.jsonl").open("x") as evidence:
            for _ in range(300):
                frame = int(last["frame"]) + 1
                begin = int(last["simulation_end_seconds"] * 1e9 + .5)
                request = guard / f"request-{frame}.bin"
                receipt_ledger._publish(guard, request, struct.pack(">QQ", frame, begin))
                sample = wait_sample(guard / f"sample-{frame}.json")
                if (sample["frame"], sample["begin_ns"]) != (frame, begin):
                    raise ValueError("independent Host sample identity")
                command = dict(frame=str(frame), application=last["application"],
                               sample_ns=str(sample["sample_ns"]), angle_rad=sample["angle_rad"],
                               pressure_pa=sample["pressure_pa"], retired_source_ns=retired_source,
                               retired_expiry_ns=retired_expiry)
                if first is None:
                    denied = rpc("stage_host_protection", record=False, **command)
                    if denied["ok"] or denied["reason"] != "host_protection_authority" or denied["latched"]:
                        raise ValueError("protection capability was not enforced")
                staged = rpc("stage_host_protection", record=False, protect_key=protect_key, **command)
                if not staged["ok"]:
                    raise ValueError(staged["reason"])
                if first is None:
                    first = dict(frame=frame, source_ns=begin, wall_ns=time.monotonic_ns())
                receipt_ledger.intent(ledger, frame, staged["ticket"], begin)
                advance = rpc("advance", record=False, ticket=staged["ticket"], protect_key=protect_key)
                if not advance["ok"]:
                    raise ValueError(advance["reason"])
                deadline = time.monotonic() + 5
                while True:
                    state = rpc("receipt", record=False)
                    current = state.get("receipt", {})
                    if state["latched"] or time.monotonic() >= deadline:
                        raise RuntimeError("missing protected physics receipt")
                    if current.get("ticket") == staged["ticket"]:
                        break
                    time.sleep(.001)
                applied = current["original_actual"]["admitted_actual"]
                if (int(current["frame"]) != frame
                        or current["source_identity"] != "host-local-protective-actuator-response"
                        or any(current[k] != last[k] for k in ("actor", "session", "run", "application",
                                                                "physics_generation"))
                        or applied["normal"] or not applied["protection"] or applied["torque_nm"]):
                    raise ValueError("local protective receipt provenance")
                row = dict(receipt=current, sample=sample, observed_wall_ns=time.monotonic_ns())
                validate(row, previous)
                wheel = sum(q["solver_omega_rad_s"] for q in last["physics"]["wheels"][2:]) / 2
                receipt_ledger.record(ledger, current, begin, wheel, dict(applied, empty=False), False, f32)
                ack = receipt_ledger.wait_ack(ledger, current)
                receipt_ledger.acknowledge_carla(rpc, current, ack)
                row["ev_ack"] = ack
                if settled == 0:
                    denied = rpc("stage_native", record=False, frame=str(frame + 1), native=original["native"])
                    if denied["ok"] or denied["latched"]:
                        raise ValueError("old normal proof after independent protection")
                    row["retired_normal_rejected"] = denied["reason"]
                evidence.write(json.dumps(row, separators=(",", ":")) + "\n")
                evidence.flush()
                settled += 1
                previous, last = row, current
                speed = current["physics"]["body_forward_velocity_m_s"]
                if not math.isfinite(speed):
                    raise ValueError("protected speed is not finite")
                if brake is None and applied["pressure_pa"] >= 1_000_000:
                    brake = dict(frame=frame, source_ns=begin, wall_ns=row["observed_wall_ns"])
                hold = hold + 1 if brake and abs(speed) <= .05 else 0
                if hold == 10:
                    if int(ack["end_ns"]) < int(retired_expiry):
                        raise ValueError("prior normal validity did not expire during protected motion")
                    denied = rpc("stage_native", record=False, frame=str(frame + 1), native=original["native"])
                    if denied["ok"] or denied["latched"]:
                        raise ValueError("old normal proof after physical stop")
                    return dict(passed=True, detected_wall_ns=detected_ns, first=first, brake=brake,
                                settled=settled, stopped_frame=frame, stopped_wall_ns=row["observed_wall_ns"],
                                stopped_source_ns=int(ack["end_ns"]), initial_speed_mps=initial_speed,
                                final_speed_mps=speed, retired_source_ns=int(retired_source),
                                retired_expiry_ns=int(retired_expiry))
        raise RuntimeError("independent protection did not reach a physical stop")
    finally:
        (guard / "complete").touch()
