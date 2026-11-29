"""Convert a captured UE component-space skeleton to CARLA walker bone inputs."""
import math

import numpy as np
from scipy.spatial.transform import Rotation

from .carla_render_adapter_v1 import carla_rotation


def relative_pose(component):
    bones = component["bones"]
    if (not bones or component["parallel_evaluation"] or component["bones_truncated"]
            or component["declared_bones"] != len(bones)):
        raise ValueError("incomplete source walker pose")
    transforms = {}
    roots = 0
    result = []
    for bone in bones:
        name, parent = bone["name"], bone["parent"]
        values = np.asarray(bone["component_transform_cm_xyzw_scale"], dtype=float)
        if (values.shape != (10,) or not np.isfinite(values).all()
                or not name or name in transforms or not math.isclose(
                    np.linalg.norm(values[3:7]), 1.0, abs_tol=1e-4)
                or not np.allclose(values[7:], 1.0, rtol=0, atol=1e-5)):
            raise ValueError("invalid walker transform or scale unsupported by CARLA")
        position, rotation = values[:3], Rotation.from_quat(values[3:7])
        if parent == "None":
            roots += 1
            offset, relative = position, rotation
        else:
            if parent not in transforms:
                raise ValueError("walker hierarchy missing parent")
            parent_pos, parent_rot, parent_scale = transforms[parent]
            inverse = parent_rot.inv()
            offset = inverse.apply(position - parent_pos) / parent_scale
            relative = inverse * rotation
        result.append((name, tuple(offset / 100), carla_rotation(relative.as_quat())))
        transforms[name] = (position, rotation, values[7:])
    if roots != 1:
        raise ValueError("walker skeleton must have one root")
    return result


def apply_pose(carla, walker, component):
    bones = [(name, carla.Transform(carla.Location(*xyz), carla.Rotation(*pyr)))
             for name, xyz, pyr in relative_pose(component)]
    walker.set_bones(carla.WalkerBoneControlIn(bones))
    walker.blend_pose(1.0)
