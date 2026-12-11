"""Audit the declared bounded M12 profile without modifying strict verdicts."""
import argparse
import csv
from itertools import pairwise
import json
import math
from pathlib import Path
from applied_source_age import measure as source_latency

CONTROL_NS = 10_000_000
OPERATING_CONTROL_NS = 20_000_000
MONITOR_NS = 8_000_000
NATIVE_PERIOD_NS = 2_000_000
STEP_NS = 10_000_000
PHYSICS_MAX_NS = 25_000_000
WATCHES = {
    "central-1.native", "front-1.native", "rear-1.native", "plant-1.native",
    "front-1-brake", "front-1-steering", "rear-1-bms", "rear-1-drive", "rear-1-power",
}
SHUTDOWN_ERRORS = {
    "matching final settlement and EndAck", "HV contactors after Complete", "NormalStop", "Host Plant exit",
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
    profile = run / "execution-policy.txt"
    owner_limit = CONTROL_NS
    if profile.is_file():
        if (profile.read_text().strip() != "service-v2" or
                (run / "operating-profile.txt").read_text().strip() != "operating-v1"):
            raise ValueError("unknown operating execution policy")
        owner_limit = OPERATING_CONTROL_NS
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
        valid = (policy["profile"] == "bounded-v1" and policy["owner_limit_ns"] == owner_limit
                 and policy["monitor_limit_ns"] == MONITOR_NS)
        healthy = not (status["fault_ns"] or policy["owner_gap_deadline_ns"] or policy["monitor_gap_deadline_ns"])
        expected = list(range(start, end - 4_000_000 + 1, NATIVE_PERIOD_NS))
        for role, limit in (("owner", owner_limit), ("monitor", MONITOR_NS)):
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


def fixture_failed_only_on_deadline(nx, exits, audit_exit=None):
    """The fixture oracle folds 4ms metrics into its aggregate status."""
    fixture_failed = (exits == {"carla": 0, "nx": 1} if audit_exit is None else
                      exits == {"carla": 0, "nx": 0} and audit_exit == 1)
    if (not fixture_failed or nx.get("case") != "normal" or nx.get("pass") is not False
            or not nx.get("three_ecu") or not nx.get("vcan")):
        return False
    try:
        parents = {p["role"]: p for p in nx["processes"]}
        if len(parents) != len(nx["processes"]) or set(parents) != {"central", "front", "rear", "plant"}:
            return False
        if any(p["exit"] != 0 or not p["summary"]["pass"] or
               (role != "plant" and not p["summary"]["orderly_stop"]) for role, p in parents.items()):
            return False
        capture = nx["packet_capture"]
        if (any(nx.get(flag) for flag in ("error", "forced_cleanup", "capture_forced_cleanup", "sanitizer_diagnostics", "sdk_errors"))
                or not nx["load_control"] or not nx["bootstrap_audit"]["all_succeeded"]
                or not capture["normal_exit"] or capture["socket_drops"] or capture["overflow"] or nx["ip_data_packets"] < 4
                or not all(nx[name]["pass"] for name in ("terminal_drain", "rear", "renewal"))
                or ("sdk_observation" in nx and not nx["sdk_observation"]["complete"])):
            return False
        central, front = parents["central"]["summary"], parents["front"]["summary"]
        if (central["pre_shutdown_protection"] or central["release_ack_mask"] != 255
                or front["pre_shutdown_protection"] < central["protected_ns"]
                or min(front["brake_applied"], front["steering_applied"]) < 10):
            return False
        native_errors = set(nx["native"]["errors"])
        deadline_errors = {"unexpected native deadline miss: " + p["file"]
                           for p in nx["native"]["processes"] if p["misses"]}
        if native_errors != deadline_errors or bool(native_errors) == nx["native"]["pass"]:
            return False
        leaves = nx["process_leaves"]["leaves"]
        if (set(leaves) != {"brake", "steering", "drive", "bms", "power"}
                or not all(r["fifo"] and r["can_tx"] > 0 for r in leaves.values())
                or any(not 10 <= leaves[name]["commands"] <= leaves[name]["can_rx"]
                       for name in ("brake", "steering", "drive"))):
            return False
        leaf_misses = any(leaf["misses"] for leaf in leaves.values())
        return (central["normal_stop_complete"] > central["armed_ns"] > 0 and
                leaf_misses != nx["process_leaves"]["pass"] and bool(native_errors or leaf_misses))
    except (KeyError, TypeError):
        return False


def audit(run):
    if (run / "timing-profile.txt").read_text().strip() != "bounded-v1":
        raise ValueError("bounded-v1 was not selected for this trial")
    mechanics = physical(run, read(run / "trial/result.json"))
    watching = watches(run)
    packets = read(run / "integrated-audit.json")
    shadow_file = run / "shadow-delivery.json"
    if shadow_file.is_file():
        shadow = read(shadow_file)
        workload_ok = shadow["complete"] and shadow["matched_physical"] == shadow["frames"] > 0
    else:
        operating_file = run / "operating-profile.txt"
        workload_ok = (operating_file.is_file() and operating_file.read_text().strip() == "operating-v1" and
                       "-nullrhi" in [arg.lower() for arg in read(run / "server-trial.json")["argv"]])
    evidence = (set(watching) == WATCHES and all(w["valid"] for w in watching.values()) and
                workload_ok and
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
        outcomes = strict["outcomes"].copy()
        exits = read(run / "exits.json")
        fixture_audit = run / "host-fixture-audit.exit"
        if fixture_audit.is_file() and "NX fixture" in errors:
            # In deferred mode the process exit is captured before the oracle runs.
            timing_exit = fixture_failed_only_on_deadline(
                read(run / "nx/result.json"), exits, int(fixture_audit.read_text().strip()))
        else:
            timing_exit = {"NX fixture", "CARLA/NX exit"} <= set(errors) and fixture_failed_only_on_deadline(
                read(run / "nx/result.json"), exits)
        if timing_exit:
            errors = [e for e in errors if e not in ("NX fixture", "CARLA/NX exit")]
            if not SHUTDOWN_ERRORS.intersection(errors):
                outcomes["shutdown"] = "PASS"
        function = all(outcomes[name] == "PASS" for name in
                       ("vehicle", "control", "normal_stop", "shutdown", "recording", "lifecycle"))
        verdict = dict(function_passed=not errors and function and evidence, strict_passed=strict["joint"],
                       strict_errors=strict["errors"], function_errors=errors, plateau_s=strict["band_ms"]/1000,
                       normal_frames=strict["normal"], timing_only_nx_fixture_exit=timing_exit,
                       strict_outcomes=strict["outcomes"], outcomes=outcomes, route=route, nx_resources=strict.get("board"))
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
