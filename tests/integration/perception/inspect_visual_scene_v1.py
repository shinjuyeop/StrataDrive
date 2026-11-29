"""Inspect actual source/replica components while synchronous worlds are parked.

Preparation only: no native START, inference, control publication, or scene-fidelity
acceptance. The distinct server probe key is inherited, never written to evidence.
"""

import argparse
import hashlib
import math
import json
import os
import queue
from pathlib import Path
import sys
import time
import traceback

import carla

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


def write(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def inspect(args):
    args.output.mkdir(parents=True, exist_ok=False)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(10)
    actors = []
    camera = original = world = None
    arrivals = queue.Queue(maxsize=32)
    images = []
    report = dict(
        status="FAIL",
        role=args.role,
        inspected=[],
        errors=[],
        native_start=False,
        perception_publications=0,
        complete_scene_proof=False,
    )
    try:
        world = client.get_world()
        assert not any(
            a.type_id.startswith(("vehicle.", "walker.", "sensor."))
            for a in world.get_actors()
        )
        original = world.get_settings()
        settings = world.get_settings()
        settings.synchronous_mode = True
        settings.fixed_delta_seconds = 0.05
        settings.no_rendering_mode = args.role == "owner"
        world.apply_settings(settings)
        world.set_weather(carla.WeatherParameters.ClearNoon)
        for light in world.get_actors().filter("traffic.traffic_light"):
            light.set_state(carla.TrafficLightState.Red)
            light.freeze(True)
        road = world.get_map()
        points = road.get_spawn_points()
        source = None
        if args.source_samples:
            if args.role != "renderer":
                raise ValueError("completed scenes require a dedicated renderer")
            source = json.loads((args.source_samples / "index.json").read_text())
            if len(source["frames"]) != 16:
                raise ValueError("complete native sample set required")
            declared = [
                dict(**item, spawn_index=i + 3)
                for i, item in enumerate(source["actors"])
            ]
        elif args.catalog:
            declared = json.loads(args.catalog.read_text())["actors"]
        else:
            declared = [
                dict(blueprint=model, attributes={}, spawn_index=index)
                for index, model in enumerate(
                    ("vehicle.lincoln.mkz_2020", "vehicle.tesla.model3")
                )
            ]
            declared.append(
                dict(
                    blueprint="walker.pedestrian.0001",
                    attributes={"is_invincible": "true"},
                    spawn_index=2,
                )
            )
        for item in declared:
            blueprint = world.get_blueprint_library().find(item["blueprint"])
            for name, value in item["attributes"].items():
                if (
                    blueprint.has_attribute(name)
                    and blueprint.get_attribute(name).is_modifiable
                ):
                    blueprint.set_attribute(name, value)
            if not source and blueprint.has_attribute("role_name"):
                blueprint.set_attribute("role_name", "m10_visual_inspection")
            actor = world.spawn_actor(blueprint, points[item["spawn_index"]])
            actors.append(actor)
            actor.set_simulate_physics(False)
        ids = sorted(a.id for a in actors)
        report["actors"] = [
            dict(
                id=a.id,
                blueprint=a.type_id,
                attributes=dict(a.attributes),
                spawn_index=d["spawn_index"],
            )
            for a, d in zip(actors, declared)
        ]
        report.update(
            map=road.name,
            xodr_sha256=hashlib.sha256(road.to_opendrive().encode()).hexdigest(),
            world=world.id,
        )
        if source:
            from paired_scene_capture_v1 import environment
            from physical_ai.perception.contract import sha256_file

            world.tick()
            native = json.loads(
                (args.source_samples.parent / "result.json").read_text()
            )
            fixture = native["route_fixture"]
            if (
                not native["status"].startswith("PASS")
                or world.get_map().name != fixture["map"]
                or report["xodr_sha256"] != fixture["opendrive_sha256"]
            ):
                raise ValueError("native source or OpenDRIVE identity")
            if environment(world) != source["environment"]:
                raise ValueError(
                    "frozen traffic lights or weather differs from physical source"
                )
            if [dict(a.attributes) for a in actors] != [
                a["attributes"] for a in declared
            ]:
                raise ValueError("clone actor attributes")
            report.update(
                source_index_sha256=sha256_file(args.source_samples / "index.json"),
                physical_world=source["world"],
            )
        key = os.environ["STRATADRIVE_M10_VISUAL_INSPECT_KEY"]

        def request(actor_ids, secret=key):
            return json.loads(
                client.m7_nodrive(
                    json.dumps(dict(op="visual_inspect", key=secret, actors=actor_ids))
                )
            )

        rejected = request(ids, "0" * 64 if key != "0" * 64 else "1" * 64)
        assert rejected["ok"] is False and rejected["reason"] == "probe_key"
        malformed = request(["not-an-actor"])
        assert malformed["ok"] is False
        report["rejections"] = dict(wrong_key=rejected, malformed_actor=malformed)
        if args.role == "renderer":
            from endurance_recording_v1 import Zstd
            from PIL import Image

            codec = Zstd()
            bp = world.get_blueprint_library().find("sensor.camera.rgb")
            for name, value in dict(
                image_size_x="2560", image_size_y="1536", fov="90", sensor_tick=".1"
            ).items():
                bp.set_attribute(name, value)
            camera = world.spawn_actor(
                bp, carla.Transform(carla.Location(x=1.4, z=1.7)), attach_to=actors[0]
            )

            def received(image):
                try:
                    arrivals.put_nowait((time.monotonic_ns(), image))
                except queue.Full:
                    report["errors"].append("preparation image queue overflow")

            camera.listen(received)
            report["camera"] = dict(id=camera.id, attributes=dict(camera.attributes))
        for i in range(32 if source else 16):
            if source and i % 2 == 0:
                sample = source["frames"][i // 2]
                path = args.source_samples / sample["path"]
                if sha256_file(path) != sample["sha256"]:
                    raise ValueError("completed source payload changed")
                original_scene = json.loads(path.read_text())
                if (
                    original_scene["world"] != source["world"]
                    or int(original_scene["original_receipt"]["frame"])
                    != sample["frame"]
                ):
                    raise ValueError("source world or frame")
                poses = original_scene["poses"]
                if [pose["id"] for pose in poses] != [item["id"] for item in declared]:
                    raise ValueError("source actor order")
                transforms = [
                    carla.Transform(
                        carla.Location(*pose["xyz"]),
                        carla.Rotation(
                            pitch=pose["pyr"][0],
                            yaw=pose["pyr"][1],
                            roll=pose["pyr"][2],
                        ),
                    )
                    for pose in poses
                ]
                light_source = original_scene.get("vehicle_lights")
                vehicle_clones = {str(item["id"]): clone for item, clone in zip(declared, actors)
                                  if clone.type_id.startswith("vehicle.")}
                if light_source is not None:
                    states = light_source["states"]
                    if (set(states) != set(vehicle_clones)
                            or not all(type(mask) is int and 0 <= mask < 2**32 for mask in states.values())
                            or not int(original_scene["visual"]["end_ns"]) <= light_source["begin_ns"] <= light_source["end_ns"]):
                        raise ValueError("invalid completed-frame vehicle lamp read")
                    for actor_id, clone in vehicle_clones.items():
                        clone.set_light_state(carla.VehicleLightState(states[actor_id]))
                if args.walker_pose:
                    from physical_ai.perception.walker_pose import apply_pose

                    walker, = (a for a in actors if a.type_id.startswith("walker."))
                    declared_walker, = (item for item in declared if item["blueprint"] == walker.type_id)
                    observed, = (a for a in original_scene["visual"]["actors"] if a["actor"] == declared_walker["id"])
                    mesh, = (c for c in observed["components"] if c.get("bones"))
                    apply_pose(carla, walker, mesh)
                wheels = original_scene["visual"].get("wheel_animation")
                if wheels is not None:
                    request_wheels = dict(
                        op="apply_measured_wheels",
                        key=key,
                        actor=actors[0].id,
                        wheels=wheels,
                    )
                    if i == 0:
                        for label, invalid in (
                            ("wrong_wheel_key", dict(request_wheels, key="invalid")),
                            (
                                "duplicate_wheel",
                                dict(request_wheels, wheels=[wheels[0]] * 4),
                            ),
                        ):
                            denied = json.loads(client.m7_nodrive(json.dumps(invalid)))
                            if denied.get("ok") is not False:
                                raise ValueError(f"renderer accepted {label}")
                            report["rejections"][label] = denied
                    reply = json.loads(client.m7_nodrive(json.dumps(request_wheels)))
                    if not reply.get("ok"):
                        raise ValueError(
                            "dedicated renderer rejected original wheel animation"
                        )
                replies = client.apply_batch_sync(
                    [
                        carla.command.ApplyTransform(a.id, t)
                        for a, t in zip(actors, transforms)
                    ],
                    False,
                )
                if len(replies) != len(actors) or any(r.has_error() for r in replies):
                    raise ValueError("renderer clone transform application")
            frame = world.tick()
            before = world.get_snapshot()
            value = request(ids)
            if args.walker_pose:
                observed_environment = environment(world)
                if observed_environment != source["environment"]:
                    raise ValueError("exposure weather or traffic lights differ from source")
                value["environment"] = observed_environment
            if source and light_source is not None:
                value["vehicle_light_states"] = {str(clone.id): int(clone.get_light_state())
                                                 for clone in vehicle_clones.values()}
            after = world.get_snapshot()
            assert value["ok"] and not value["complete_scene_proof"]
            assert before.frame == after.frame == frame == int(value["frame"])
            assert round(value["source_seconds"] * 1e9) == round(
                before.timestamp.elapsed_seconds * 1e9
            )
            assert all(a["present"] for a in value["actors"])
            name = f"frame-{frame}.json"
            write(args.output / name, value)
            report["inspected"].append(
                dict(
                    frame=frame,
                    source_seconds=value["source_seconds"],
                    path=name,
                    sha256=hashlib.sha256(
                        (args.output / name).read_bytes()
                    ).hexdigest(),
                    acquisition_ns=int(value["acquired_end_ns"])
                    - int(value["acquired_begin_ns"]),
                )
            )
            if source:
                errors = []
                for actor, pose in zip(actors, poses):
                    matrix = before.find(actor.id).get_transform().get_matrix()
                    if not all(math.isfinite(v) for row in matrix for v in row):
                        raise ValueError("nonfinite post-tick transform")
                    errors.append(
                        max(
                            abs(a - b)
                            for ar, br in zip(matrix, pose["matrix"])
                            for a, b in zip(ar, br)
                        )
                    )
                if not all(e <= 1e-4 for e in errors):
                    raise ValueError(f"clone post-tick transform mismatch {errors}")
                report["inspected"][-1].update(
                    physical_frame=sample["frame"],
                    physical_world=source["world"],
                    physical_receipt_ticket=original_scene["original_receipt"][
                        "ticket"
                    ],
                    physical_source_seconds=original_scene["source_seconds"],
                    physical_payload_sha256=sample["sha256"],
                    max_matrix_errors=errors,
                )
            if camera:
                time.sleep(0.06)
        if camera:
            # Wait for readbacks already in flight while this frame stays parked.
            # A bounded UE render pipeline can retain its last images until another tick.
            time.sleep(0.35)
            camera.stop()
            inspected = {r["frame"]: r["source_seconds"] for r in report["inspected"]}
            while not arrivals.empty():
                callback_ns, image = arrivals.get_nowait()
                if (image.width, image.height) != (2560, 1536):
                    raise ValueError("unexpected camera layout")
                data = bytes(image.raw_data)
                if len(data) != image.width * image.height * 4:
                    raise ValueError("camera byte layout")
                path = args.output / f"{len(images):02d}-{image.frame}.bgra.zst"
                stored = codec.compress(data)
                with path.open("xb") as target:
                    target.write(stored)
                if codec.decompress(path.read_bytes(), len(data)) != data:
                    raise ValueError("lossless image readback mismatch")
                rgb = Image.frombytes(
                    "RGB", (image.width, image.height), data, "raw", "BGRX"
                ).tobytes()
                images.append(
                    dict(
                        frame=image.frame,
                        source_seconds=image.timestamp,
                        callback_ns=callback_ns,
                        width=image.width,
                        height=image.height,
                        rgb_sha256=hashlib.sha256(rgb).hexdigest(),
                        original_sha256=hashlib.sha256(data).hexdigest(),
                        stored_sha256=hashlib.sha256(stored).hexdigest(),
                        original_bytes=len(data),
                        stored_bytes=len(stored),
                        path=path.name,
                    )
                )
            frames = [image["frame"] for image in images]
            report["camera_frame_steps"] = [b - a for a, b in zip(frames, frames[1:])]
            if (
                not images
                or len(set(frames)) != len(frames)
                or any(
                    r["frame"] not in inspected
                    or abs(r["source_seconds"] - inspected[r["frame"]]) > 1e-6
                    for r in images
                )
            ):
                raise ValueError(
                    "camera exposures must match distinct observed engine frames and timestamps"
                )
        if source:
            linked = {r["frame"]: r for r in report["inspected"]}
            for img in images:
                association = linked[img["frame"]]
                img["physical_frame"] = association["physical_frame"]
                img["physical_payload_sha256"] = association["physical_payload_sha256"]
            if {i["physical_frame"] for i in images} != {
                s["frame"] for s in source["frames"]
            }:
                raise ValueError(
                    "not every completed native pose obtained an original camera exposure"
                )
        report["status"] = (
            "PASS_RENDERER_SOURCE_REPLAY"
            if source
            else "PASS_READ_ONLY_PREPARATION_INSPECTION"
        )
    except Exception:
        report["errors"].append(traceback.format_exc())
    finally:
        for actor in ([camera] if camera else []) + list(reversed(actors)):
            try:
                if actor == camera and camera.is_listening:
                    camera.stop()
                if not actor.destroy():
                    raise ValueError(f"actor {actor.id} cleanup failed")
            except Exception:
                report["errors"].append(traceback.format_exc())
        if original is not None:
            try:
                world.apply_settings(original)
            except Exception:
                report["errors"].append(traceback.format_exc())
        report["images"] = images
        if report["errors"]:
            report["status"] = "FAIL"
        write(args.output / "result.json", report)
    print(json.dumps({k: report[k] for k in ("status", "role", "errors")}), flush=True)
    return 0 if report["status"].startswith("PASS_") else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role", choices=("owner", "renderer"), required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--catalog", type=Path)
    p.add_argument("--source-samples", type=Path)
    p.add_argument("--walker-pose", action="store_true")
    args = p.parse_args()
    if args.walker_pose and not args.source_samples:
        p.error("--walker-pose requires --source-samples")
    raise SystemExit(inspect(args))
