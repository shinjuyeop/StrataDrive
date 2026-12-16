import hashlib
from ctypes import c_float
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from audit_camera_shadow import verify_preparation
from central.world_model import shadow_camera_input
from central.world_model.shadow_camera_input import metric_scene_available, observe


class ShadowInput(unittest.TestCase):
    def setUp(self):
        self.capture = dict(
            frame=11,
            source_ns=800,
            width=5,
            height=5,
            fov_deg=90,
            first_callback_ns=200,
            tick_observed_ns=100,
            physics_acquired_end_ns=100,
        )
        self.reply = dict(
            frame=11,
            source_ns=800,
            model_sha256="known",
            detections=[[2, 0.9, [0, 0, 5, 5]]],
        )
        self.depth = bytes([0, 0, 255, 255]) * 25

    def read(self, consumed):
        with patch.object(time, "monotonic_ns", return_value=consumed):
            return observe(self.reply, self.depth, self.capture, 100, "known")

    def test_axial_range_and_camera_axes(self):
        row = self.read(200)
        (point,) = row["objects"]
        x, y, z = point["camera_forward_left_up_m"]
        self.assertAlmostEqual(x, 255000 / 16777215)
        self.assertEqual((y, z), (0, 0))

    def test_stale_and_missing_physical_receipt_close_input(self):
        self.assertFalse(self.read(201)["fresh"])
        self.assertEqual(self.read(201)["objects"], [])
        self.capture["physics_acquired_end_ns"] = None
        self.assertFalse(self.read(200)["fresh"])

    def test_identity_and_model_are_required(self):
        for key, value in [
            ("frame", 12),
            ("source_ns", 801),
            ("model_sha256", "other"),
        ]:
            with (
                self.subTest(key=key),
                patch.dict(self.reply, {key: value}),
                self.assertRaises(ValueError),
            ):
                self.read(200)

    def test_planner_ack_uses_native_expiry_not_shadow_target(self):
        scene = dict(accepted=True, frame=11, source_ns=800, admitted_ns=850, expires_ns=950)
        observation = self.read(201)
        self.assertFalse(observation['fresh'])
        self.assertTrue(metric_scene_available(observation, scene))
        self.assertFalse(metric_scene_available(self.read(250), scene))
        self.assertFalse(metric_scene_available(observation, dict(scene, frame=12)))
        self.assertFalse(metric_scene_available(observation, dict(scene, source_ns=801)))
        self.capture['physics_acquired_end_ns'] = None
        self.assertFalse(metric_scene_available(self.read(201), scene))

    def test_camera_interval_carries_overrun_without_advancing_a_frame(self):
        with patch.dict("sys.modules", shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import camera_tick_seconds

        # Single-precision cooldown with UE's strict comparison. The SIL
        # audit separately checks the original paired sensor frame numbers.
        step = c_float(.01).value
        def first_mismatch(period, seconds):
            interval = remaining = c_float(float(seconds)).value
            for tick in range(1, 181801):
                due = remaining < step
                if due != (tick % period == 0):
                    return tick
                if due:
                    remaining = c_float(interval - c_float(step - remaining).value).value
                else:
                    remaining = c_float(remaining - step).value
            return None

        self.assertLess(first_mismatch(7, "0.069999"), 91800)
        for period in range(6, 11):
            with self.subTest(period=period):
                self.assertIsNone(first_mismatch(period, camera_tick_seconds(period)))

    def test_route_preparation_is_passive_and_cleans_up_on_failure(self):
        with patch.dict("sys.modules", shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import prepare_route_cameras

        route = dict(schema="m13-endurance-v1", rear_axle_actor_m=[-1., 0., 0.],
                     points=[dict(x=i, y=0., z=0., yaw=0., pitch=0.) for i in range(2)])
        for fail in (False, True):
            with self.subTest(fail=fail), patch.object(time, "sleep"):
                world = Mock()
                world.get_settings.return_value.synchronous_mode = True
                empty = Mock(filter=Mock(return_value=[]))
                world.get_actors.side_effect = (empty, [])
                cameras = [Mock(id=10), Mock(id=11)]
                world.spawn_actor.side_effect = cameras
                ticks = iter(range(31, 37))

                def tick():
                    if fail:
                        raise RuntimeError("tick failed")
                    number = next(ticks)
                    for camera in cameras:
                        camera.listen.call_args.args[0](SimpleNamespace(frame=number))
                    return number

                world.tick.side_effect = tick
                if fail:
                    with self.assertRaisesRegex(RuntimeError, "tick failed"):
                        prepare_route_cameras(world, Mock(), route)
                else:
                    report = prepare_route_cameras(world, Mock(), route)
                    self.assertEqual(report["pairs"], 2)
                    self.assertEqual(report["cleared"], 36)
                    self.assertEqual(report["sensor_ids"], dict(rgb=10, depth=11))
                for camera in cameras:
                    camera.stop.assert_called_once()
                    camera.destroy.assert_called_once()

    def test_preparation_never_contributes_an_actor_or_exposure_to_the_run(self):
        identity = dict(ego=12, rgb_sensor=13, depth_sensor=14, run="r", session="1")
        image = dict(identity, frame=188)
        prepared = dict(sensor_ids=dict(rgb=10, depth=11), points=2, pairs=2, first=31, last=32, cleared=36)
        binding = dict(frame="187")
        verify_preparation(prepared, binding, identity, [image])
        for state, exposure in ((dict(prepared, sensor_ids=dict(rgb=12, depth=11)), image),
                                (dict(prepared, cleared=187), image), (prepared, dict(image, frame=32)),
                                (prepared, dict(image, rgb_sensor=10)), (prepared, dict(image, run="other"))):
            with self.assertRaisesRegex(ValueError, "camera isolation"):
                verify_preparation(state, binding, identity, [exposure])

    def test_shorter_cadences_are_scoped_to_the_active_metric_fixture(self):
        # The CARLA launcher copies the perception module beside the probe.
        with patch.dict("sys.modules", shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import WallShadow

        config = dict(frames="run", mode="infer", live_planner=True, nx_metric=True)
        with patch.dict(os.environ, STRATADRIVE_M13_WALL_ACTIVE=""):
            self.assertEqual(WallShadow(None, config).period_frames, 10)
            for period in (7, 8, 9):
                with self.subTest(period=period), self.assertRaises(ValueError):
                    WallShadow(None, dict(config, period_frames=period))
        with patch.dict(os.environ, STRATADRIVE_M13_WALL_ACTIVE="classical"):
            for period in (7, 8, 9):
                with self.subTest(period=period):
                    self.assertEqual(WallShadow(None, dict(config, period_frames=period)).period_frames, period)
            with self.assertRaises(ValueError):
                WallShadow(None, dict(config, period_frames=6))
        fast = dict(config, period_frames=6, parallel_compression=True, prepare_next_pair=True)
        for mode in ("", "classical", "learned"):
            with patch.dict(os.environ, STRATADRIVE_M13_WALL_ACTIVE=mode):
                if mode != "learned":
                    with self.assertRaises(ValueError):
                        WallShadow(None, fast)
                    continue
                self.assertEqual(WallShadow(None, fast).period_frames, 6)
                for key in ("live_planner", "nx_metric", "parallel_compression", "prepare_next_pair"):
                    with self.subTest(key=key), self.assertRaises(ValueError):
                        WallShadow(None, dict(fast, **{key: False}))
                with self.assertRaises(ValueError):
                    WallShadow(None, dict(fast, period_frames=5))

    def test_detection_evidence_tracks_neighbors_without_growing_or_repeating(self):
        with patch.dict("sys.modules", shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import DetectionEvidence

        for invalid in (True, -1, 17):
            with self.assertRaises(ValueError):
                DetectionEvidence(invalid)
        saved = DetectionEvidence(5)
        for n in range(12):
            raw = bytes([n])
            pair = [(raw, hashlib.sha256(raw).digest())] * 2
            saved.observe(dict(frame=n, detections=n in (1, 6, 7)), pair)
        self.assertEqual([frame for frame, _ in saved.pairs], [5, 6, 7, 8, 9])
        with TemporaryDirectory() as directory:
            saved.save(Path(directory))
            paths = list((Path(directory) / "detection-pairs").glob("*.bgra"))
            self.assertEqual(len(paths), 10)
            for path in paths:
                self.assertEqual(path.read_bytes(), bytes([int(path.name.split("-")[0])]))

    def test_detection_evidence_disabled_or_corrupt(self):
        with patch.dict("sys.modules", shadow_camera_input=shadow_camera_input):
            from m12_wall_shadow import DetectionEvidence

        with TemporaryDirectory() as directory:
            disabled = DetectionEvidence(0)
            disabled.observe(self.reply, [])
            disabled.save(Path(directory))
            self.assertFalse(list(Path(directory).iterdir()))
            saved = DetectionEvidence(1)
            saved.observe(self.reply, [(b"bad", b"incorrect")] * 2)
            with self.assertRaises(ValueError):
                saved.save(Path(directory))

    def test_graph_requires_warmup_and_an_active_live_receiver(self):
        from m12_1b_transport import receive

        for mode, warm, live in (("", True, True), ("unknown", True, True),
                                 ("learned", False, True), ("learned", True, False),
                                 ("classical", False, True), ("classical", True, False)):
            with self.subTest(mode=mode, warm=warm, live=live), patch.dict(
                    os.environ, STRATADRIVE_M13_WALL_ACTIVE=mode):
                args = SimpleNamespace(candidate_size=640, cuda_graph=True,
                                       warmup_samples=warm, live_planner=live)
                with self.assertRaisesRegex(ValueError, "warmed Active"):
                    receive(args)


    def test_both_active_receivers_still_require_pinned_model_and_resize(self):
        from m12_1b_transport import receive

        for mode in ("classical", "learned"):
            with self.subTest(mode=mode), patch.dict(os.environ, STRATADRIVE_M13_WALL_ACTIVE=mode):
                args = SimpleNamespace(candidate_size=640, cuda_graph=True, warmup_samples=True,
                                       live_planner=True, shadow_zoom=False, model=None)
                with self.assertRaisesRegex(ValueError, "pinned model"):
                    receive(args)


if __name__ == "__main__":
    unittest.main()
