"""Read-only Orin terminal power witness for the isolated S01 link fault.

Consume a private SSH stream. There is no handle to the Plant or its
authority. Stream completion is not an EndAck on the severed connection.
"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import sys
import time
from uuid import UUID


def check(ok, message):
    if not ok:
        raise ValueError(message)


class Witness:
    def __init__(self):
        self.binding = None
        self.seq = self.tick = self.frame = self.source = self.low = self.report = 0
        self.phases = []
        self.sample = self.kind = None
        self.measured = self.decisions = self.holds = self.used = 0
        self.last = self.durable = None
        self.digest = sha256()

    def accept(self, data):
        check(self.durable is None and 0 < len(data) <= 512 and data.endswith(b"\n") and
              data.count(b"\n") == 1, "framing")
        fields = data.decode("ascii").strip().split(",")
        check(len(fields) == 18, "column count")
        run, *rest, self.kind = fields
        check(str(UUID(run)).upper() == run.upper(), "run identity")
        session, actor, generation, application, seq, tick, frame, source, dep, phase, blocked = map(int, rest[:11])
        amps, volts = map(float, rest[11:13])
        contacts, durable, report = map(int, rest[13:])
        key = (run, session, actor, generation, application)
        check(min(key[1:]) > 0 and (self.binding is None or self.binding == key), "binding changed")
        check(seq == self.seq + 1 and report > 0 and report >= self.report,
              "reordered or missing report")
        self.binding, self.seq, self.report = key, seq, report
        self.digest.update(data)
        if self.kind == "F":
            check(tick == 0 and phase == blocked == contacts == -1 and amps == volts == -1 and source == dep == 0,
                  "malformed settlement")
            check(self.phases == [8, 9, 10, 1] and frame == self.frame == self.used == durable and self.last,
                  "incomplete power or settlement")
            self.durable = durable
            return True
        # M is the sensor after one physical settlement. D is a controller
        # decision. The two grids can have different phases. A held reading
        # must match exactly and cannot advance the dwell clock.
        values = (frame, source, dep, amps, volts, contacts)
        if self.kind == "M":
            check(tick == phase == blocked == durable == 0, "malformed measurement")
            check(frame > 0 and (not self.frame or frame == self.frame + 1), "sensor sequence")
            check(0 < dep <= source <= report and self.source < source and
                  (not self.source or source - self.source <= 50_000_000) and
                  report - dep <= 70_000_000 and report - source <= 50_000_000, "sensor age")
            check(0 <= contacts <= 7 and math.isfinite(amps) and math.isfinite(volts) and volts >= 0,
                  "invalid power values")
            if abs(amps) > 5:
                self.low = 0
            if self.phases and self.phases[-1] in (10, 1):
                check(contacts == 0 and self.low, "unsafe return after opening")
                if self.phases[-1] == 1:
                    check(volts <= 30, "voltage returned after shutdown")
            self.measured += 1
            self.sample = values
            self.frame, self.source = frame, source
            return False

        self.decisions += 1
        check(self.kind == "D" and durable == 0 and blocked == 0 and 0 < tick <= report and
              (not self.tick or tick == self.tick + 10_000_000), "terminal clock or blocked")
        self.tick = tick
        if not self.phases or self.phases[-1] != phase:
            self.phases.append(phase)
            check(self.phases == [8, 9, 10, 1][:len(self.phases)], "phase order")
        if not frame:
            check(not self.frame and source == dep == 0 and phase == 8 and
                  contacts == -1 and amps == volts == -1, "missing power sample")
            return False
        check(self.sample == values and source <= tick and
              tick - dep <= 70_000_000 and tick - source <= 50_000_000, "not latest valid sensor")
        self.holds += int(self.used == frame)
        self.used = frame
        self.low = (self.low or source) if abs(amps) <= 5 else 0
        if phase == 9:
            check(self.low and source - self.low >= 20_000_000, "insufficient low-current dwell")
        if phase in (10, 1):
            check(self.low and contacts == 0, "contactors remain closed")
        if phase == 1:
            check(volts <= 30, "bus not discharged")
        self.last = dict(current_a=amps, bus_v=volts, contact_bits=contacts)
        return False

    def summary(self):
        check(self.durable is not None, "missing final settlement")
        return dict(binding=self.binding, rows=self.seq, phases=self.phases, last=self.last,
                    measurements=self.measured, decisions=self.decisions, held_decisions=self.holds,
                    frame=self.frame, durable=self.durable, last_source=self.source,
                    sha256=self.digest.hexdigest(), observer=platform.machine(), original_end_ack=False)


def receive(lines, out):
    witness = Witness()
    lines = iter(lines)
    for data in lines:
        received = time.monotonic_ns()
        final = witness.accept(data)
        checked = time.monotonic_ns()
        out.write(json.dumps(dict(sequence=witness.seq, received=received, checked=checked,
                                  digest=witness.digest.hexdigest()), separators=(",", ":")) + "\n")
        out.flush()
        if final:
            break
    check(next(lines, None) is None, "unexpected data after final")
    return witness.summary()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x") as output:
        json.dump(receive(sys.stdin.buffer, sys.stdout), output, indent=2, allow_nan=False)
        output.write("\n")
