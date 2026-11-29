import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from physical_ai.perception.scene_capture_v1 import quaternion
from physical_ai.perception.walker_pose import relative_pose


class WalkerPoseTests(unittest.TestCase):
    @staticmethod
    def component():
        parent = Rotation.from_euler("xyz", [72, 20, -130], degrees=True)
        local = Rotation.from_euler("xyz", [-40, 15, 16], degrees=True)
        offset = np.array([12, 25, -35])
        position = np.array([19, 110, 50])

        def bone(name, ancestor, xyz, rotation):
            return dict(name=name, parent=ancestor, component_transform_cm_xyzw_scale=[
                *xyz, *rotation.as_quat(), 1, 1, 1])

        return dict(declared_bones=2, parallel_evaluation=False, bones_truncated=False,
                    bones=[bone("hip", "None", position, parent),
                           bone("arm", "hip", position + parent.apply(offset), parent * local)])

    def test_reconstructs_component_pose_using_carla_units_and_rotation(self):
        component = self.component()
        root, child = relative_pose(component)
        root_rotation = Rotation.from_quat(quaternion(*root[2]))
        child_rotation = Rotation.from_quat(quaternion(*child[2]))
        source = component["bones"][1]["component_transform_cm_xyzw_scale"]
        np.testing.assert_allclose(np.asarray(root[1]) + root_rotation.apply(child[1]), np.asarray(source[:3]) / 100)
        expected = Rotation.from_quat(source[3:7])
        self.assertLess((expected.inv() * root_rotation * child_rotation).magnitude(), 1e-12)

    def test_incomplete_hierarchy_or_unrepresentable_scale_is_rejected(self):
        for error in ("scale", "missing_parent", "duplicate", "parallel", "truncated"):
            with self.subTest(error=error):
                component = self.component()
                if error == "scale":
                    component["bones"][1]["component_transform_cm_xyzw_scale"][-1] = 1.2
                elif error == "missing_parent":
                    component["bones"].reverse()
                elif error == "duplicate":
                    component["bones"][1]["name"] = "hip"
                else:
                    component["parallel_evaluation" if error == "parallel" else "bones_truncated"] = True
                with self.assertRaises(ValueError):
                    relative_pose(component)
