"""Compute detector time available at actual native observations for each checked exposure."""

import argparse
import json
from pathlib import Path
from m10_native_read_freshness import timing


def budget(run, checked):
    cap = run / "capture"
    source = json.loads((cap / "paired/renderer/result.json").read_bytes())
    initial = json.loads((cap / "native.json").read_bytes())["initial"]
    stop = initial + source["endurance_seconds"] * 1_000_000_000
    verified = {row["renderer_frame"]: row for row in checked["frames"]}
    if len(verified) != len(checked["frames"]):
        raise ValueError("duplicate checked frame")
    mapped = {r["renderer_frame"]: r for r in source["mapped"]}
    raw = {r["frame"]: r for r in source["raw"]}
    for frame, row in verified.items():
        if any(
            row[key] != mapped[frame][key] for key in ("physical_frame", "scene_sha256")
        ) or any(row[key] != raw[frame][key] for key in ("bgra_sha256", "rgb_sha256")):
            raise ValueError("verified exposure belongs to another capture")
    with (cap / "native-perception.jsonl").open() as stream:
        observed = (json.loads(line)["perception"] for line in stream)
        states = [
            state for state in observed if initial <= state["observed_wall_ns"] < stop
        ]
    measured = []
    for box in source["inference"]:
        frame = box["renderer_frame"]
        if frame not in verified:
            continue
        valid = [
            s["observed_wall_ns"]
            for s in states
            if s["observed_wall_ns"] >= box["begin_ns"]
            and timing(s, box, mapped[frame]) == "time_eligible"
        ]
        last = max(valid, default=None)
        measured.append(
            dict(
                frame=frame,
                detector_ms=(box["end_ns"] - box["begin_ns"]) / 1e6,
                budget_ms=None if last is None else (last - box["begin_ns"]) / 1e6,
                shortfall_ms=None if last is None else (box["end_ns"] - last) / 1e6,
            )
        )
    replay = {
        str(saved): sum(
            r["shortfall_ms"] is not None and r["shortfall_ms"] <= saved
            for r in measured
        )
        for saved in (0, 5, 10, 15, 20, 25, 30)
    }
    if replay["0"] != checked["sampled_timing"]["unique_eligible_frames"]:
        raise ValueError(
            "native replay baseline does not reproduce sampled eligibility"
        )
    return dict(
        scope="Fixed recorded exposure and native clocks, immediate transport. Savings capped at worker runtime.",
        frames=measured,
        exposures_with_completed_boxes=len(measured),
        eligible_by_worker_savings_ms=replay,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "checked", "output"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    a.output.write_text(
        json.dumps(budget(a.run, json.loads(a.checked.read_bytes())), indent=2) + "\n"
    )
