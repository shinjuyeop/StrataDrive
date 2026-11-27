"""Rejoin the native receipt query, transmitted wheel offsets, and independent renderer readback."""
from dataclasses import replace
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from physical_ai.perception.wheel_observation_v1 import BONES, WheelObservation


def observations(source, receipts):
    readings = source["wheel_queries"]
    if len(readings) != len(source["query_timings"]):
        raise ValueError("wheel query count differs from the receipt query count")
    observed = {}
    for reading, query in zip(readings, source["query_timings"]):
        if reading is None:
            continue
        frame = int(query["frame"])
        if not query["begin_ns"] <= int(reading["begin_ns"]) <= int(reading["end_ns"]) <= query["end_ns"]:
            raise ValueError("wheel read outside authenticated query")
        wheels = WheelObservation.from_receipt_query(receipts[frame], reading, query["end_ns"])
        observed.setdefault(frame, []).append(wheels)
    return observed


def rejoin(scene, wheels, observed):
    if wheels is None or wheels not in observed.get(scene.frame, ()):
        raise ValueError("transmitted offsets differ from original completed-frame query")
    return replace(scene, wheels=wheels, acquired_end_ns=max(scene.acquired_end_ns, wheels.end_ns))


def compare(renderer, ticks, scenes, clones, mapped, observed):
    reads = renderer.get("wheel_readbacks", ())
    if len(reads) != len(ticks) or len({int(r["frame"]) for r in reads}) != len(reads):
        raise ValueError("missing or duplicate renderer wheel frame")
    maxima = [0.0, 0.0, 0.0]
    per_bone = {name: set() for name in BONES}
    exact_frames = 0
    exact_images = 0
    for read in reads:
        frame = int(read["frame"])
        tick = ticks[frame]
        scene = scenes[tick["physical_frame"]]
        wheels = scene.wheels
        rows = read["wheel_animation"]
        if (
            read["ok"] is not True
            or read["actor"] != clones[wheels.actor]["clone_actor_id"]
            or round(read["source_seconds"] * 1e9) != tick["renderer_source_ns"]
            or not tick["tick_end_ns"] <= int(read["begin_ns"]) <= int(read["end_ns"])
            or tuple(r["bone"] for r in rows) != BONES
        ):
            raise ValueError("wrong renderer wheel identity or readback bracket")
        exact = True
        for original, actual in zip(wheels.renderer_rows(), rows):
            per_bone[original["bone"]].add(tuple(original[k] for k in ("pitch", "yaw", "z_cm")))
            for i, key in enumerate(("pitch", "yaw", "z_cm")):
                delta = actual[key] - original[key]
                if not math.isfinite(delta):
                    raise ValueError("non-finite rendered wheel offset")
                distance = abs(math.remainder(delta, 360)) if i < 2 else abs(delta)
                maxima[i] = max(maxima[i], distance)
                exact = exact and distance == 0
        exact_frames += exact
        exact_images += exact and frame in mapped
    return dict(
        queried_physical_frames=len(observed),
        exported_scenes=len(scenes),
        renderer_ticks=len(reads),
        mapped_images=len(mapped),
        exact_renderer_ticks=exact_frames,
        exact_mapped_images=exact_images,
        distinct_source_offsets={k: len(v) for k, v in per_bone.items()},
        max_difference=dict(pitch_deg=maxima[0], yaw_deg=maxima[1], height_cm=maxima[2]),
    )


