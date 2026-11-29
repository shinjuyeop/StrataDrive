"""Correlate live source-channel loss, native protection, admitted actuator output and rest."""
import argparse
import csv
import gzip
import json
from pathlib import Path


def audit(run, wire, physical):
    root = run / "capture"
    read = lambda name: json.loads((root / name).read_bytes())
    result = read("result.json")
    fault = result["fault_request"]
    loss = read("native-source-protection.json")
    if not (result["fault"] == fault["kind"] == "physical-source-loss"
            and physical["status"] == "PASS_CASE_ONLY" and physical["stable_last100_pose"]
            and physical["first_fault"] == read("native.json")["first_fault"] == "physical scene source transport lost"):
        raise ValueError("registered physical failure and protective stop required")
    cut, observed, request = fault["wall_ns"], loss["source_fault_ns"], loss["protection_service_ns"]
    with (root / "native.csv").open() as stream:
        jobs = list(csv.DictReader(stream))
    selection = next(int(r["protection"]) for r in jobs if int(r["protection"]))
    first_job = next(int(r["now"]) for r in jobs if int(r["now"]) >= observed)
    if not (cut <= observed <= request == first_job <= selection and fault["normal_before"] > 50):
        raise ValueError("protection request was not on the first native service after actual source loss")
    before = first = brake = rest = None
    with gzip.open(root / "trace.jsonl.gz", "rt") as stream:
        for line in stream:
            r = json.loads(line)["receipt"]
            actual = r["original_actual"]["admitted_actual"]
            applied = int(r["wall_applied_ns"])
            speed = r["physics"]["body_forward_velocity_m_s"]
            if applied < cut:
                before = (speed, actual["torque_nm"], actual["normal"])
            if applied < selection:
                continue
            if actual["protection"]:
                if first is None:
                    first = applied
                if abs(actual["torque_nm"]) <= 0.1 and actual["pressure_pa"] >= 900_000 and brake is None:
                    brake = applied
            elif first is not None and actual["normal"]:
                raise ValueError("normal vehicle authority reopened during the failed session")
            if first is not None and r["physics"]["sleeping"] and speed == 0 and rest is None:
                rest = int(r["physics_acquisition_end_ns"])
    after = [r for r in wire["frames"] if r["received_ns"] > observed and r["timing"] != "outside_control"]
    if not (before and before[0] > 0 and before[1] > 0 and before[2] and first and brake and rest
            and after and not any(r["source_received_ns"] or r["visual_received_ns"] for r in after)):
        raise ValueError("missing pre-fault drive, physical brake/stop or post-loss detector evidence")
    return dict(scope="Live moving Host SIL, physical scene witness transport shutdown while detector stays connected.",
                cut_ns=cut, native_eof_ns=observed, request_ns=request, protection_selected_ns=selection,
                before_speed_m_s=before[0], before_torque_nm=before[1],
                cut_to_native_ms=(observed-cut)/1e6, cut_to_protective_actual_ms=(first-cut)/1e6,
                cut_to_zero_torque_and_brake_ms=(brake-cut)/1e6, cut_to_rest_ms=(rest-cut)/1e6,
                after_loss_boxes=len(after), after_loss_nonempty=sum(r["detections"]>0 for r in after),
                physical_intervals=physical["receipts"], protected_intervals=physical["protection"],
                stable_last_100=physical["stable_last100_pose"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "wire", "physical", "output"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    result = audit(a.run, json.loads(a.wire.read_bytes()), json.loads(a.physical.read_bytes()))
    with a.output.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
