"""Audit fail-closed CARLA behavior independently of the bridge processes."""
import argparse
import gzip
import json
import math
from pathlib import Path


def trace(trial):
    with gzip.open(trial / "trace.jsonl.gz", "rt") as stream:
        for line in stream:
            yield json.loads(line)


def cut(trial, count, require_ev_ledger=False):
    report = json.loads((trial / "result.json").read_text())
    cases = {c["name"]: c["status"] for c in report["cases"]}
    items = list(trace(trial))
    accepted = [r for r in items if "receipt" in r]
    if not accepted:
        return dict(passed=False, receipts=0, reason="no completed CARLA interval", cleanup=cases)
    last = accepted[-1]["receipt"]
    closed = items[-1]
    good = (len(accepted) == report["receipts"] == count and report["normal_intervals"] > 0
            and not closed.get("receipt") and closed["frame"] == int(last["frame"])
            and all(cases.get(name) == "PASS" for name in
                    ("containment_pause_clear_no_tick", "latched_no_resume", "reset_requires_new_init")))
    ack = report.get("host_terminal_settlement")
    if require_ev_ledger:
        witnesses = {path.name for path in (trial.parent / "ev-ledger").glob("ev-*.commit")}
        expected = {f"ev-{item['receipt']['frame']}.commit" for item in accepted}
        good = (good and ack is not None and
                ack["frame"] == int(last["frame"]) and ack["ticket"] == last["ticket"] and
                ack["end_ns"] == str(int(last["simulation_end_seconds"] * 1e9 + .5)) and
                report["settlements"] == count and witnesses == expected and
                not report.get("host_terminal_settlement_error"))
    return dict(passed=good, receipts=len(accepted), last_completed_frame=int(last["frame"]),
                first_frame_without_new_permit=closed["frame"],
                normal_intervals=report["normal_intervals"],
                unsettled=report["receipts"] - report["settlements"], host_terminal_settlement=ack, cleanup=cases)


def applied(row):
    return row.get("receipt", {}).get("original_actual", {}).get("admitted_actual", {})


def stop_motion(rows, start_ns, initial_physics):
    """Use solver poses and the first sample of the final stationary stretch."""
    stationary = []
    distance = 0.0
    previous = initial_physics["body_world_position_m"][:2]
    for row in rows:
        receipt = row["receipt"]
        physics = receipt["physics"]
        position = physics["body_world_position_m"][:2]
        distance += math.dist(previous, position)
        previous = position
        if abs(physics["body_forward_velocity_m_s"]) <= .05:
            stationary.append((int(receipt["logical_end_ns"]), distance))
        else:
            stationary.clear()
    stop_ns, stop_distance = stationary[0] if stationary else (None, None)
    return dict(stop_distance_m=stop_distance, stop_logical_ms=(stop_ns-start_ns)/1e6 if stop_ns else None,
                stationary_receipts=len(stationary))


def camera_loss(trial):
    with (trial / "metric-pairs.jsonl").open() as f:
        records = [json.loads(line) for line in f]
    omitted = [r for r in records if r.get("distributed_camera", {}).get("omitted")]
    if not omitted:
        return dict(passed=False, reason="no injected camera gap observed")
    resumed = next((r for r in records if r["frame"] > omitted[-1]["frame"]
                    and r.get("distributed_camera", {}).get("rgb_sha256")), None)
    samples = list(trace(trial))
    terminal = samples[-1]
    rejects = [r for r in samples if applied(r).get("protection")]
    if not rejects:
        return dict(passed=False, reason="protective Actual not observed",
                    omitted=[r["frame"] for r in omitted], resumed=bool(resumed))
    onset = rejects[0]["frame"]
    before = sum(r["frame"] < onset and bool(applied(r).get("normal")) for r in samples)
    resumed_normal = sum(r["frame"] >= onset and bool(applied(r).get("normal")) for r in samples)
    brake = next((r for r in rejects if applied(r)["pressure_pa"] >= 1_000_000
                  and abs(applied(r)["torque_nm"]) <= 1), None)
    brake_ms = (brake["native"]["now_ns"] - rejects[0]["native"]["now_ns"]) / 1e6 if brake else None
    feedback = applied(rejects[0])
    final_speed = terminal["physics"]["body_forward_velocity_m_s"]
    torque_cut = next((row for row in rejects if abs(applied(row)["torque_nm"]) <= 1), None)
    onset_ns = int(rejects[0]["receipt"]["logical_begin_ns"])
    motion = stop_motion([row for row in samples if row["frame"] >= onset and "receipt" in row],
                         onset_ns, rejects[0]["physics"])
    ready = resumed is not None and omitted[0]["barrier_frame"] <= onset < resumed["barrier_frame"]
    passed = (len(omitted) == 6 and ready and before > 0 and resumed_normal == 0
              and abs(final_speed) <= .05 and brake_ms is not None and brake_ms <= 230)
    return dict(passed=passed, omitted=[r["frame"] for r in omitted],
                first_protection_frame=onset, first_resumed_camera_frame=resumed["frame"] if resumed else None,
                normal_before=before, normal_after=resumed_normal, first_protection_nm=feedback["torque_nm"],
                first_protection_pa=feedback["pressure_pa"], causal_brake_ms=brake_ms, final_speed_mps=final_speed,
                torque_cut_logical_ms=(int(torque_cut["receipt"]["logical_begin_ns"])-onset_ns)/1e6 if torque_cut else None,
                **motion)


