from dataclasses import replace
import unittest

from physical_ai.perception.scene_mailbox_v1 import encode, decode
from physical_ai.perception.wheel_observation_v1 import BONES, WheelObservation
from test_scene_mailbox_v1 import BINDING, sample


class WallWheelTests(unittest.TestCase):
    def setUp(self):
        self.scene = sample(1)
        self.receipt = dict(
            session="3",
            run="one",
            actor="86",
            physics_generation="1",
            frame="1",
            ticket="11",
            simulation_end_seconds=0.005,
            physics_acquisition_end_ns=str(self.scene.acquired_end_ns),
        )
        self.read = dict(
            self.receipt,
            begin_ns=str(self.scene.acquired_end_ns + 1),
            end_ns=str(self.scene.acquired_end_ns + 2),
            wheel_animation=[
                dict(bone=name, pitch=i * 3.0, yaw=-i, z_cm=0.25) for i, name in enumerate(BONES)
            ],
        )
        self.delivered = self.scene.acquired_end_ns + 3

    def observe(self, reading):
        return WheelObservation.from_receipt_query(self.receipt, reading, self.delivered)

    def test_original_query_binds_all_identities_and_clock(self):
        for key in (
            "session",
            "run",
            "actor",
            "physics_generation",
            "frame",
            "ticket",
            "simulation_end_seconds",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.observe(dict(self.read, **{key: "other"}))
        for key, value in (("end_ns", self.delivered + 1), ("begin_ns", self.scene.acquired_begin_ns - 1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.observe(dict(self.read, **{key: str(value)}))
        for rows in ([], self.read["wheel_animation"][::-1], [self.read["wheel_animation"][0]] * 4):
            with self.assertRaises(ValueError):
                self.observe(dict(self.read, wheel_animation=rows))

    def test_wire_roundtrip_both_versions_and_no_age_renewal(self):
        wheel = self.observe(self.read)
        scene = replace(self.scene, wheels=wheel, acquired_end_ns=wheel.end_ns)
        self.assertEqual(wheel.renderer_rows(), self.read["wheel_animation"])
        self.assertEqual(decode(encode(scene), BINDING), scene)
        self.assertEqual(decode(encode(self.scene), BINDING), self.scene)
        self.assertFalse(scene.fresh(self.scene.acquired_begin_ns + 100_000_000))
        for bad in (encode(scene)[:-1], encode(self.scene) + wheel.packet()):
            with self.assertRaises(ValueError):
                decode(bad, BINDING)
        with self.assertRaises(ValueError):
            replace(scene, wheels=replace(wheel, actor=123))
        with self.assertRaises(ValueError):
            replace(scene, acquired_end_ns=wheel.end_ns - 1)
        for bad in (float("nan"), float("inf"), True, 1e306):
            with self.assertRaises(ValueError):
                replace(wheel, offsets=(bad,) * 12)

    def test_renderer_query_needs_its_own_frame_actor_and_bone_inventory(self):
        from audit_wall_wheels_v1 import compare

        wheel = self.observe(self.read)
        scene = replace(self.scene, wheels=wheel, acquired_end_ns=wheel.end_ns)
        ticks = {
            45: dict(
                physical_frame=scene.frame, renderer_source_ns=20_000_000, tick_end_ns=self.delivered + 1
            )
        }
        clone = {86: dict(clone_actor_id=22)}
        read = dict(
            frame="45",
            actor=22,
            source_seconds=0.020,
            begin_ns=self.delivered + 2,
            end_ns=self.delivered + 3,
            ok=True,
            wheel_animation=wheel.renderer_rows(),
        )

        def match(row):
            return compare(
                dict(wheel_readbacks=[row]),
                ticks,
                {scene.frame: scene},
                clone,
                {45: {}},
                {scene.frame: [wheel]},
            )

        self.assertEqual(match(read)["exact_mapped_images"], 1)
        for change in (
            dict(actor=86),
            dict(frame="42"),
            dict(source_seconds=0.021),
            dict(begin_ns=1),
            dict(wheel_animation=read["wheel_animation"][::-1]),
        ):
            with self.subTest(change=change), self.assertRaises((KeyError, ValueError)):
                match(dict(read, **change))
        changed = wheel.renderer_rows()
        changed[0]["pitch"] += 2.0
        result = match(dict(read, wheel_animation=changed))
        self.assertEqual(result["exact_mapped_images"], 0)
        self.assertEqual(result["max_difference"]["pitch_deg"], 2.0)
