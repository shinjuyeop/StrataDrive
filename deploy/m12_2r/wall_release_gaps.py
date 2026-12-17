"""Attribute missed releases on the 10 ms CARLA Host grid to measured intervals.

Use one Host clock. The publication fields stored on the next receipt refer to
the preceding frame. A gap in trace coverage is not a missed grid release.
"""
import argparse
from contextlib import closing
from itertools import zip_longest
import json
from pathlib import Path
import sqlite3

from audit_wall import require


def gaps(receipts, step, count, skipped):
    require(step == 10_000_000 and count > 1, "expected a nonempty 100 Hz wall capture")
    prior = None
    events = []
    observed = 0
    for current in receipts:
        observed += 1
        if prior is not None:
            require(int(current["frame"]) == int(prior["frame"]) + 1, "physical trace gap")
            start = int(prior["wall_release_ns"])
            delta = int(current["wall_release_ns"]) - start
            # During precharge the port may delay the next grid phase by
            # less than one period. This is not a lost release.
            require(delta >= step, "nonmonotonic wall grid")
            if delta >= 2 * step:
                fields = ("wall_first_due_pump_ns", "wall_selected_pump_ns", "wall_stage_admission_ns",
                          "wall_staged_ns", "wall_applied_ns", "wall_postphysics_ns",
                          "physics_acquisition_end_ns")
                tail = ("previous_receipt_encode_begin_ns", "previous_receipt_encode_end_ns",
                        "previous_receipt_queued_ns", "previous_receipt_published_ns")
                times = {k: int(prior[k]) - start for k in fields if int(prior.get(k, 0))}
                times.update({k: int(current[k]) - start for k in tail if int(current.get(k, 0))})
                stamps = list(times.values())
                require(stamps and stamps == sorted(stamps) and 0 <= stamps[0] and stamps[-1] < delta,
                        "missing or inconsistent Host timing")
                crossed = next((k for k, v in times.items() if v >= step), None)
                events.append(dict(frame=int(prior["frame"]), next_frame=int(current["frame"]),
                                   skipped=delta // step - 1, release_delta_ns=delta,
                                   expired_during_physics=prior["wall_authority_expired_during_physics"],
                                   first_at_or_after_period=crossed, offsets_ns=times))
        prior = current
    require(observed == count and sum(e["skipped"] for e in events) == skipped,
            "release reconstruction differs from CARLA counters")
    return events


def compare_expiry(receipts, journal, summary):
    """Join the original wall expiry, even if the final frame has no successor."""
    summary.update(frames=0, expired_at_apply=0, expired_after_apply=0, violations=[])
    for r, row in zip_longest(receipts, journal):
        require(r is not None and row is not None, "journal coverage differs")
        frame, ticket, app, applied, acquired, expiry = row
        require((frame, ticket, app, applied, acquired) == tuple(int(r[k]) for k in
                ("frame", "ticket", "application", "wall_applied_ns", "physics_acquisition_end_ns")),
                "journal and trace identify different physical intervals")
        require(0 < applied <= acquired and expiry > 0, "invalid wall interval or authority")
        require((acquired >= expiry) == r["wall_authority_expired_during_physics"],
                "journal and trace disagree on authority expiry")
        summary["frames"] += 1
        if acquired >= expiry:
            summary["expired_at_apply" if applied >= expiry else "expired_after_apply"] += 1
            summary["violations"].append(dict(frame=frame, ticket=ticket, expiry_ns=expiry,
                remaining_at_apply_ns=expiry-applied, remaining_at_acquisition_end_ns=expiry-acquired,
                apply_to_acquisition_end_ns=acquired-applied))
        yield r


def audit(run, *, journal=False):
    path = run / "trial"
    trial = json.loads((path / "result.json").read_bytes())
    binding = trial["binding"]

    def receipts():
        with (path / "trace.jsonl").open() as stream:
            for line in stream:
                record = json.loads(line)
                if not record["receipt"]:
                    require(int(record["frame"]) == int(binding["frame"]), "missing receipt")
                    continue
                r = record["receipt"]
                require(r["run"] == binding["run"] and r["actor"] == binding["actor"]
                        and r["session"] == binding["session"], "mixed sessions")
                yield r

    args = int(binding["model_step_ns"]), trial["completed_physics"], trial["skipped_wall_releases"]
    if not journal:
        return dict(run=binding["run"], gaps=gaps(receipts(), *args))
    database = (path / "native-ev.sqlite").resolve()
    # Inspect sealed evidence without creating or writing SQLite sidecars.
    for suffix in ("-wal", "-journal"):
        sidecar = database.with_name(database.name + suffix)
        require(not sidecar.exists() or not sidecar.stat().st_size, "journal is not checkpointed")
    uri = database.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        session, = db.execute("SELECT run, session, actor, generation, drained FROM session")
        require(session == (binding["run"], int(binding["session"]), int(binding["actor"]),
                            int(binding["physics"]["generation"]), 1), "wrong or undrained journal")
        rows = db.execute("SELECT frame, ticket, application, applied, acquired_end, expiry "
                          "FROM receipt ORDER BY frame")
        summary = {}
        missed = gaps(compare_expiry(receipts(), rows, summary), *args)
    return dict(run=binding["run"], gaps=missed, authority=summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--journal", action="store_true",
                        help="compare applied and acquired times to original authority in the drained journal")
    options = parser.parse_args()
    print(json.dumps(audit(options.run, journal=options.journal), indent=2))
