"""Replay the original native polls at successive stages of the recorded image pipeline."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools"))
from m10_native_read_freshness import analyze, indexed, timing, LIFETIME


def summarize(run):
    actual = analyze(run)
    capture = run / "capture"
    rendered = json.loads((capture / "paired/renderer/result.json").read_bytes())
    mappings = indexed(rendered["mapped"], "renderer_frame")
    inferences = indexed(rendered["inference"], "renderer_frame")
    if not set(inferences) <= set(mappings):
        raise ValueError("unknown inference frame")
    counts = Counter()
    for line in (capture / "native-perception.jsonl").read_text().splitlines():
        state = json.loads(line)["perception"]
        now = state["observed_wall_ns"]
        if not actual["start_wall_ns"] <= now < actual["stop_wall_ns"]:
            continue
        ready = set()
        for frame, mapping in mappings.items():
            acquired = mapping["original_acquisition_begin_ns"]
            callback = mapping["callback_received_ns"]
            if callback > now or now - acquired >= LIFETIME:
                continue
            image = dict(original_acquisition_ns=acquired, callback_ns=callback)
            if timing(state, image, mapping) != "time_eligible":
                continue
            ready.add("any_fresh_mapped_callback")
            if frame in inferences:
                row = inferences[frame]
                if not callback <= row["begin_ns"] <= row["end_ns"]:
                    raise ValueError("invalid original detector clock")
                if row["begin_ns"] <= now:
                    ready.add("any_fresh_started_inference")
                if row["end_ns"] <= now:
                    ready.add("any_fresh_completed_inference")
        counts.update(ready)
    completed = counts["any_fresh_completed_inference"]
    started = counts["any_fresh_started_inference"]
    callbacks = counts["any_fresh_mapped_callback"]
    total = actual["native_observations"]
    if not actual["eligible_observations"] <= completed <= started <= callbacks <= total:
        raise ValueError("stage coverage inconsistent with original timing replay")
    return dict(native_polls=total, mapped_images=len(mappings), completed_frames=len(inferences),
                eligible_with_any_mapped_callback=callbacks, eligible_with_any_started_inference=started,
                eligible_with_any_completed_inference=completed,
                eligible_with_latest_completed_result=actual["eligible_observations"],
                polls_without_fresh_mapped_callback=total - callbacks,
                actual_accepted=actual["actual_reported_accepted_results"],
                interpretation="Poll counts at the observed schedule. Immediate readiness at each stage and zero transport are counterfactual. All original clocks and exclusive freshness checks are retained.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(summarize(parser.parse_args().run), indent=2))
