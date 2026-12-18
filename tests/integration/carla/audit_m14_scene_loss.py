"""Offline 60 km/h planner counterexamples using a verified single CARLA run.

Suppress the entire RGB/depth scene, then separately present a previous
expired scene and its own capture pose. Never modify a stamp or synthesize
a command. This tests planning admission, not downstream physical response.
"""
import argparse
import hashlib
import json
import math
from decimal import Decimal
from pathlib import Path
import subprocess

from audit_m11_classical import replay_input


def require(condition, message):
    if not condition:
        raise ValueError(message)


def denied(original, results, reason):
    require(len(results) == len(original) > 0, "missing counterexample")
    for old, row in zip(original, results, strict=True):
        require(all(old[key] == row[key] for key in ("release_ns", "pose", "force", "capture_pose", "scene")),
                "counterexample input changed")
        require(row["reason"] == reason and row["candidate"] is None, "unexpected plan or rejection")
    return len(results)


def audit(run, executable):
    metadata = json.loads((run / "trial/metric-config.json").read_bytes())["classical"]
    summary = json.loads((run / "audit/results.json").read_bytes())
    evidence = (run / "audit/classical-replay-input.txt").read_bytes()
    route = run / "trial/route.txt"
    require(summary["passed"] and summary["case"] == metadata["name"] and
            summary["case"] in ("flat-60-car", "flat-60-braking") and
            metadata["speed_cap_mps"] == 60 / 3.6 and
            route.read_text().splitlines()[0] == "PROFILE M14-3-FLAT", "expected audited flat obstacle run")

    def replay(data):
        result = subprocess.run([str(executable), str(route), str(metadata["speed_cap_mps"])],
                                input=data, check=True, stdout=subprocess.PIPE)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def check(cases, reason):
        data = "".join(replay_input(row) + "\n" for row in cases).encode()
        return denied(cases, replay(data), reason)

    rows = replay(evidence)
    require(len(rows) == summary["replay_matching_rows"] == summary["observed_plan_releases"] > 0,
            "incomplete accepted sequence")
    inputs = evidence.splitlines()
    require(len(inputs) == len(rows), "input count mismatch")
    missing, expired = [], []
    previous = -1
    for index, row in enumerate(rows):
        require(list(map(Decimal, replay_input(row).split())) ==
                list(map(Decimal, inputs[index].decode().split())), "native replay input mismatch")
        at, scene = row["release_ns"], row["scene"]
        require(row["reason"] == 0 and row["candidate"] and not row["candidate"]["normal_stop"]
                and scene["stamp"] == row["capture_pose"]["stamp"]
                and scene["times"][1] == scene["stamp"][3] + 200_000_000
                and scene["times"][0] <= at < row["candidate"]["expiry_ns"] <= scene["times"][1],
                "unverified baseline capture or plan")
        if index:
            prior = rows[index - 1]
            require(prior["release_ns"] < at and prior["scene"]["times"][1] <= scene["times"][1]
                    and prior["scene"]["pair"] == scene["pair"], "non-monotone or mixed input")
        missing.append(dict(row, scene=None))
        while previous + 1 < index and rows[previous + 1]["scene"]["times"][1] <= at:
            previous += 1
        if previous >= 0:
            old = rows[previous]
            expired.append(dict(row, scene=old["scene"], capture_pose=old["capture_pose"]))

    # Charge travel at the full cap through the last observed scene's
    # remaining lifetime even though the last accepted plan ends earlier.
    last = rows[-1]
    veto = summary["depth_veto"]
    onset = veto["onset_ns"]
    require(veto["passed"] and last["release_ns"] < onset and
            last["scene"]["stamp"][2] < veto["exposure_frame"], "unexpected obstacle order")
    remaining = max(0, last["scene"]["times"][1] - onset)
    margin = veto["reserved_margin_m"] - metadata["speed_cap_mps"] * remaining / 1e9
    require(math.isfinite(margin), "invalid recorded margin")
    return dict(case=summary["case"], scope="planner only", accepted=len(rows),
                inputs_sha256=hashlib.sha256(evidence).hexdigest(),
                withheld_rejected=check(missing, 1), expired_rejected=check(expired, 3),
                last_plan_remaining_ns=last["candidate"]["expiry_ns"] - onset,
                last_scene_remaining_ns=remaining, margin_after_scene_age_m=margin)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--native-replay", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.native_replay), indent=2, allow_nan=False))
