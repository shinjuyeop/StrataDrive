"""Reconstruct normal-candidate availability at each actual CARLA physics release."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import struct

from audit_integrated import HEADER, admitted, proof_bytes, records, sent_observations
from inspect_interrupted_release import receipts
from release_margins import distribution
from timing_contract import MS, PERIOD, packet_limits


@dataclass
class Candidate:
    arrival: int
    observed: int
    normal: bool
    valid_shape: bool = False
    span_end: int = 0
    fresh_end: int = 0
    ue_ingested: int = 0


def changed_ingress(spool):
    """UE journals changes to the three Actuals or permission, including rejects."""
    result = {}
    with (spool / "ingress.idx").open("rb") as index, (spool / "ingress").open("rb") as data:
        while entry := index.read(16):
            offset, size = struct.unpack("=QQ", entry)
            if offset != data.tell() or size != 2112:
                raise ValueError("invalid UE ingress index or ABI")
            raw = data.read(size)
            at, observed, _ = struct.unpack_from("=3Q", raw)
            packets = []
            for pos in (24, 544, 1064, 1584):
                n, = struct.unpack_from("=Q", raw, pos)
                if n > 512:
                    raise ValueError("UE ingress packet size")
                packets.append(raw[pos+8:pos+8+n].hex() or None)
            if observed in result or raw[2104] not in (0, 1):
                raise ValueError("ambiguous UE ingress")
            result[observed] = at, packets, raw[2104]
    return result


def candidates(run, binding):
    board = ((seq, raw) for (kind, seq), _, raw in records(run / "nx/carla-wire.bin", binding)
             if kind == 4)
    result, wheels = [], {}
    ingress = changed_ingress(run / "engine-spool")
    bounds = None
    for (kind, seq), arrival, raw in records(run / "trial/native-wire.bin", binding):
        if kind == 3:
            _, low, high, _ = struct.unpack_from(">QqqQ", raw, HEADER.size)
            if bounds is not None and (low, high) != bounds:
                raise ValueError("changed clock bounds")
            bounds = low, high
            _, values, _ = sent_observations(raw)
            source, wheel = values[3]
            wheels[source + low] = wheel
            continue
        if next(board, None) != (seq, raw):
            raise ValueError(f"original NX Output differs at {seq}")
        observed, flags, packets, _ = proof_bytes(raw)
        row = Candidate(arrival, observed, bool(flags[1]))
        result.append(row)
        record = ingress.get(observed)
        if record:
            at, original, accepted = record
            if original != packets[:3] + [packets[-1]] or at < arrival:
                raise ValueError("UE ingress disagrees with physical wire")
            if accepted:
                row.ue_ingested = at
        if not row.normal:
            continue
        low, high = bounds
        _, limits, _, _ = packet_limits(tuple(packets))
        row.span_end = min(limits.values()) - high - PERIOD - 2 * MS
        row.fresh_end = observed + 4 * MS + 1 - high
        proof = dict(actual=packets[:3], commands=packets[3:6], release=packets[6:14],
                     credit=packets[14:21], permission=packets[-1])
        stamp = max(observed, arrival + low)
        try:
            admitted(proof, flags, stamp, stamp, int(binding["application"]), wheels)
            row.valid_shape = observed <= arrival + high
        except ValueError:
            pass
    if bounds is None:
        raise ValueError("missing clock exchange")
    return result, bounds


def inspect(run, output):
    trial = json.loads((run / "trial/result.json").read_text())
    binding = trial["binding"]
    if int(binding["wall_preview_reserve_ns"]) != 2 * MS or int(binding["model_step_ns"]) != PERIOD:
        raise ValueError("unexpected timing contract")
    rows, (low, high) = candidates(run, binding)
    arrivals = [row.arrival for row in rows]
    if arrivals != sorted(arrivals):
        raise ValueError("nonmonotonic arrivals")
    by_observation = {row.observed: row for row in rows if row.normal}
    due = int(trial["native_initial"]["initial"]) + PERIOD
    uncertain_grid = bool(int(trial["skipped_wall_releases"]))
    previous_expiry = None
    previous_normal = False
    counts, shapes, spans, margins = Counter(), Counter(), [], []
    kinds = ("shape_invalid_positive", "valid_shape_short", "complete", "shape_invalid_short")
    with output.open("x") as file:
        writer = csv.writer(file)
        writer.writerow(("frame", "due", "cutoff_exclusive", "window_end_exclusive", "first_valid_wire_arrival",
                         "first_valid_use", "selected_observation", "selected_span_lower_ns",
                         "selected_margin_including_freshness_ns", "first_matching_accepted_ue_ingress", *kinds, "verdict"))
        for r in receipts(run / "engine-spool", binding):
            state = r["original_actual"]
            a, n = state["admitted_actual"], state.get("native", {})
            apply = int(r["wall_applied_ns"])
            if not uncertain_grid and not due <= apply < due + PERIOD:
                raise ValueError(f"unreconciled UE grid at frame {r['frame']}")
            cutoff = min(due + PERIOD, previous_expiry) if previous_normal else due + PERIOD
            end = min(apply + 1, cutoff, int(state.get("host_protection_selected_ns", apply)) + 1)
            bucket = Counter()
            first = usable = seen = span = margin = None
            if not uncertain_grid:
                for i in range(max(0, bisect_right(arrivals, due) - 1), bisect_left(arrivals, end)):
                    c = rows[i]
                    t = max(c.arrival, due)
                    expires = min(c.span_end, c.fresh_end)
                    if not c.normal or t >= end or (i + 1 < len(rows) and arrivals[i+1] <= t):
                        continue
                    key = ("complete" if t < expires else "valid_shape_short") if c.valid_shape else (
                        "shape_invalid_positive" if t < expires else "shape_invalid_short")
                    bucket[key] += 1
                    if key == "complete":
                        if first is None:
                            first, usable = c.arrival, t
                        if c.ue_ingested and c.ue_ingested < min(end, expires):
                            seen = min(seen or c.ue_ingested, c.ue_ingested)
            if a["normal"]:
                actual = by_observation[int(n["observed_ns"])]
                gate = int(a["command_checked_through_ns"]) - PERIOD
                last_stage = min(apply, gate - low)
                if not actual.valid_shape or actual.arrival > last_stage:
                    raise ValueError("selected proof or clock reconstruction")
                span = actual.span_end - 1 - last_stage
                margin = min(actual.span_end, actual.fresh_end) - 1 - last_stage
                spans.append(span)
                margins.append(margin)
                verdict = "selected" if first is not None else "selected_outside_reconstructed_window"
            elif previous_normal and "host_protection_selected_ns" in state:
                verdict = ("complete_with_matching_ue_ingress_without_application" if seen else
                           "complete_on_wire_without_normal_application" if first is not None else "no_complete_on_wire")
            else:
                verdict = "non_normal_phase"
            if uncertain_grid:
                verdict = "grid_skip_window_unresolved"
            counts[verdict] += 1
            shapes.update(bucket)
            writer.writerow((r["frame"], None if uncertain_grid else due, None if uncertain_grid else cutoff,
                             None if uncertain_grid else end, first, usable, n.get("observed_ns"), span, margin, seen,
                             *(bucket[k] for k in kinds), verdict))
            previous_normal = bool(a["normal"])
            previous_expiry = int(a["exclusive_expiry_ns"])
            due += PERIOD
            if int(n.get("release_mask", 0)) == 255 and int(n.get("enable_ns", 0)):
                target = (int(n["enable_ns"]) - high + (high-low)//2 + 500000) % PERIOD
                due += min((target - due) % PERIOD, 500000)
    return dict(releases=dict(counts), candidate_counts=dict(shapes), selected_span=distribution(spans),
                selected_margin=distribution(margins), wall_skips=int(trial["skipped_wall_releases"]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("new_csv", type=Path)
    args = p.parse_args()
    print(json.dumps(inspect(args.run, args.new_csv), indent=2))