def audit_capture(root):
    """Allow wheel evidence from a protected run to be inspected on its own."""
    import hashlib
    import json

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "carla"))
    from evidence_io import json_rows
    from physical_ai.perception.scene_capture_v1 import ActorObservation, ReceiptSceneJoiner, catalog_digest
    from physical_ai.perception.scene_mailbox_v1 import ActorPose, SceneBinding, decode

    def read(name):
        return json.loads((root / name).read_bytes())

    data = read("paired/catalog.json")
    catalog, binding = data["catalog"], dict(data["binding"])
    for key in ("run", "scene_sha256", "model_sha256"):
        binding[key] = bytes.fromhex(binding[key])
    binding["actor_ids"] = tuple(binding["actor_ids"])
    binding = SceneBinding(**binding)
    if (
        catalog_digest(catalog) != binding.scene_sha256
        or catalog.get("wheel_observation") != "authenticated-game-thread-v1"
    ):
        raise ValueError("source catalog")
    receipts = {int(r["receipt"]["frame"]): r["receipt"] for r in json_rows(root / "trace.jsonl")}
    source = read("paired/source.json")
    events = [e for e in read("events.json") if e["op"] == "receipt_wheels"]
    if len(events) != len(source["wheel_queries"]):
        raise ValueError("missing authenticated receipt query")
    for event, reading, query in zip(events, source["wheel_queries"], source["query_timings"]):
        reply = event["response"]
        if (
            not query["begin_ns"] <= event["wall_ns"] <= query["end_ns"]
            or reply.get("ok") is not True
            or reply.get("wall_wheels") != reading
            or reply.get("receipt") != receipts.get(int(query["frame"]) if query["frame"] else None)
        ):
            raise ValueError("independent receipt event or wheel query mismatch")
    observed = observations(source, receipts)
    by_frame = {o["frame"]: o for o in source["observations"]}
    scenes, hashes = {}, {}
    for row in source["exports"]:
        packet = bytes.fromhex(row["packet_hex"])
        scene = decode(packet, binding)
        raw = dict(by_frame[scene.frame])
        raw["inventory"] = tuple(raw["inventory"])
        raw["actors"] = tuple(
            ActorPose(**{k: tuple(v) if isinstance(v, list) else v for k, v in a.items()})
            for a in raw["actors"]
        )
        receipt = receipts[scene.frame]
        joiner = ReceiptSceneJoiner(
            binding,
            tuple(catalog["world_actor_ids"]),
            catalog["ego_id"],
            int(receipt["session"]),
            catalog["geometry"],
        )
        joiner.add(ActorObservation(**raw))
        original = joiner.join(receipt, row["offered_wall_ns"])
        if (
            scene.frame in scenes
            or scene.wheels is None
            or scene.wheels.actor != catalog["ego_id"]
            or original is None
            or rejoin(original, scene.wheels, observed) != scene
        ):
            raise ValueError("transmitted scene does not reproduce original actor or wheel observation")
        scenes[scene.frame] = scene
        hashes[scene.frame] = hashlib.sha256(packet).hexdigest()
    renderer = read("paired/renderer/result.json")
    ticks = {t["renderer_frame"]: t for t in renderer["ticks"]}
    raw_frames = {r["frame"]: r for r in renderer["raw"]}
    mapped = {m["renderer_frame"]: m for m in renderer["mapped"]}
    if len(ticks) != len(renderer["ticks"]) or len(mapped) != len(renderer["mapped"]) or not mapped:
        raise ValueError("duplicate or missing renderer observations")
    for frame, tick in ticks.items():
        if hashes[tick["physical_frame"]] != tick["scene_sha256"]:
            raise ValueError("renderer wheel source packet")
    for frame, m in mapped.items():
        tick, raw = ticks[frame], raw_frames[frame]
        if (
            tick["physical_frame"] != m["physical_frame"]
            or tick["scene_sha256"] != m["scene_sha256"]
            or raw["source_ns"] != tick["renderer_source_ns"]
            or raw["received_wall_ns"] != m["callback_received_ns"]
        ):
            raise ValueError("wheel readback belongs to a different exposure")
    result = compare(
        renderer, ticks, scenes, {r["source_actor_id"]: r for r in renderer["clones"]}, mapped, observed
    )
    result.update(
        queries=len(events),
        queries_with_wheels=sum(r is not None for r in source["wheel_queries"]),
        actual_publications=renderer["perception_publications"],
        complete_scene=renderer["complete_visual_scene"],
    )
    return result


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(audit_capture(args.capture), indent=2) + "\n")
