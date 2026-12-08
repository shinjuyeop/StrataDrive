"""Join completed physical acquisition, the original Wheel and its Controller release."""

import argparse
import json
from bisect import bisect_left
from pathlib import Path

from allocation_phase import acquisitions
from audit_host_supply import calls_within, read_engine_calls, state_path_delta, summary
from controller_releases import issued, late_roots


def audit(run, focus):
    parents, held = issued(run)
    if not parents:
        raise ValueError("no Controller releases with an original input")
    late = late_roots(run)
    accepted = {source: late.get(root, root) for root, (source, _) in parents.items()}
    releases = sorted(set(accepted.values()) | held.keys())
    wheels = {wheel["frame"]: wheel for wheel in acquisitions(run).values()}
    calls = read_engine_calls(run / "runtime/frame-sync.bin")
    calls.pop("frame_sync", None)
    normal, witnesses = [], []
    with (run / "trial/trace.jsonl").open() as trace:
        for entry in map(json.loads, trace):
            receipt = entry["receipt"]
            frame = int(receipt["frame"])
            if frame not in wheels:
                continue
            wheel = wheels[frame]
            source = wheel["nx_source_ns"]
            start_of_physics = int(receipt["wall_applied_ns"])
            acquisition = int(receipt["physics_acquisition_begin_ns"])
            if acquisition != wheel["host_ns"]:
                raise ValueError(f"Wheel identity differs from physical receipt at frame {frame}")
            path = entry["state_path"]
            tick = state_path_delta(path, start_of_physics, acquisition)
            before = int(path["scheduling"]["before_tick"]["wall_ns"])
            after = before + tick["wall_ns"]
            i = bisect_left(releases, source)
            nearest = min(releases[max(0, i-1):i+1], key=lambda release: abs(release-source))
            sample = dict(frame=frame, tick=tick, before_tick_host_ns=before,
                          release_to_applied_ns=start_of_physics-int(receipt["wall_release_ns"]),
                          applied_to_after_tick_ns=after-start_of_physics, after_tick_to_acquisition_ns=acquisition-after,
                          original_wheel=wheel, nearest_controller_ns=nearest, source_minus_nearest_ns=source-nearest,
                          nearest_controller_held=nearest in held, accepted_controller_ns=accepted.get(source),
                          tick_calls={name: calls_within(index, before, after) for name, index in calls.items()})
            if receipt["original_actual"]["admitted_actual"]["normal"] and releases[0] <= source <= releases[-1]:
                normal.append(sample)
            if frame in focus:
                witnesses.append(sample)
    if not normal or {r["frame"] for r in witnesses} != focus:
        raise ValueError("missing normal frames or requested original Wheel")
    return dict(run=run.name, issued=len(parents), held=len(held), matched_normal=len(normal),
                normal_tick_wall_ms=summary([r["tick"]["wall_ns"] for r in normal]),
                slowest=sorted(normal, key=lambda r: -r["tick"]["wall_ns"])[:5],
                held_witnesses=[r for r in normal if r["nearest_controller_held"]], focus=witnesses)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--frame", action="append", type=int, default=[])
    args = parser.parse_args()
    print(json.dumps(audit(args.run, set(args.frame)), indent=2))
