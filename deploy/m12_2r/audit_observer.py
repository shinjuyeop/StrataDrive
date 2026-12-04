"""Independently bind every shadow controller release to the original CARLA acquisition."""
import argparse
import json
from pathlib import Path

from audit_wall import distribution, require


def rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def audit(root):
    original = {int(row["receipt"]["frame"]): row["receipt"] for row in rows(root / "trial/trace.jsonl")}
    sent = {}
    for r in rows(root / "bridge/sent.jsonl"):
        source = original[r["frame"]]
        wheels = source["physics"]["wheels"]
        require((r["source"], r["acquired_end"], r["left"], r["right"]) ==
                (int(source["physics_acquisition_begin_ns"]), int(source["physics_acquisition_end_ns"]),
                 wheels[2]["solver_omega_rad_s"], wheels[3]["solver_omega_rad_s"]), "original wheel observation")
        require(r["frame"] not in sent, "duplicate source")
        sent[r["frame"]] = r
    target = list(rows(root / "controller.jsonl"))
    returned = list(rows(root / "bridge/returned.jsonl"))
    require(len(target) == len(returned) > 0, "incomplete return lane")
    jitters, executions, ages, round_trips = [], [], [], []
    valid = skipped = 0
    previous = None
    for t, back in zip(target, returned):
        require(all(back[k] == v for k, v in t.items()) and t["authority"] == "observation_only", "return mismatch")
        wheel = sent[t["frame"]]
        require(t["scope"] == wheel["scope"] and t["host_source"] == wheel["source"], "identity mismatch")
        require(t["speed_mps"] == (wheel["left"] + wheel["right"]) * .5 * .355, "wheel speed conversion")
        require(t["age_min"] == t["nx_start"] - (wheel["source"] + wheel["upper"]) and
                t["age_max"] == t["nx_start"] - (wheel["source"] + wheel["lower"]), "clock age bounds")
        require(t["projected_source"] == wheel["source"] + wheel["lower"], "original clock projection")
        if previous is not None:
            require(t["nx_release"] - previous == (1 + t["skipped"]) * 20_000_000, "50 Hz grid")
        previous = t["nx_release"]
        skipped += t["skipped"]
        jitters.append((t["nx_start"] - previous) / 1e6)
        executions.append((t["nx_end"] - t["nx_start"]) / 1e6)
        if t["reason"] == 0:
            require(0 <= t["age_min"] <= t["age_max"] <= 60_000_000 and t["acceleration"] is not None,
                    "candidate after expiry")
            valid += 1
            ages.append(t["age_max"] / 1e6)
            round_trips.append((back["received_host"] - wheel["source"]) / 1e6)
        else:
            require(t["acceleration"] is None, "unadmitted acceleration returned")
    return dict(original=len(original), delivered=len(sent), releases=len(target), valid=valid, skipped=skipped,
                scheduling_ms=distribution(jitters, 20), execution_ms=distribution(executions, 20),
                upper_age_ms=distribution(ages, 60), acquisition_to_return_host_ms=distribution(round_trips, 60))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    print(json.dumps(audit(p.parse_args().run), indent=2))
