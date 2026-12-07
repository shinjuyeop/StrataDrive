"""Reconstruct the first Drive local-input rejection using original Host and NX evidence."""

import argparse
import csv
import json
from pathlib import Path
import sqlite3


def diagnose(run):
    nx, host = run / "nx", run / "trial"
    fault = json.loads((nx / "rear-1-drive.carla-drive-fault.json").read_bytes())
    if fault is None:
        return {"fault": None, "observed_ns": None}
    if fault["fault"] != 5:
        return {"fault": fault["fault"], "observed_ns": fault["observed_ns"]}
    at = fault["observed_ns"]
    ages, failed = {}, []
    for name, key in (("wheel", "held_speed"), ("hv", "held_hv")):
        sample = fault[key]
        if sample is None:
            failed.append(name + "_missing")
            continue
        for field in ("source", "dependency"):
            age = at - sample[field + "_ns"]
            limit = fault[
                "hv_dependency_age_ns"
                if (name, field) == ("hv", "dependency")
                else "local_age_ns"
            ]
            ages[name + "_" + field] = age
            if age < 0 or age > limit:
                failed.append(name + "_" + field)
    wheel, hv = fault["held_speed"], fault["held_hv"]
    if wheel and hv:
        skew = abs(wheel["source_ns"] - hv["source_ns"])
        ages["skew"] = skew
        if skew > fault["local_skew_ns"]:
            failed.append("skew")
    result = dict(
        fault=fault["fault"],
        observed_ns=at,
        ages_ns=ages,
        first_rejected_inputs=failed,
        limits_ns={
            k: fault[k]
            for k in ("local_age_ns", "hv_dependency_age_ns", "local_skew_ns")
        },
    )
    if not hv:
        return result
    frame = hv["sequence"]

    def around(path, names):
        with path.open() as stream:
            return {
                int(row["frame"]): {key: int(row[key]) for key in names}
                for row in csv.DictReader(stream)
                if frame - 1 <= int(row["frame"]) <= frame + 1
            }

    plant = around(
        nx / "carla-sensors.csv",
        ("received_ns", "host_source", "host_dependency", "nx_dependency"),
    )
    ev = around(
        host / "native-ev-sources.csv",
        ("matched_original", "begin_wheel", "coil", "ev_dependency"),
    )
    with sqlite3.connect(
        (host / "native-ev.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    ) as db:
        receipts = {
            i: dict(acquired=a, acquired_end=b, applied=c)
            for i, a, b, c in db.execute(
                "SELECT frame,acquired,acquired_end,applied FROM receipt WHERE frame BETWEEN ? AND ?",
                (frame - 1, frame + 1),
            )
        }
        if frame in ev:
            original = ev[frame]["matched_original"]
            match = db.execute(
                "SELECT frame FROM receipt WHERE acquired=? AND frame<=?",
                (original, frame),
            ).fetchall()
            result["matched_original_receipt_frames"] = [row[0] for row in match]
    result.update(frame=frame, plant=plant, ev=ev.get(frame), physical=receipts)
    if frame in ev and frame in plant:
        dependency = ev[frame]["ev_dependency"]
        result["limiting_host_sources"] = [
            name
            for name in ("matched_original", "begin_wheel", "coil")
            if ev[frame][name] == dependency
        ]
        result["provenance_checks"] = dict(
            ev_to_plant=plant[frame]["host_dependency"] == dependency,
            plant_to_drive=plant[frame]["nx_dependency"] == hv["dependency_ns"],
            previous_wheel=receipts.get(frame - 1, {}).get("acquired")
            == ev[frame]["begin_wheel"]
            == dependency,
        )
    if frame + 1 in plant:
        result["next_plant_receipt_after_fault_ns"] = (
            plant[frame + 1]["received_ns"] - at
        )
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run", type=Path)
    print(json.dumps(diagnose(cli.parse_args().run), indent=2))
