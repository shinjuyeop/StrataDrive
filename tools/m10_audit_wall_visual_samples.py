"""Rejoin sampled original actor state to the independently inspected camera exposure."""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path

from m10_compare_completed_scene import transform_error
from m10_compare_visual_scene import measured
from m10_native_read_freshness import indexed


def compare_actors(source, renderer, clones, kinds, counts, maxima, differences):
    src = indexed(source, "actor")
    dst = indexed(renderer, "actor")
    if set(src) != set(clones) or set(dst) != set(clones.values()):
        raise ValueError("visual actor inventory differs from the bound clone map")
    for actor, clone in clones.items():
        a, b = src[actor], dst[clone]
        if not a["present"] or not b["present"] or a["class"] != b["class"]:
            raise ValueError("actor class or identity")
        kind = kinds[actor]
        if kind.startswith("vehicle."):
            if a["vehicle_light_state"] != b["vehicle_light_state"]:
                differences[kind + "/vehicle_light_state"] += 1
            counts["vehicle_light_states"] += 1
        left, _ = measured(a, set())
        right, _ = measured(b, set())
        if left.keys() != right.keys():
            raise ValueError("visual component inventory")
        for component, original in left.items():
            applied = right[component]
            if original.keys() != applied.keys():
                raise ValueError("visual component field inventory")
            for key, value in original.items():
                actual = applied[key]
                if key == "bones":
                    aa, bb = indexed(value, "name"), indexed(actual, "name")
                    if aa.keys() != bb.keys() or any(side.get("parallel_evaluation") or side.get("bones_truncated")
                        or side["declared_bones"] != len(aa) for side in (original, applied)):
                        raise ValueError("incomplete bone inventory")
                    for name, bone in aa.items():
                        other = bb[name]
                        if (bone["parent"], bone["visibility"]) != (other["parent"], other["visibility"]):
                            differences[kind + "/bone_hierarchy_or_visibility"] += 1
                        errors = transform_error(bone["component_transform_cm_xyzw_scale"], other["component_transform_cm_xyzw_scale"])
                        group = kind + ("/wheel" if "wheel" in name.lower() else "/bone")
                        maxima[group] = list(map(max, maxima[group], errors))
                    counts[key] += len(aa)
                elif key.endswith("transform_cm_xyzw_scale"):
                    errors = transform_error(value, actual)
                    group = kind + "/" + key
                    maxima[group] = list(map(max, maxima[group], errors))
                else:
                    if value != actual:
                        differences[kind + "/" + key] += 1
                    if key == "materials":
                        counts["material_slots"] += len(value)
                        counts["unsupported_material_parameters"] += sum(len(m.get("unsupported_parameters", ())) for m in value)


def audit(run):
    cap = run / "capture"
    read = lambda name: json.loads((cap / name).read_bytes())
    if not json.loads((run / "server.json").read_bytes()).get("wall_scene_samples"):
        raise ValueError("unregistered sampling mode")
    catalog = read("paired/catalog.json")["catalog"]
    renderer = read("paired/renderer/result.json")
    clones = {r["source_actor_id"]: r["clone_actor_id"] for r in renderer["clones"]}
    kinds = {r["id"]: r["blueprint"] for r in catalog["actors"]}
    with gzip.open(cap / "trace.jsonl.gz", "rt") as stream:
        receipts = {int(r["frame"]): r for line in stream if (r := json.loads(line)["receipt"])}
    events = [e for e in read("events.json") if e["op"] == "receipt_wheels"]
    windows = read("paired/source.json")["query_timings"]
    samples = {}
    for e, window in zip(events, windows, strict=True):
        response = e["response"]
        visual = response.get("visual_sample")
        if visual is None:
            continue
        receipt = response["receipt"]
        frame = int(receipt["frame"])
        if (frame % 400 >= 24 or receipt != receipts[frame] or frame != int(window["frame"])
                or not window["begin_ns"] <= int(response["wall_wheels"]["begin_ns"])
                <= int(response["wall_wheels"]["end_ns"]) <= int(visual["begin_ns"])
                <= int(visual["end_ns"]) <= e["wall_ns"] <= window["end_ns"]):
            raise ValueError("source visual is outside authenticated completed receipt")
        samples.setdefault(frame, []).append((window["end_ns"], visual))
    ticks = indexed(renderer["ticks"], "renderer_frame")
    mapped = indexed(renderer["mapped"], "renderer_frame")
    raw = indexed(renderer["raw"], "frame")
    inspected = {int(r["frame"]): r for r in renderer["visual_samples"]}
    expected = {f for f, t in ticks.items() if t["physical_frame"] % 400 < 24}
    if inspected.keys() != expected or len(inspected) != len(renderer["visual_samples"]):
        raise ValueError("renderer missed a scheduled observation")
    counts, differences = Counter(), Counter()
    maxima = defaultdict(lambda: [0., 0., 0.])
    rows = []
    for f in sorted(expected & mapped.keys()):
        t, m, r, obs = ticks[f], mapped[f], raw[f], inspected[f]
        physical = t["physical_frame"]
        if (physical != m["physical_frame"] or t["scene_sha256"] != m["scene_sha256"]
                or round(obs["source_seconds"] * 1e9) != t["renderer_source_ns"]
                or t["renderer_source_ns"] != r["source_ns"] or r["received_wall_ns"] != m["callback_received_ns"]
                or not t["tick_end_ns"] <= int(obs["acquired_begin_ns"]) <= int(obs["acquired_end_ns"])):
            raise ValueError("visual inspection linked to a different exposure")
        options = [visual for end, visual in samples.get(physical, ()) if end <= t["apply_begin_ns"]]
        if len(options) != 1:
            raise ValueError("missing or ambiguous original inspection on an exposed frame")
        compare_actors(options[0]["actors"], obs["actors"], clones, kinds, counts, maxima, differences)
        rows.append(dict(physical_frame=physical, renderer_frame=f, ticket=receipts[physical]["ticket"],
                         scene_sha256=m["scene_sha256"], bgra_sha256=r["bgra_sha256"], rgb_sha256=r["rgb_sha256"]))
    if not rows:
        raise ValueError("no independently rejoined source and renderer exposures")
    return dict(scope="Measured fields of scheduled camera exposures in one live Host run",
                measured_images=len(rows), mapped_images=len(mapped), sampled_ticks=len(expected),
                sampled_source_frames=len(samples), comparisons=dict(counts), unequal_fields=dict(differences),
                maximum_errors_cm_degrees_scale=dict(maxima), frames=rows,
                complete_scene=False, native_publications=renderer["perception_publications"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x") as stream:
        json.dump(audit(args.run), stream, indent=2, allow_nan=False)
        stream.write("\n")
