#!/usr/bin/env python3
"""Check actual CARLA camera, NormalStop roots, physical response and HV-off."""
import argparse
from bisect import bisect_right
import gzip
import hashlib
import json
import math
from pathlib import Path

from audit_m7_1q_native import check, frame, wire
from audit_m8_stop import power_status
from m8_stop_wire import stop_selection
from m7_1p_bridge import DOMAIN

MS = 1000000


def normal_response(row, roots, times, *, roles=(1, 2)):
    """Tie original CAN commands and Actuals to the active perception root."""
    receipt = row["receipt"]
    native = receipt["original_actual"]["native"]
    now = row["native"]["now_ns"]
    end = int(receipt["logical_end_ns"])
    for role in roles:
        zone = int(role == 2)
        command = wire(native["commands"][role], zone, role + 2, 5)
        command.get("IQQQI")
        c = frame(command, role, False)
        check(command.get("B") == 1, "missing original vehicle parent")
        epoch, sequence, source, expiry, acceleration, _, _, hold = command.get("IIQQdddB")
        if source < times[0] or acceleration > 0 or not hold:
            continue
        root = roots[bisect_right(times, source) - 1]
        # Some leaf histories still hold the prior original command. The
        # existing admission checks its authority. Count only its matching Actual.
        actual = frame(wire(native["actual"][role], zone, 7, 9), role, True)
        if c["seq"] != actual["causal"]:
            continue
        check(epoch == c["epoch"] == actual["epoch"] == 42 and c["causal"] == sequence and
              source <= c["source"] <= actual["source"] <= now < end < expiry <= root["expiry_ns"] and
              expiry == min(root["expiry_ns"], root["request_ns"] + 50 * MS + 1),
              "broken original command/Actual/stop root")
        yield {"role": role, "frame": row["frame"], "applied_ns": now,
               "source_frame": root["frame"], "root_sequence": root["sequence"], "value": actual["value"]}