def camera_shadow(trial):
    report = json.loads((trial / "result.json").read_text())
    cases = {case["name"]: case["status"] for case in report["cases"]}
    rows = list(trace(trial))
    last = rows[-1]
    with (trial / "vision-shadow.jsonl").open() as stream:
        results = [json.loads(line) for line in stream]
    count = results[-1]
    stopped = report.get("shadow_normal_authority_refused_at_frame")
    passed = (report["receipts"] == report["settlements"] > 0 and report["normal_intervals"] == 0
              and stopped == last["frame"] and last["native"]["admission"]["normal"]
              and "receipt" not in last and "staged" not in last
              and all(case in cases and cases[case] == "PASS" for case in
                      ("containment_pause_clear_no_tick", "latched_no_resume", "reset_requires_new_init"))
              and count["completed"] == len(results) - 1 > 0 and count["error"] is None
              and all(row["authority"] == "none" for row in results))
    return dict(passed=passed, receipts=report["receipts"], settlements=report["settlements"],
                normal_intervals=report["normal_intervals"], refused_frame=stopped, vision=count)


def host_protection(trial):
    from audit_m7_1r_work import validate

    report = json.loads((trial / "result.json").read_text())
    fault = json.loads((trial.parent / "host-protection/fault.json").read_text())
    if fault["mode"] in ("actual", "all"):
        ended = json.loads((trial.parent / "host-protection/severed-links.json").read_text())
        expected = {"actual", "vision", "control", "telemetry"} if fault["mode"] == "all" else {"actual"}
        if set(ended) != expected:
            raise ValueError("fault scope differs from the declared SSH connections")
    with (trial / "host-protection.jsonl").open() as stream:
        protected = list(map(json.loads, stream))
    normal = [row for row in trace(trial) if row.get("receipt")]
    last = normal[-1]
    authority = last["receipt"]["original_actual"]
    retired = authority["native"]["observed_ns"], authority["admitted_actual"]["exclusive_expiry_ns"]
    initial = last["receipt"]["physics"]["body_forward_velocity_m_s"]
    if initial <= .2 or not authority["admitted_actual"]["normal"]:
        raise ValueError("protective test did not start in normal motion")
    previous = last
    frames = {row["receipt"]["frame"] for row in normal}
    for row in protected:
        r = row["receipt"]
        act = r["original_actual"]["admitted_actual"]
        if (
            r["source_identity"] != "host-local-protective-actuator-response"
            or "native" in r["original_actual"]
            or any(r[key] != last["receipt"][key] for key in ("run", "session", "actor", "application",
                                                             "physics_generation"))
            or int(r["frame"]) != int(previous["receipt"]["frame"]) + 1
            or act["normal"] or not act["protection"] or act["torque_nm"] != 0
            or (act["retired_source_ns"], act["retired_expiry_ns"]) != retired
            or not 0 <= int(r["logical_begin_ns"]) - int(act["oldest_actuator_ns"]) < 1_000_000
            or row["ev_ack"]["ticket"] != r["ticket"]
            or row["ev_ack"]["frame"] != int(r["frame"])
        ):
            raise ValueError("independent protective authority or solver receipt mismatch")
        validate(row, previous)
        frames.add(r["frame"])
        previous = row
    brake = next(r for r in protected if applied(r)["pressure_pa"] >= 1_000_000)
    first = protected[0]
    stop = protected[-1]
    finished_ns = int(stop["ev_ack"]["end_ns"])
    onset_ns = int(first["receipt"]["logical_begin_ns"])
    motion = stop_motion(protected, onset_ns, last["receipt"]["physics"])
    result = report["host_local_protection"]
    ledger = trial.parent / "ev-ledger"
    commits = {path.stem.split("-")[1] for path in ledger.glob("ev-*.commit")}
    passed = (
        report["status"] == "PASS_HOST_LOCAL_PROTECTION"
        and len(normal) == fault["last_completed"] == report["settlements"]
        and fault["frame"] == int(last["receipt"]["frame"])
        and fault["frame"] + 1 == int(first["receipt"]["frame"]) == result["first"]["frame"]
        and len(protected) == result["settled"]
        and first["retired_normal_rejected"] == "native_profile_required"
        and result["detected_wall_ns"] >= fault["wall_ns"]
        and finished_ns >= int(retired[1])
        and commits == frames
        and len(protected) >= 10
        and all(abs(r["receipt"]["physics"]["body_forward_velocity_m_s"]) <= .05 for r in protected[-10:])
    )
    return dict(passed=passed, fault=fault["mode"], completed_before_loss=len(normal),
                protected_settlements=len(protected), initial_speed_mps=initial,
                final_speed_mps=stop["receipt"]["physics"]["body_forward_velocity_m_s"],
                detection_wall_ms=(result["detected_wall_ns"] - fault["wall_ns"]) / 1e6,
                first_protection_wall_ms=(result["first"]["wall_ns"] - fault["wall_ns"]) / 1e6,
                first_zero_drive_receipt_wall_ms=(first["observed_wall_ns"] - fault["wall_ns"]) / 1e6,
                full_brake_receipt_wall_ms=(brake["observed_wall_ns"] - fault["wall_ns"]) / 1e6,
                stop_with_hold_wall_ms=(stop["observed_wall_ns"] - fault["wall_ns"]) / 1e6,
                full_brake_logical_ms=(int(brake["receipt"]["logical_begin_ns"])
                                       - onset_ns) / 1e6,
                stop_with_hold_logical_ms=(finished_ns-onset_ns) / 1e6, **motion)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=("control-cut", "camera-loss", "camera-shadow", "host-protection"))
    p.add_argument("trial", type=Path)
    p.add_argument("--count", type=int, default=200)
    p.add_argument("--require-ev-ledger", action="store_true")
    args = p.parse_args()
    if args.case == "control-cut":
        result = cut(args.trial, args.count, args.require_ev_ledger)
    elif args.case == "host-protection":
        result = host_protection(args.trial)
    else:
        audit = camera_loss if args.case == "camera-loss" else camera_shadow
        result = audit(args.trial)
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
