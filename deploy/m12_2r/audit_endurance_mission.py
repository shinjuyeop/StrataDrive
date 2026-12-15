"""Verify the speed change, in-drive hold and restart in the original physical receipts."""

import argparse
import csv
import json
from pathlib import Path

from clock_profile import Profile


def mission_origin(run):
    with (run / "nx/central-1.events.csv").open() as stream:
        origins = [int(row["value"]) for row in csv.DictReader(stream)
                   if row["event"] == "carla-endurance-start"]
    if len(origins) != 1 or origins[0] <= 0:
        raise ValueError("expected one endurance mission from the active Central epoch")
    return origins[0]


class Mission:
    """With Active selected, observe only frames with three verified P05 parents."""

    def __init__(self, clock, origin, mode=None, *, allow_fallback=False):
        self.clock, self.origin, self.mode = clock, origin, mode
        self.allowed = {mode}
        if allow_fallback and mode == "learned":
            self.allowed.add("classical")
        self.previous = None
        self.interruptions = 0
        self.protected = False
        self.longest = dict.fromkeys(("initial", "reduced", "hold", "restart"), 0)
        self.since = {}
        self.band_since = None
        self.restart_confirmed = False
        self.restart_band = 0

    def observe(self, receipt, authority=None):
        wall = int(receipt["wall_applied_ns"])
        frame = int(receipt["frame"])
        actual = receipt["original_actual"]["admitted_actual"]
        speed = receipt["physics"]["body_forward_velocity_m_s"]
        normal = (actual["normal"] and not actual["protection"]
                  and (int(receipt["coil_bits"]) & 7) == 3 and authority in self.allowed)
        continuous = True
        if self.previous is not None:
            prior_frame, prior_wall = self.previous
            continuous = frame == prior_frame + 1 and 0 < wall - prior_wall <= 25_000_000
        self.previous = frame, wall
        if not continuous or not normal:
            self.band_since = None
            self.restart_confirmed = False
            self.since.clear()
            self.interruptions += 1
        if not normal:
            # Local braking can outlive the last certified peer exchange.
            # Never infer a mission time or credit a protected frame.
            self.protected |= bool(actual["protection"])
            return

        start, end = ((stamp - self.origin) / 1e9 for stamp in self.clock.bounds(wall))
        target = .45 <= speed <= .55
        valid = {
            "initial": 7 <= start <= end < 10 and target,
            "reduced": 19 <= start <= end < 22 and .25 <= speed <= .35,
            "hold": (31 <= start <= end < 34 and abs(speed) <= .01
                     and abs(actual["torque_nm"]) <= 1 and actual["pressure_pa"] >= 100000),
            "restart": 41 <= start <= end < 44 and target,
        }
        if start < 34 or not target:
            self.band_since = None
            self.restart_confirmed = False
        elif self.band_since is None:
            self.band_since = wall
        for phase, ok in valid.items():
            if ok:
                elapsed = wall - self.since.setdefault(phase, wall)
                self.longest[phase] = max(self.longest[phase], elapsed)
                if phase == "restart" and elapsed >= 2_000_000_000:
                    self.restart_confirmed = True
            else:
                self.since.pop(phase, None)
        # A later, unrelated cruise cannot make up for losing the restart band.
        if self.restart_confirmed:
            self.restart_band = max(self.restart_band, wall - self.band_since)

    def result(self, plateau_ms=None):
        duration = {phase: elapsed / 1e9 for phase, elapsed in self.longest.items()}
        result = dict(passed=not self.protected and all(value >= 2 for value in duration.values()),
                      uninterrupted_seconds=duration)
        if self.mode:
            result.update(authority=self.mode, interruptions=self.interruptions,
                          restart_target_band_s=self.restart_band / 1e9)
            result["passed"] &= self.interruptions == 0 and (
                plateau_ms is None or self.restart_band >= plateau_ms * 1_000_000)
        return result


def audit(run):
    mission = Mission(Profile(run), mission_origin(run))
    with (run / "trial/trace.jsonl").open() as stream:
        for line in stream:
            mission.observe(json.loads(line)["receipt"])
    return mission.result()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    result = audit(parser.parse_args().run)
    print(json.dumps(result, indent=2))
    raise SystemExit(int(not result["passed"]))
