import copy
import unittest

from deploy.m12_2r.compare_horizon_lookup import differences


class NativeLookupTest(unittest.TestCase):
    def setUp(self):
        self.raw = dict(release_ns=301, scene=dict(times=[221, 421], tracks=[]),
                        pose=dict(state=[0.01], covariance=[[0.02]], stamp=[1, 2, 3, 301]))

    def test_report_float_differences_without_changing_admission(self):
        other = copy.deepcopy(self.raw)
        other["pose"]["state"][0] += 1e-14
        delta = {}
        differences(self.raw, other, delta)
        self.assertEqual(list(delta), ["pose.state"])
        self.assertEqual(delta["pose.state"], abs(self.raw["pose"]["state"][0]-other["pose"]["state"][0]))

    def test_identity_expiry_types_and_shapes_are_exact(self):
        for key, value in (("release_ns", 301.0), ("scene", None),
                           ("scene", dict(times=[221, 422], tracks=[])),
                           ("pose", dict(self.raw["pose"], stamp=[1, 2, 4, 301])),
                           ("pose", dict(self.raw["pose"], state=[]))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                differences(self.raw, dict(self.raw, **{key: value}), {})
