"""Reconcile the Orin power witness with Host receipts and controller decisions."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from audit_link_shutdown import manifest, physical_receipts
from s01_power_witness import Witness, check


def verify(root, echoes, summary):
    hashes = manifest(root)
    binding, receipts, start, last, selected, latest = physical_receipts(root, hashes)
    samples = root / "trial/native-terminal-samples.csv"
    hashes["trial/native-terminal-samples.csv"] = hashlib.sha256(samples.read_bytes()).hexdigest()
    with samples.open() as stream:
        sensors = list(csv.DictReader(stream))
    with (root / "trial/native-terminal-power.csv").open() as stream:
        terminal = list(csv.DictReader(stream))
    # The first eligible interval has a wheel acquisition after protection.
    # A missing prefix must fail even if the received sequence is contiguous.
    first = min(frame for frame, (_, dep, _) in receipts.items() if dep >= selected)
    check(first > start and len(sensors) == last - first + 1, "missing physical observations")
    observer = json.loads(summary.read_bytes())
    w = Witness()
    latency = []
    previous = last_echo = 0
    with echoes.open() as log:
        for row in map(json.loads, log):
            raw = row["data"].encode("ascii")
            if w.accept(raw):
                check(w.frame == last, "wrong final frame")
            check(row["sequence"] == w.seq and row["digest"] == w.digest.hexdigest(), "receipt mismatch")
            check(previous <= row["received"] <= row["checked"], "observer clock")
            check(max(last_echo, w.report) <= row["read"] <= row["echo"], "Host clock")
            previous, last_echo = row["checked"], row["echo"]
            if w.kind == "F":
                continue
            fields = raw.decode().split(",")
            if w.kind == "M":
                check(w.measured <= len(sensors) and w.frame == first + w.measured - 1, "extra sensor")
                t = sensors[w.measured - 1]
                acquired, dep, coils = receipts[w.frame]
                check((w.source, int(fields[9])) == (acquired, dep), "wrong physical dependency")
                if w.phases and w.phases[-1] in (10, 1):
                    check(coils & 7 == 0, "energized after opening")
                latency.append(last_echo - acquired)
            else:
                check(w.decisions <= len(terminal), "extra decision")
                t = terminal[w.decisions - 1]
                if w.decisions == 1:
                    check(0 <= w.tick - selected <= 10_000_000, "first tick outside release")
                check([int(fields[i]) for i in (6, 10, 11)] ==
                      [int(t[k]) for k in ("tick", "phase", "blocked")], "decision identity")
                if w.phases[-1] in (10, 1):
                    check(receipts[w.frame][2] & 7 == 0, "decision coil mismatch")
            check(list(map(int, fields[7:10])) == [int(t[k]) for k in ("frame", "source", "dependency")],
                  "measurement identity")
            check(float(fields[12]) == float(t["current_a"] or -1) and
                  float(fields[13]) == float(t["bus_v"] or -1) and
                  int(fields[14]) == int(t["contact_bits"]), "different terminal measurement")
    calculated = w.summary()
    check(w.binding == (binding["run"], int(binding["session"]), int(binding["actor"]),
                        int(binding["physics"]["generation"]), int(binding["application"])), "session mismatch")
    check(len(terminal) == w.decisions and len(sensors) == w.measured, "incomplete stream")
    calculated["binding"] = list(calculated["binding"])
    check(observer["observer"] == "aarch64", "observer platform")
    calculated["observer"] = observer["observer"]
    check(calculated == observer, "observer summary differs")
    return dict(terminal=observer, round_trip_upper_ns=max(latency), first_sensor=first,
                final_power_round_trip_ns=latency[-1], final_settlement_round_trip_ns=last_echo - w.report,
                all_power_within_50ms=max(latency) <= 50_000_000, last_plant_actual=latest,
                original_end_ack=False, original_link_recovered=False, host_hashes=hashes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("run", "echoes", "summary"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.run, args.echoes, args.summary), indent=2, allow_nan=False))
