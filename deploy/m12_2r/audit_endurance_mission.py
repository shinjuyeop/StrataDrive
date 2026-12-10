"""Verify the speed change, in-drive hold and restart in the original physical receipts."""

import argparse
import csv
import json
from pathlib import Path

from clock_profile import Profile


def audit(run):
    origin = []
    with (run / "nx/central-1.events.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] == "carla-endurance-start":
                origin.append(int(row["value"]))
    if len(origin) != 1:
        raise ValueError("expected one endurance mission from the active Central epoch")

    clock = Profile(run)
    phases = {"initial": [0, 0], "reduced": [0, 0], "hold": [0, 0], "restart": [0, 0]}
    prior = None
    with (run / "trial/trace.jsonl").open() as stream:
        for line in stream:
            receipt = json.loads(line)["receipt"]
            wall = int(receipt["wall_applied_ns"])
            estimated_nx, latest_nx = clock.bounds(wall)
            start, end = ((stamp - origin[0]) / 1e9 for stamp in (estimated_nx, latest_nx))
            actual = receipt["original_actual"]["admitted_actual"]
            speed = receipt["physics"]["body_forward_velocity_m_s"]
            normal = actual["normal"] and not actual["protection"] and (int(receipt["coil_bits"]) & 7) == 3
            window = None
            if 7 <= start <= end < 10:
                window, valid = "initial", abs(speed - .5) <= .05
            elif 19 <= start <= end < 22:
                window, valid = "reduced", abs(speed - .3) <= .05
            elif 31 <= start <= end < 34:
                window = "hold"
                valid = abs(speed) <= .01 and abs(actual["torque_nm"]) <= 1 and actual["pressure_pa"] >= 100000
            elif 41 <= start <= end < 44:
                window, valid = "restart", abs(speed - .5) <= .05
            if window:
                first, elapsed = phases[window]
                if normal and valid:
                    if not first or prior is None or wall - prior > 25_000_000:
                        first = wall
                    phases[window] = [first, max(elapsed, wall - first)]
                else:
                    phases[window] = [0, elapsed]
                prior = wall

    duration = {phase: elapsed / 1e9 for phase, (_, elapsed) in phases.items()}
    return dict(passed=all(value >= 2 for value in duration.values()), uninterrupted_seconds=duration)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    result = audit(parser.parse_args().run)
    print(json.dumps(result, indent=2))
    raise SystemExit(int(not result["passed"]))
