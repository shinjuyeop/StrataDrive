"""Evaluate a fixed, bounded ROI duty cycle on paired, previously measured predictions."""
import argparse
from collections import Counter
import json
from pathlib import Path

from m12_1b_quality import score


def compare(full, zoom, output):
    single, double = (json.loads(path.read_bytes()) for path in (full, zoom))
    exposures = Counter()
    chosen = []
    rows = []
    for first, second in zip(single["frames"], double["frames"], strict=True):
        identity = ("trial", "frame", "source", "rgb", "candidate_source")
        if any(first[key] != second[key] for key in identity):
            raise ValueError("paired ROI source identity")
        trial = first["trial"]
        # Fixed budget of at most one extra pass per four exposures in each trial.
        use = exposures[trial] % 4 == 0
        exposures[trial] += 1
        rows.append(second if use else first)
        if use:
            chosen.append(second["two_pass_ns"])
    output.mkdir()
    prediction = output / "predictions.json"
    prediction.write_text(json.dumps(dict(runtime=single["runtime"], frames=rows)))
    score(full, prediction, output / "score.json")
    (output / "schedule.json").write_text(
        json.dumps(
            dict(
                exposures=len(rows),
                second_passes=len(chosen),
                measured_second_pass_total_ns=chosen,
            )
        )
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("single", "zoom", "output"):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    compare(args.single, args.zoom, args.output)
