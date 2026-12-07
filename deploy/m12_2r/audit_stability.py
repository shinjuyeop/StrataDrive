"""Joint CARLA/NX normal-run verdict, including both ends of every watchdog grid."""

from clock_profile import Profile
import argparse
import csv
import json
from pathlib import Path


def load(path):
    return json.loads(path.read_text())


def check_run(run, ticks, plateau_ms,target_mps=.5, *, audit=None):
    nx, trial = run / "nx", run / "trial"
    report = load(trial / "result.json")
    if audit is None:
        audit = load(run / "integrated-audit.json")
    gateway = load(nx / "central-1.json")
    plant = load(nx / "plant.json") if (nx/"plant.json").is_file() else {}
    errors = []

    def check(condition, name):
        if not condition:
            errors.append(name)

    check(load(run / "exits.json") == {"carla": 0, "nx": 0}, "CARLA/NX exit")
    server=load(run/"server-trial.json")
    close=report.get("engine_close") or {}
    deferred=close.get("reason")=="closed_session_exit_armed"
    if deferred:
        marker=run/"runtime/closed-session.release"
        check(server.get("closed_client_run")==close.get("run")==report["binding"]["run"] and
              marker.is_file() and marker.read_text()==close["run"],"closed client session identity")
        if server.get("game_thread_schedule"):
            check(server.get("game_thread_teardown")=={"policy":server["game_thread_schedule"]["before_policy"],
                  "priority":server["game_thread_schedule"].get("before_priority",0)},"released game thread schedule")
    check(close.get("ok") is True and (deferred or close.get("reason")=="game_thread_exit_requested") and
          close.get("latched_reason")=="closed" and int(close.get("wall_frames",0))==ticks and
          server.get("probe_exit")==0 and server.get("server_exit")==0 and
          server.get("stop_requested")=="closed-session game thread exit" and
          not server.get("forced_stop"),"clean engine process exit")
    check(load(nx / "result.json")["pass"], "NX fixture")
    check(report.get("native_exit") == 0 and not report.get("native_forced_stop"), "Host Plant exit")
    check(report["completed_physics"] == audit["physics"]["frames"] == ticks, "full physical horizon")
    check(audit["physics"]["journal"] == "PASS" and audit["physics"]["expired"] == 0, "EV/WAL/original expiry")
    check(report.get("skipped_wall_releases") == 0, "physical grid")
    check(audit["host_brake_frames"] == 0, "unexpected Host protection")
    stop_started = gateway["normal_stop_started"]
    stop_complete = gateway["normal_stop_complete"]
    check(stop_complete > stop_started > gateway["armed_ns"] > 0, "NormalStop")
    stop_ms = None
    if stop_complete > stop_started > 0:
        # The fixture can stay alive to capture Complete and EndAck. Retain the
        # previous acceptance limit independently of that observation window.
        elapsed = stop_complete - stop_started
        stop_ms = elapsed / 1_000_000
        check(elapsed <= 2_500_000_000, "NormalStop completion exceeded 2500ms")
    ack_file = trial / "native-end.csv"
    ack = list(csv.DictReader(ack_file.open())) if ack_file.exists() else []
    check(bool(plant) and len(ack) == 1 and int(ack[0]["frame"]) == int(ack[0]["durable"]) == plant["durable_frame"]
          == plant["last_frame"] == int(audit["last_frame"]) and int(ack[0]["count"]) == plant["sensor_frames"] == ticks
          and int(ack[0]["ack_ns"]) >= int(ack[0]["sent_ns"]) > 0, "matching final settlement and EndAck")
    band_start = longest = hold_count = 0
    phase = "init"
    with (trial / "trace.jsonl").open() as stream:
        for line in stream:
            r = json.loads(line)["receipt"]
            actual = r["original_actual"]["admitted_actual"]
            t = int(r["wall_applied_ns"])
            if actual["normal"]:
                check(phase != "hold", "normal drive after handoff")
                phase = "drive"
                speed = r["physics"]["body_forward_velocity_m_s"]
                if abs(speed-target_mps)<=.05:
                    band_start = band_start or t
                    longest = max(longest, t - band_start)
                else:
                    band_start = 0
            elif actual["normal_stop"]:
                check(phase != "init", "hold without drive")
                phase = "hold"
                hold_count += 1
                check(abs(actual["torque_nm"]) <= 0.1 and actual["pressure_pa"] >= 100000 and
                      all(abs(w["solver_omega_rad_s"]) <= 0.01 for w in r["physics"]["wheels"]) and
                      abs(r["physics"]["body_forward_velocity_m_s"]) <= 0.01, "physical stationary hold")
                if int(r["nx_apply_earliest_ns"]) >= gateway["normal_stop_complete"]:
                    check(int(r["coil_bits"]) & 7 == 0, "HV contactors after Complete")
            else:
                check(phase == "init" and not actual["protection"] and actual["torque_nm"] == 0, "gap after first normal command")
    check(longest >= plateau_ms * 1000000 and phase == "hold" and hold_count > 0, "plateau and terminal hold")
    # Empty bootstrap receipts may not contain remote admission clock bounds.
    clock=Profile(run)
    with (trial / "trace.jsonl").open() as stream:
        first=clock.bounds(int(json.loads(next(stream))["receipt"]["wall_applied_ns"]))[0]
    if clock.dynamic and audit["host_brake_frames"]:
        last=clock.bridge.history[-1].bounds(clock.bridge.starts[-1])[1]
    else:
        last=clock.bounds(int(r["physics_acquisition_end_ns"]))[1]
    coverage = {}
    for path in sorted(nx.glob("*.watch.csv")):
        data = load(path.with_suffix(".json"))
        grid = data["origin"] + 100000000
        with path.open() as stream:
            by_owner = {}
            for row in csv.DictReader(stream):
                release, deadline, start, end = (int(row[k]) for k in ("release", "deadline", "start", "end"))
                if first <= release and deadline <= last:
                    by_owner.setdefault(int(row["owner"]), []).append(release)
                    check(deadline - release == 4000000 and release <= start <= end <= deadline, "4ms " + path.name)
        n = max(0, (first - grid + 1999999) // 2000000)
        expected = list(range(grid + n * 2000000, last - 4000000 + 1, 2000000))
        check(grid <= first and data["quiesced"] >= last and data["stop"] >= last and not data["fault_ns"],
              "watch span " + path.name)
        check(len(by_owner) == 2 and 9 in by_owner and bool(expected)
              and all(releases == expected for releases in by_owner.values()), "watch slots " + path.name)
        coverage[path.name] = {who: len(releases) for who, releases in by_owner.items()}
    check(len(coverage) == 9, "nine guarded processes")
    return dict(passed=not errors, errors=sorted(set(errors)), normal=audit["nx_normal_intervals"],
                stationary=hold_count, body_band_ms=longest / 1e6, normal_stop_ms=stop_ms, watch_slots=coverage)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("--ticks", type=int, default=800)
    p.add_argument("--plateau-ms", type=int, default=500)
    p.add_argument("--target-mps",type=float,choices=(.5,1.,2.),default=.5)
    a = p.parse_args()
    result = check_run(a.run, a.ticks, a.plateau_ms,a.target_mps)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
