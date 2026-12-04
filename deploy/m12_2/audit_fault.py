"""Audit fail-closed CARLA behavior independently of the bridge processes."""
import argparse
import gzip
import json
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
    ready = resumed is not None and omitted[0]["barrier_frame"] <= onset < resumed["barrier_frame"]
    passed = (len(omitted) == 6 and ready and before > 0 and resumed_normal == 0
              and abs(final_speed) <= .05 and brake_ms is not None and brake_ms <= 230)
    return dict(passed=passed, omitted=[r["frame"] for r in omitted],
                first_protection_frame=onset, first_resumed_camera_frame=resumed["frame"] if resumed else None,
                normal_before=before, normal_after=resumed_normal, first_protection_nm=feedback["torque_nm"],
                first_protection_pa=feedback["pressure_pa"], causal_brake_ms=brake_ms, final_speed_mps=final_speed)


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


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=("control-cut", "camera-loss", "camera-shadow"))
    p.add_argument("trial", type=Path)
    p.add_argument("--count", type=int, default=200)
    p.add_argument("--require-ev-ledger", action="store_true")
    args = p.parse_args()
    if args.case == "control-cut":
        result = cut(args.trial, args.count, args.require_ev_ledger)
    else:
        audit = camera_loss if args.case == "camera-loss" else camera_shadow
        result = audit(args.trial)
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
