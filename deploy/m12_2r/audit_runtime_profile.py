"""Audit the declared bounded M12 profile without modifying strict verdicts."""
import argparse
import csv
from itertools import pairwise
import json
import math
from pathlib import Path
from applied_source_age import measure as source_latency

CONTROL_NS = 10_000_000
MONITOR_NS = 8_000_000
NATIVE_PERIOD_NS = 2_000_000
STEP_NS = 10_000_000
PHYSICS_MAX_NS = 25_000_000
WATCHES = {
    "central-1.native", "front-1.native", "rear-1.native", "plant-1.native",
    "front-1-brake", "front-1-steering", "rear-1-bms", "rear-1-drive", "rear-1-power",
}


def read(path):
    return json.loads(path.read_text())


def distribution(values):
    values = sorted(values)
    if not values:
        return None
    return dict(count=len(values), p95=values[math.ceil(.95 * len(values)) - 1],
                p99=values[math.ceil(.99 * len(values)) - 1], max=values[-1])


def physical(run, report):
    steps, acquisitions, requests, speeds, torques, steering = [], [], [], [], [], []
    band, longest_band = [], []
    with (run / "trial/trace.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)["receipt"]
            actual = row["original_actual"]["admitted_actual"]
            steps.append(int(row["wall_applied_ns"]))
            acquisitions.append(int(row["physics_acquisition_end_ns"]))
            speed = row["physics"]["body_forward_velocity_m_s"]
            if actual["normal"] and abs(speed - .5) <= .05:
                band.append(abs(speed - .5))
            else:
                if len(band) > len(longest_band):
                    longest_band = band
                band = []
            if actual["normal"]:
                speeds.append(speed)
                torques.append(actual["torque_nm"])
                steering.append(row["physics"]["wheels"][0]["set_steer_right_rad"])
                if row.get("wall_stage_admission_ns"):
                    requests.append(steps[-1] - int(row["wall_stage_admission_ns"]))
    longest_band = max(band, longest_band, key=len)
    gaps = [b - a for a, b in pairwise(steps)]
    acquisition_gaps = [b - a for a, b in pairwise(acquisitions)]
    run_length = most = 0
    for gap in gaps:
        run_length = run_length + 1 if gap > 15_000_000 else 0
        most = max(most, run_length)
    rtf = len(gaps) * STEP_NS / (steps[-1] - steps[0]) if gaps and steps[-1] > steps[0] else 0
    skips = report["skipped_wall_releases"]
    qualified = (len(steps) == report["completed_physics"] and gaps and
                 all(0 < gap <= PHYSICS_MAX_NS for gap in gaps + acquisition_gaps) and
                 .97 <= rtf <= 1.03 and 0 <= skips <= len(steps) // 200 and most <= 1)
    return dict(passed=bool(qualified), frames=len(steps), skipped=skips, real_time_factor=rtf,
                wall_interval_ns=distribution(gaps), acquisition_interval_ns=distribution(acquisition_gaps),
                consecutive_intervals_over_15ms=most, staging_to_actuation_ns=distribution(requests),
                speed_error_abs_mps=distribution(abs(v - .5) for v in speeds),
                longest_band_speed_error_abs_mps=distribution(longest_band), speed_peak_mps=max(speeds, default=None),
                torque_delta_abs_nm=distribution(abs(b-a) for a,b in pairwise(torques)),
                steering_delta_abs_rad=distribution(abs(b-a) for a,b in pairwise(steering)))


def watches(run):
    results = {}
    for prefix in sorted(WATCHES):
        def file(suffix):
            return run / "nx" / (prefix + suffix)
        if not file(".continuity.json").is_file() or not file(".watch.csv").is_file():
            continue
        policy, status = read(file(".continuity.json")), read(file(".watch.json"))
        start, end = status["origin"] + 100_000_000, min(status["stop"], status["quiesced"])
        rows = {"owner": [], "monitor": []}
        with file(".watch.csv").open() as stream:
            for row in csv.DictReader(stream):
                name = "monitor" if int(row["owner"]) == 9 else "owner"
                release, due, started, complete = (int(row[key]) for key in ("release", "deadline", "start", "end"))
                if start <= release and due <= end:
                    rows[name].append((release, due, started, complete))
        details = {}
        valid = (policy["profile"] == "bounded-v1" and policy["owner_limit_ns"] == CONTROL_NS
                 and policy["monitor_limit_ns"] == MONITOR_NS)
        healthy = not (status["fault_ns"] or policy["owner_gap_deadline_ns"] or policy["monitor_gap_deadline_ns"])
        expected = list(range(start, end - 4_000_000 + 1, NATIVE_PERIOD_NS))
        for role, limit in (("owner", CONTROL_NS), ("monitor", MONITOR_NS)):
            ticks = [complete for _, _, _, complete in rows[role] if complete]
            gaps = [b-a for a,b in pairwise([start, *ticks])]
            valid &= bool(ticks) and [release for release, _, _, _ in rows[role]] == expected
            healthy &= bool(gaps) and all(0 <= gap < limit for gap in gaps)
            details[role] = dict(completions=len(ticks), target_4ms_misses=sum(
                not release <= started <= complete <= due for release, due, started, complete in rows[role]),
                start_from_release_ns=distribution(started - release for release, _, started, _ in rows[role] if started),
                completion_from_release_ns=distribution(complete - release for release, _, _, complete in rows[role] if complete),
                completion_gap_ns=distribution(gaps))
        results[prefix] = dict(valid=valid, healthy=valid and healthy, fault_ns=status["fault_ns"],
                               fault_deadline_ns=status["fault_deadline"],
                               owner_gap_deadline_ns=policy["owner_gap_deadline_ns"],
                               monitor_gap_deadline_ns=policy["monitor_gap_deadline_ns"], **details)
    return results


def audit(run):
    if (run / "timing-profile.txt").read_text().strip() != "bounded-v1":
        raise ValueError("bounded-v1 was not selected for this trial")
    mechanics = physical(run, read(run / "trial/result.json"))
    watching = watches(run)
    shadow = read(run / "shadow-delivery.json")
    packets = read(run / "integrated-audit.json")
    evidence = (set(watching) == WATCHES and all(w["valid"] for w in watching.values()) and
                shadow["complete"] and shadow["matched_physical"] == shadow["frames"] > 0 and
                packets["original_packet_comparison"] == "PASS" and packets["physics"]["expired"] == 0)
    fault_path = run / "fault-audit.json"
    if fault_path.is_file():
        strict = read(fault_path)
        checks = strict.get("checks", {})
        terminal = strict.get("sensor_loss_qualification")
        response = (bool(checks) and all(value for name,value in checks.items() if name != "physical")
                    and terminal and all(terminal[key] for key in ("parent_exits_and_leaf_end_records",
                        "final_contactors_open", "matching_end_ack", "confirmed_hv_off"))
                    and strict["host_plant_exit"] == 0 and packets["physics"]["frames"] == mechanics["frames"] == 800)
        verdict = dict(function_passed=bool(response and evidence), strict_passed=strict["passed"],
                       fault=strict.get("fault"), protection_checks=checks)
        if terminal:
            verdict["terminal_protection"] = terminal
        if strict.get("causal_bus_observation"):
            verdict["causal_bus_observation"] = strict["causal_bus_observation"]
        if checks:
            injected = strict["injection_ns"]
            verdict["response_ms"] = {key: (strict[key] - injected) / 1e6 for key in
                                      ("detection_ns", "authority_closed_and_protect_selected_ns",
                                       "first_zero_wheel_torque_ns", "first_1mpa_at_zero_ns", "first_stopped_ns")}
            verdict["stop_distance_m"] = strict["stop_distance_from_motion_sample_m"]
    else:
        strict = read(run / "runtime-verdict.json")
        errors = [e for e in strict["errors"] if e != "physical grid" and not e.startswith("4ms ")]
        route = read(run / "route-audit.json")
        outcomes = strict["outcomes"]
        function = all(outcomes[name] == "PASS" for name in
                       ("vehicle", "control", "normal_stop", "shutdown", "recording", "lifecycle"))
        verdict = dict(function_passed=not errors and function and evidence, strict_passed=strict["joint"],
                       strict_errors=strict["errors"], function_errors=errors, plateau_s=strict["band_ms"]/1000,
                       normal_frames=strict["normal"], outcomes=outcomes, route=route, nx_resources=strict.get("board"))
    guard = set(watching) == WATCHES and all(w["healthy"] for w in watching.values())
    latency = source_latency(run) if packets["original_packet_comparison"] == "PASS" and packets["nx_normal_intervals"] else None
    return dict(profile="bounded-v1", **verdict, physical=mechanics, watches=watching, source_latency=latency, evidence_ok=evidence,
                acceptance=bool(verdict["function_passed"] and mechanics["passed"] and guard))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    result = audit(args.run)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["acceptance"] else 1)
