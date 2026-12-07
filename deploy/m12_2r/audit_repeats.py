"""Re-audit three independent, identical-build M12 normal trials at the requested plateau."""
import argparse
import json
from pathlib import Path

from audit_route import audit as audit_route
from audit_stability import check_run
from runtime_verdict import wire_reservation


def read(path):
    return json.loads(path.read_text())


def audit(runs, ticks, plateau):
    sessions = set()
    executions = []
    rows = []
    for run in runs:
        trial = read(run / "trial/result.json")
        server = read(run / "server-trial.json")
        env = read(run / "nx/central-1.command.json")["env"]
        target = float(env.get("STRATADRIVE_TARGET_MPS", ".5"))
        checks = check_run(run, ticks, plateau, target)
        session = trial["binding"]["run"]
        sessions.add(session)
        # The launcher records paths inside each isolated runtime copy.
        hashes = {Path(path).name: digest for path, digest in server["executed_artifact_sha256"].items()}
        names = ("m12_remote_wall_plant", "libUE4Editor-Carla.so", "libUE4Editor-PhysXVehicles.so",
                 "m7_wall_carla_probe.py", "m7_1o_run.py")
        execution = {name: hashes[name] for name in names}
        recording = run / 'trial/native-recording.json'
        if recording.exists():
            # Keep legacy output byte-compatible while making mixed-profile series ineligible.
            execution["recording_profile"] = read(recording)["profile"]
        storage = run / "storage-profile.json"
        if storage.is_file():
            execution["host_storage"] = read(storage)
            reservation = wire_reservation(run, ticks)
            if reservation:
                execution["reserved_wire_bytes"] = reservation["requested_bytes"]
        execution["nx_adapter"] = (run / "nx/adapter.sha256").read_text().split()[0]
        errors = list(checks["errors"])
        if recording.exists() and (trial.get("route") or env.get("STRATADRIVE_M12_ROUTE")):
            route = env.get("STRATADRIVE_M12_ROUTE")
            if route not in ("straight", "curve") or not trial.get("route"):
                errors.append("registered route identity missing")
            else:
                scenarios = Path(__file__).resolve().parents[2] / "tests/integration/carla/scenarios"
                route_report = audit_route(run, scenarios / f"m8_{route}30_v1.json", target, normal=checks)
                errors.extend("route " + key for key, ok in route_report["checks"].items()
                              if key != "stability" and not ok)
        conditions = ("STRATADRIVE_CARLA_STREAM", "STRATADRIVE_SDK_FIFO", "STRATADRIVE_CARLA_ACTUATOR_2MS",
                      "STRATADRIVE_TARGET_MPS", "STRATADRIVE_NATIVE_DURATION_MS", "STRATADRIVE_PLATEAU_MS",
                      "STRATADRIVE_M12_ROUTE", "STRATADRIVE_BOUNDED_CLOCK")
        execution["nx_conditions"] = {name: env.get(name) for name in conditions}
        execution["game_priority"] = server.get("game_thread_schedule", {}).get("priority", 0)
        tunnel = run / "tunnel-schedule.json"
        execution["tunnel_schedule"] = {k: v for k, v in read(tunnel).items() if k != "pid"} if tunnel.is_file() else None
        execution["delay_relay"] = (run / "proof-delay.csv").exists()
        execution["server_options"] = [arg for arg in server["argv"][2:] if not arg.startswith("-carla-settings=")]
        executions.append(execution)
        rows.append(dict(run=run.name, session=session, passed=not errors, errors=errors,
                         normal=checks["normal"], stationary=checks["stationary"], band_ms=checks["body_band_ms"],
                         engine_exit=server["server_exit"], nx_exit=read(run / "exits.json")["nx"]))
    same_build = all(execution == executions[0] for execution in executions)
    independent = len(sessions) == 3
    return dict(passed=independent and same_build and all(row["passed"] for row in rows), independent=independent,
                same_execution=same_build, execution=executions[0] if same_build else executions, trials=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs=3, type=Path)
    parser.add_argument("--ticks", required=True, type=int)
    parser.add_argument("--plateau-ms", required=True, type=int)
    args = parser.parse_args()
    result = audit(args.runs, args.ticks, args.plateau_ms)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
