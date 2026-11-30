"""Replay verified native packets at their original reception and controller releases."""
import argparse
import csv
import json
from pathlib import Path

from m10_native_read_freshness import indexed, timing


def compare(capture, wire):
    def read(name):
        return json.loads((capture / name).read_bytes())

    renderer = read("paired/renderer/result.json")
    boxes = indexed(renderer["inference"], "renderer_frame")
    mapped = indexed(renderer["mapped"], "renderer_frame")
    packets = indexed(wire["frames"], "renderer_frame")
    states = indexed([json.loads(s)["perception"] for s in
                      (capture / "native-perception.jsonl").read_bytes().splitlines()], "observed_wall_ns")
    with (capture / "native-render-releases.csv").open() as stream:
        releases = [{k: int(v) if k != "outcome" else v for k, v in r.items()} for r in csv.DictReader(stream)]
    start = read("native.json")["initial"]
    releases = [r for r in releases if start <= r["service_begin_ns"] <= r["checked_ns"] < start + 30_000_000_000]
    committed = read("native-rejoin.json")["committed_ns"]
    rows = []
    for age in (100, 150, 200):
        def eligible(p, poll, now):
            f = p["renderer_frame"]
            if not (p["source_received_ns"] and p["received_ns"] <= now and poll in states
                    and p["epoch"] == (43 if committed and now >= committed else 42)
                    and p["timing"] in ("time_eligible", "scene_wall_expired", "physical_source_expired", "callback_expired")):
                return False
            return timing(dict(states[poll], observed_wall_ns=now), boxes[f], mapped[f], age*1_000_000) == "time_eligible"

        received = {f for f, p in packets.items() if eligible(p, p["poll_ns"], p["received_ns"])}
        seen = []
        for r in releases:
            f = r["renderer_frame"]
            if f not in received:
                continue
            p = packets[f]
            if (p["sampled"] and 0 < r["visual_received_ns"] <= r["service_begin_ns"]
                    and p["received_ns"] <= r["service_begin_ns"]
                    and eligible(p, r["state_poll_ns"], r["checked_ns"])):
                seen.append(r)
        rows.append(dict(scene_age_ms=age, packets=len(packets), source_and_time_at_receive=len(received),
                         both_witnesses_at_receive=sum(bool(packets[f]["visual_received_ns"]) for f in received),
                         releases=len(releases), both_witnesses_at_release=len(seen),
                         armed_person_releases=sum(bool(r["armed"] and any(d["class_id"] == 0 for d in
                             boxes[r["renderer_frame"]]["detections"])) for r in seen)))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("verified_wire", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.capture, json.loads(args.verified_wire.read_bytes())), indent=2))
