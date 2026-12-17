"""Attribute missed releases on the 10 ms CARLA Host grid to measured intervals.

Use one Host clock. The publication fields stored on the next receipt refer to
the preceding frame. A gap in trace coverage is not a missed grid release.
"""
import argparse
import json
from pathlib import Path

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


def audit(run):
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

    return dict(run=binding["run"], gaps=gaps(receipts(), int(binding["model_step_ns"]),
                trial["completed_physics"], trial["skipped_wall_releases"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(audit(parser.parse_args().run), indent=2))
