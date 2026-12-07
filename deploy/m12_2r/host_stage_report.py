"""Measure original Host proof publication, admission and post-physics acquisition times."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from inspect_interrupted_release import receipts
from release_margins import distribution


def measure(run):
    trial = run / "trial"
    binding = json.loads((trial / "result.json").read_text())["binding"]
    publications = defaultdict(list)
    counts = defaultdict(list)
    status_path = trial / "native-recording.json"
    status = json.loads(status_path.read_text()) if status_path.exists() else None
    detail = "complete"
    if status:
        if status["profile"] == "runtime":
            detail = "omitted by profile"
        elif status["writer_failed"]:
            detail = "writer failed"
    if detail == "complete":
        with (trial / "native-publication.csv").open() as stream:
            last_sequence = 0
            for row in csv.DictReader(stream):
                sequence = int(row["sequence"])
                observed = int(row["observed_nx"])
                received, begin, end = (int(row[k]) for k in
                                        ("received_host", "publish_begin_host", "publish_end_host"))
                if sequence <= last_sequence or not 0 < received <= begin <= end:
                    raise ValueError("invalid Plant publication order")
                publications[observed].append(end)
                counts["received_to_publication"].append(end - received)
                last_sequence = sequence
    unmatched = 0
    for row in receipts(run / "engine-spool", binding):
        actual = row["original_actual"]
        if not actual["admitted_actual"]["normal"]:
            continue
        due, first, pump, admission, staged, applied, acquired = (
            int(row[k]) for k in ("wall_release_ns", "wall_first_due_pump_ns", "wall_selected_pump_ns",
                                  "wall_stage_admission_ns", "wall_staged_ns", "wall_applied_ns",
                                  "physics_acquisition_end_ns"))
        if not pump <= admission <= staged <= applied <= acquired or admission < due:
            raise ValueError("invalid UE stage order")
        if first:
            if first < due:
                raise ValueError("invalid first due pump")
            counts["release_to_first_due_pump"].append(first - due)
        counts["pump_to_admission"].append(admission - pump)
        counts["admission_to_stage"].append(staged - admission)
        counts["stage_to_prephysics"].append(applied - staged)
        counts["prephysics_to_acquisition_end"].append(acquired - applied)
        observed = int(actual["native"]["observed_ns"])
        # The producer and reader can overlap. Attribute a time difference only
        # when exactly one completed publication precedes entry into the pump.
        earlier = [t for t in publications.get(observed, ()) if t <= pump]
        if len(earlier) == 1:
            counts["publication_to_selected_pump"].append(pump-earlier[0])
        else:
            unmatched += 1
    return dict(publication_detail=detail, unmatched_publication=unmatched if detail=="complete" else None,
                durations={key: distribution(values) for key, values in counts.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(measure(parser.parse_args().run), indent=2))
