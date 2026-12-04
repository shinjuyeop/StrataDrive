"""Check the moving three-lane observer cut in Host monotonic time, including physical stop."""
import argparse
import json
import math
from pathlib import Path
from audit_wall import require


def audit(run, physics):
    trial = run / "trial"
    summary = json.loads(physics.read_text())
    cut = int((run / "cut-ns").read_text())
    moving = int((run / "bridge/moving").read_text())
    report = json.loads((trial / "result.json").read_text())
    require(report["fault_request"]["wall_ns"] == cut and moving <= cut, "fault identity")
    require(summary["status"] == "PASS_CASE_ONLY" and summary["stable_last100_pose"] and
            summary["first_fault"] == "Host original wheel return expired", "physical protection verification")
    times = {}
    normal_before = None
    selected = None
    with (trial / "trace.jsonl").open() as stream:
        for line in stream:
            receipt = json.loads(line)["receipt"]
            source = receipt["original_actual"]
            current = source["admitted_actual"]
            ns = int(receipt["wall_applied_ns"])
            if current["normal"] and ns <= cut:
                normal_before = receipt
            if not current["protection"]:
                continue
            onset = int(source["native"]["protection_since_ns"])
            require(cut <= onset <= ns and selected in (None, onset), "protection source")
            selected = onset
            times.setdefault("first_protected_physics", ns)
            if abs(current["torque_nm"]) <= 1:
                times.setdefault("zero_drive", ns)
            if current["pressure_pa"] >= 1_000_000:
                times.setdefault("brake_1mpa", ns)
    require(normal_before and selected and len(times) == 3, "missing moving-to-protection evidence")
    v = math.sqrt(sum(x*x for x in normal_before["physics"]["com_velocity_world_m_s"]))
    require(v > .1, "physical car already stationary")
    times["selection"] = selected
    times["natural_stop"] = selected + summary["first_natural_stop_after_selection_ns"]
    return dict(fault="three observational SSH lanes", speed_before_mps=v, final_stationary_intervals=100,
                from_cut_ms={key:(value-cut)/1e6 for key,value in times.items()},
                normal_authority="Host M7 research fixture", physical_frames=summary["receipts"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("physics_audit", type=Path)
    args = p.parse_args()
    print(json.dumps(audit(args.run, args.physics_audit), indent=2))
