"""Quantify the effect of verifying every native packet at no additional cost."""
import argparse
from bisect import bisect_right
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools"))
from m10_native_read_freshness import indexed, timing


def report(root, audit):
    capture = root / "capture"
    read = lambda n: json.loads((capture / n).read_bytes())
    renderer = read("paired/renderer/result.json")
    boxes = indexed(renderer["inference"], "renderer_frame")
    mapped = indexed(renderer["mapped"], "renderer_frame")
    with (capture / "native-perception.jsonl").open() as f:
        states = indexed([json.loads(l)["perception"] for l in f], "observed_wall_ns")
    packets = audit["frames"]
    arrivals = [r["received_ns"] for r in packets]
    start = read("native.json")["initial"]
    stop = start + renderer["endurance_seconds"] * 1_000_000_000
    # Include every mapped camera exposure, including any superseded before
    # inference. Only the measured-arrival comparison depends on completed boxes.
    exposures = {f: dict(callback_ns=r["callback_received_ns"],
                         original_acquisition_ns=r["original_acquisition_begin_ns"])
                 for f, r in mapped.items()}
    by_callback = sorted((r["callback_ns"], f) for f, r in exposures.items())
    callback_times = [t for t, _ in by_callback]
    callback_cost_ms = (0, 10, 20, 30, 40)
    coverage = {ms: 0 for ms in callback_cost_ms}
    armed = actual = possible = unavailable_streak = max_streak = 0
    with (capture / "native-render-releases.csv").open() as f:
        for r in csv.DictReader(f):
            begin, end = int(r["service_begin_ns"]), int(r["checked_ns"])
            if not int(r["armed"]) or not start <= begin <= end < stop:
                continue
            armed += 1
            actual += r["outcome"] == "time_eligible"
            i = bisect_right(arrivals, begin) - 1
            eligible = False
            if i >= 0 and packets[i]["timing"] == "time_eligible" and packets[i]["source_received_ns"]:
                frame = packets[i]["renderer_frame"]
                state = dict(states[int(r["state_poll_ns"])], observed_wall_ns=end)
                eligible = timing(state, boxes[frame], mapped[frame]) == "time_eligible"
            possible += eligible
            # Retain actual exposures, callbacks and native state. Count every
            # still-eligible callback even if another callback arrived later.
            poll = int(r["state_poll_ns"])
            if poll:
                state = dict(states[poll], observed_wall_ns=end)
                left = bisect_right(callback_times, end-100_000_000)
                right = bisect_right(callback_times, begin)
                margins = [begin - t for t, f in by_callback[left:right]
                           if timing(state, exposures[f], mapped[f]) == "time_eligible"]
                if margins:
                    available = max(margins)
                    for ms in callback_cost_ms:
                        coverage[ms] += available >= ms * 1_000_000
            unavailable_streak = 0 if eligible else unavailable_streak+1
            max_streak = max(max_streak, unavailable_streak)
    in_window = lambda t: start <= t < stop
    window_callbacks = sum(in_window(r["received_wall_ns"]) for r in renderer["raw"])
    window_completions = sum(in_window(r["end_ns"]) for r in boxes.values())
    after_callback = coverage[0]
    if not 0 < armed or not 0 <= actual <= possible <= after_callback <= armed:
        raise ValueError("incompatible real and counterfactual release counts")
    return dict(scope="Observed native arrival and release times, hypothetical scene proof on every received packet at zero additional cost.",
                camera_target_hz=renderer["target_camera_wall_hz"],
                control_window_seconds=renderer["endurance_seconds"],
                complete_sensor_callbacks_in_window=window_callbacks,
                sensor_callback_hz_in_window=window_callbacks / renderer["endurance_seconds"],
                detector_completions_in_window=window_completions,
                replaced_pending_inferences=renderer["inference_pending_replaced"],
                mapped_camera_callbacks=len(exposures),
                hypothetical_release_coverage_by_post_callback_ms=coverage,
                armed_releases=armed, observed_visual_and_time_eligible=actual,
                time_eligible_if_all_visually_verified=possible,
                without_a_timely_packet_even_then=armed-possible,
                time_eligible_if_detection_transport_and_verification_completed_at_actual_callback=after_callback,
                unavailable_even_at_zero_post_callback_cost=armed-after_callback,
                longest_consecutive_armed_releases_without_timely_packet=max_streak)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("wire", type=Path)
    a = p.parse_args()
    print(json.dumps(report(a.run, json.loads(a.wire.read_bytes())), indent=2))