def audit(directory):
    result = json.loads((directory / "result.json").read_text())
    camera = json.loads((directory / "camera.json").read_text())
    server = json.loads((directory.parent / f"server-{directory.name}.json").read_text())
    profile = result["camera_profile"]
    check(result["status"].startswith("PASS") and result["execution_profile"] == "m10-functional-stop-sim-v1"
          and not result["wall_runtime_accepted"] and result["continuous_simulation"]
          and result["speed_terminal"] == "pedestrian-simulation" and not camera["error"],
          "functional scope")
    check(server["server_exit"] == 130 and server["probe_exit"] == 0 and not server.get("forced_stop"),
          "owned runtime shutdown")
    check(result["receipts"] == result["settlements"] == profile["ticks"], "work and physics counts")
    check(camera["sensor_attributes"]["image_size_x"] == "2560" and
          camera["sensor_attributes"]["image_size_y"] == "1536" and
          float(camera["sensor_attributes"]["sensor_tick"]) == profile["sensor_tick_seconds"], "actual registered sensor")
    positions, sources, images, roots, times = {}, {}, {}, [], []
    lease = None
    causal = None
    first_brake = renewed_brake = first_torque_drop = None
    first_stationary = confirmation = handoff = complete = None
    off = None
    normal_hold_intervals = 0
    confirmation_source_span = None
    initial_pressure = initial_torque = None
    tail = []
    wall_dist = []
    with gzip.open(directory / "trace.jsonl.gz", "rt") as trace:
        for i, line in enumerate(trace):
            row = json.loads(line)
            current = row["frame"]
            n = row["native"]
            now = n["now_ns"]
            state = row["vehicle_state"]
            ph = row["physics"]
            check(i == row["index"] and current == int(result["binding"]["frame"]) + i and
                  ph["generation"] == result["binding"]["physics"]["generation"], "epoch/frame continuity")
            if state["valid"]:
                check(state["source_identity"] == "CARLA.ActorSnapshot" and state["timestamp"] ==
                      row["simulation_seconds"] and state["frame"] == current, "original physical snapshot")
                sources[current] = state["timestamp"]
                positions[current] = state["position_ue_m"]
            body = ph["body_forward_velocity_m_s"]
            wheels = [w["solver_omega_rad_s"] for w in ph["wheels"]]
            still = abs(body) <= .001 and all(w == 0 for w in wheels)
            image = row.get("camera_input")
            if image:
                number = image["frame"]
                check(image["barrier_frame"] == current == number + profile["delivery_lag_frames"] and
                      (not images or number == next(reversed(images)) + 10) and
                      sources[number] == image["timestamp"] and image["source_ns"] ==
                      math.floor(image["timestamp"] * 1e9 + .5), "image lineage/cadence")
                check(camera["wall_enable_ns"] < image["callback_wall_ns"] <= image["inference_completed_wall_ns"] <=
                      row["wall_native_end_ns"] and image["state_received_wall_ns"] <= image["inference_completed_wall_ns"],
                      "original monotonic receipt chronology")
                packet = image["native_input"].split()
                check(packet[0] == "CAMERA" and list(map(int, packet[1:14])) == [
                    current, image["state_received_wall_ns"], 42, DOMAIN, 1,
                    number, image["source_ns"], image["source_ns"] + 200 * MS,
                    image["callback_wall_ns"], image["callback_wall_ns"] + 100 * MS,
                    1, 1, 2560
                ] and packet[14:17] == ["1536", camera["model_sha256"], str(len(image["detections"]))],
                      "native input identity and unmodified clocks")
                expected_boxes = [
                    float(v) for detection in image["detections"]
                    for v in (detection["class_id"], detection["score"], *detection["box"])
                ]
                check(list(map(float, packet[17:])) == expected_boxes, "exact boxes at ingress")
                with gzip.open(directory / image["image"], "rb") as original:
                    raw = original.read(2560 * 1536 * 4 + 1)
                check(len(raw) == 2560 * 1536 * 4 and hashlib.sha256(raw).hexdigest() == image["image_sha256"],
                      "original 2K BGRA hash")
                images[number] = image | {"available_ns": now}
                wall_dist.append(image["inference_completed_wall_ns"] - image["callback_wall_ns"])
            terminal = n["speed_terminal"]
            proof = n["native_export"]
            admitted = n["admission"]
            check(not admitted["protection"] and terminal["stop_fault"] == 0 and n["service_mask"] == 255,
                  "original authority and protection state")
            q = n.get("simulation_stop_request")
            if q and (not roots or q != roots[-1]):
                original = images[q["frame"]]
                check(original["source_ns"] == q["source_ns"] and original["available_ns"] <= q["request_ns"] <= now and
                      q["source_ns"] < q["request_ns"] < q["expiry_ns"] ==
                      min(q["request_ns"] + 60 * MS, q["scene_expiry_ns"]) and
                      q["scene_expiry_ns"] == q["source_ns"] + 200 * MS, "request provenance/expiry")
                check(q["sequence"] == len(roots) and (not roots or
                      (q["request_ns"] - times[-1] == 20 * MS and roots[-1]["frame"] <= q["frame"])),
                      "new continuous stop root")
                if not roots:
                    check(any(d["class_id"] == 0 and d["score"] >= .6 for d in original["detections"]),
                          "actual admitted pedestrian")
                    start = next(iter(positions.values()))
                    displacement = math.dist(start, positions[current])
                    check(.5 <= body < 10 / 3.6 and sum(wheels[2:]) / 2 > 1.5 and displacement >= .2 and
                          terminal["trigger_ns"] == q["request_ns"] and admitted["normal"], "actual low-speed approach")
                    approach = {"frame": current, "speed_m_s": body, "displacement_m": displacement}
                roots.append(q)
                times.append(q["request_ns"])
            if not roots and admitted["normal"]:
                initial_pressure, initial_torque = admitted["pressure_pa"], admitted["torque_nm"]
            if roots:
                check(terminal["trigger_ns"] == times[0], "immutable first actual stop request")
                first_stationary = (first_stationary or now) if still else None
                if admitted["normal"] and "receipt" in row:
                    for response in normal_response(row, roots, times):
                        if response["role"] == 1 and response["value"] > initial_pressure:
                            first_brake = first_brake or response
                            if (response["source_frame"] > roots[0]["frame"] and
                                    response["applied_ns"] >= roots[0]["scene_expiry_ns"] and
                                    any(d["class_id"] == 0 for d in images[response["source_frame"]]["detections"])):
                                renewed_brake = renewed_brake or response
                        if response["role"] == 2 and response["value"] < initial_torque:
                            first_torque_drop = first_torque_drop or response
                a = [frame(wire(p, int(j == 2), 7, 9), j, True, require_wheel=False)
                     for j, p in enumerate(proof["actual"])]
                # Independently track original stable standing-hold evidence,
                # using the physical stop plus the published CAN acquisitions.
                if terminal["stop_state"] in (2, 3, 4) and still and a[2]["wheel_valid"] and (
                        a[2]["wheel"] <= .01 and abs(a[2]["value"]) <= .1 and 100000 <= a[1]["value"] <= 101000):
                    oldest = min(a[1]["source"], a[2]["source"], a[2]["wheel_source"])
                    tail.append(oldest)
                elif not confirmation:
                    tail.clear()
                if n["stop_confirmation_ns"] and not confirmation:
                    confirmation = n["stop_confirmation_ns"]
                    witnessed = [source for source in tail if source <= confirmation]
                    confirmation_source_span = max(witnessed) - min(witnessed) if witnessed else 0
                    check(still and first_stationary is not None and
                          confirmation - first_stationary >= 60 * MS and
                          confirmation_source_span >= 60 * MS, "60ms stationary evidence")
                if admitted["normal_stop"]:
                    check(still and confirmation and n["stop_handoff_ns"] >= confirmation,
                          "stationary acknowledged handoff")
                    end = int(row["receipt"]["logical_end_ns"]) if "receipt" in row else now + 10 * MS
                    lease = stop_selection(proof, a, now, lease, causal, end=end)
                    normal_hold_intervals += int("receipt" in row)
                    handoff = handoff or n["stop_handoff_ns"]
                    check(n["stop_handoff_ns"] == handoff, "original handoff time")
                elif admitted["normal"]:
                    causal = [value["causal"] for value in a]
                if terminal["stop_state"] == 5:
                    check(still and handoff and terminal["power_off"], "physical stop and controller Complete")
                    power = power_status(terminal["power_status"], now)
                    check(power["off"], "original CAN evidence of HV-off")
                    if complete is None:
                        complete, off = now, power
    check(len(images) == camera["inferred_frames"] and len(images) >= 80 and len(roots) > 1 and
          first_brake and renewed_brake and first_torque_drop and confirmation and complete and
          0 <= first_brake["applied_ns"] - times[0] <= 230 * MS and
          0 < complete - handoff <= 2000 * MS and 0 < confirmation - times[0] <= 5000 * MS,
          "missing response, renewed brake or terminal evidence")
    check(normal_hold_intervals == result["normal_hold_intervals"], "physical StopLease hold coverage")
    check(len(images) == 1 + (current - profile["delivery_lag_frames"] - next(iter(images))) // 10,
          "uninterrupted original 10 Hz observations")
    check(any(q["frame"] > roots[0]["frame"] and q["request_ns"] >= roots[0]["scene_expiry_ns"] for q in roots),
          "new controller root after the first exposure expires")
    check(first_stationary and first_stationary <= confirmation and now - complete >= 1000 * MS and
          math.dist(positions[current], positions[current - 100]) <= .001, "continued final physical rest")
    return {
        "status": "PASS_M10_SIMULATION_CLOSED_LOOP", "profile": profile, "camera": camera,
        "physics_intervals": result["receipts"], "ev_settlements": result["settlements"],
        "actual_source_frames": len(images), "stop_requests": len(roots),
        "distinct_stop_source_frames": len({q["frame"] for q in roots}),
        "scene_age_at_request_ns_max": max(q["request_ns"] - q["source_ns"] for q in roots),
        "approach": approach, "first_request": roots[0], "first_brake": first_brake,
        "first_torque_drop": first_torque_drop, "renewed_brake_after_first_expiry": renewed_brake,
        "physical_stop_ns": first_stationary, "confirmation_ns": confirmation,
        "confirmation_source_span_ns": confirmation_source_span,
        "normal_hold_intervals": normal_hold_intervals,
        "handoff_ns": handoff, "complete_ns": complete, "power_off": off,
        "callback_to_inference_end_wall_ms_max": max(wall_dist) / MS,
        "wall_realtime_accepted": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(audit(args.directory), indent=2) + "\n")
