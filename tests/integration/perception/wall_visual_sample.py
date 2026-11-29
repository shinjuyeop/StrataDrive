"""Read a bounded parked frame and initialize matching visual clones before control."""
import json
import os

from physical_ai.perception.walker_pose import apply_pose


def inspect_actors(client, ids, frame):
    request = dict(op="visual_inspect", actors=ids, key=os.environ["STRATADRIVE_M10_VISUAL_INSPECT_KEY"])
    value = json.loads(client.m7_nodrive(json.dumps(request)))
    if (value.get("ok") is not True or int(value["frame"]) != frame
            or [r["actor"] for r in value["actors"]] != ids or not all(r["present"] for r in value["actors"])):
        raise ValueError("requested visual actors or held frame differ")
    return value


def apply_reference(carla, clones, reference):
    for observed in reference["actors"]:
        clone = clones[observed["actor"]]
        if clone.type_id.startswith("walker."):
            mesh, = (c for c in observed["components"] if c.get("bones"))
            apply_pose(carla, clone, mesh)
        elif clone.type_id.startswith("vehicle."):
            clone.set_light_state(carla.VehicleLightState(observed["vehicle_light_state"]))
