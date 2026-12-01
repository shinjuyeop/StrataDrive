import copy
import gc
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from endurance_recording_v1 import ShardRecorder,RawReader,Zstd
from endurance_profile_v1 import HostStopGCWindow,aligned_scene_release,limits,camera_pacing,next_scene_release,first_render_phase
from owner_split_profile_v1 import validate_client
from paired_scene_capture_v1 import PairedCapture
from physical_ai.perception.render_provenance_v1 import HEIGHT, WIDTH, RetainedCameraBuffer
import test_owner_split_profile_v1 as owner_tests


class EnduranceTests(unittest.TestCase):
    def test_host_stop_gc_window_restores_registered_process_state(self):
        with patch.dict(os.environ, {"STRATADRIVE_M10_STOP_GC_DEFER": "1"}):
            originally_enabled = gc.isenabled()
            try:
                for enabled in (False, True):
                    (gc.enable if enabled else gc.disable)()
                    report = {}
                    window = HostStopGCWindow(report)
                    window.start()
                    try:
                        self.assertFalse(gc.isenabled())
                    finally:
                        window.finish()
                    self.assertEqual(gc.isenabled(), enabled)
                    trace = report["python_cyclic_gc"]
                    self.assertEqual(trace["previously_enabled"], enabled)
                    self.assertLessEqual(trace["begin_ns"], trace["end_ns"])
            finally:
                (gc.enable if originally_enabled else gc.disable)()

    def test_scene_grid_skips_missed_releases_without_shifting_original_phase(self):
        self.assertEqual(next_scene_release(0,101,50),151)
        self.assertEqual(next_scene_release(151,155,50),201)
        self.assertEqual(next_scene_release(201,351,50),401)
        with self.assertRaises(ValueError):
            next_scene_release(401,400,50)

    def test_source_and_renderer_share_grid_even_with_different_start_times(self):
        self.assertEqual(aligned_scene_release(87,50),100)
        self.assertEqual(aligned_scene_release(105,50,8),108)
        self.assertEqual(aligned_scene_release(108,50,8),108)
        self.assertEqual(next_scene_release(108,161,50),208)

    def test_warmup_exposures_place_the_first_camera_on_the_selected_wall_phase(self):
        self.assertEqual(first_render_phase(50,4,29,(26,28)),4)
        self.assertEqual(first_render_phase(50,4,30,(26,28)),54)
        self.assertEqual(first_render_phase(50,4,30,(25,29)),4)
        for exposures in ((28,), (25,28), (28,26), (28,32)):
            with self.subTest(exposures=exposures), self.assertRaises(ValueError):
                first_render_phase(50,4,30,exposures)

    def test_live_scene_query_precedes_visual_compare_when_due(self):
        for clock, expected in (([105], ["export", "visual"]), ([95, 105], ["visual", "export"])):
            with self.subTest(clock=clock):
                calls = []
                capture = object.__new__(PairedCapture)
                capture.args = SimpleNamespace(continuous_stop=True, paired_condition="normal")
                capture.report = {"errors": []}
                capture.visual_receiver = object()
                capture.next_export_ns = 100
                capture.poll_period_ns = 50
                capture.export_scene = lambda rpc, rejoin, due, now: calls.append("export")
                capture.compare_visual = lambda: calls.append("visual")
                with patch("paired_scene_capture_v1.time.monotonic_ns", side_effect=clock):
                    capture.pump({"wall_frames": "1"}, None)
                self.assertEqual(calls, expected)
                self.assertEqual(capture.next_export_ns, 150)

    def test_readback_pump_can_be_faster_than_camera_without_unbounding_raw_rate(self):
        self.assertEqual(camera_pacing(10,50,True),10)
        self.assertEqual(camera_pacing(20,100,True),10)
        self.assertEqual(camera_pacing(20,50),20)
        for args in ((20,50,True),(0,50,True),(10,100,False),(20,25,False),(30,100,False)):
            with self.assertRaises(ValueError):camera_pacing(*args)

    def test_uncompressed_spool_preserves_alpha_and_rejects_changed_size_or_codec(self):
        with tempfile.TemporaryDirectory() as d:
            raw=bytes(range(64));recorder=ShardRecorder(d,2,1_000_000,encoding='bgra')
            recorder.offer(dict(frame=1,width=4,height=4),raw);self.assertTrue(recorder.close())
            report=recorder.report();self.assertEqual(report['mode'],'bounded-bgra-shards')
            row=report['records'][0];self.assertEqual(row['stored_sha256'],row['bgra_sha256'])
            reader=RawReader(d)
            try:
                self.assertEqual(reader.read(row),raw)
                for fields in ({'codec':'jpeg'},{'raw_bytes':63},{'stored_sha256':'0'*64}):
                    with self.assertRaises(ValueError):reader.read(dict(row,**fields))
            finally:reader.close()

    def test_deferred_rgb_hash_matches_live_hash_from_the_same_original_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            raw=bytes(range(64))
            reference=ShardRecorder(root/'live',2,1_000_000,encoding='bgra')
            deferred=ShardRecorder(root/'deferred',2,1_000_000,encoding='bgra',defer_rgb_hash=True)
            for recorder in (reference,deferred):
                try:
                    self.assertTrue(recorder.offer(dict(frame=1,width=4,height=4),raw))
                finally:
                    self.assertTrue(recorder.close())
            expected,actual=(r.report()['records'][0] for r in (reference,deferred))
            for key in ('stored_sha256','bgra_sha256','rgb_sha256'):
                self.assertEqual(actual[key],expected[key])

    def test_retained_carla_buffer_keeps_owner_until_recorded(self):
        import weakref

        class CameraImage:
            def __init__(self, pixels):
                self.raw_data = memoryview(pixels)

        original = bytes((1, 2, 3, 4)) * (WIDTH * HEIGHT)
        owner = CameraImage(original)
        reference = weakref.ref(owner)
        borrowed = RetainedCameraBuffer(owner)
        del owner
        self.assertIsNotNone(reference())
        with self.assertRaises(ValueError):
            RetainedCameraBuffer(CameraImage(bytearray(original)))
        with tempfile.TemporaryDirectory() as folder:
            recorder = ShardRecorder(folder, 1, len(original), encoding='bgra', defer_rgb_hash=True)
            try:
                self.assertTrue(recorder.offer(dict(frame=1, width=WIDTH, height=HEIGHT), borrowed))
                del borrowed
            finally:
                self.assertTrue(recorder.close())
            reader = RawReader(folder)
            try:
                self.assertEqual(reader.read(recorder.report()['records'][0]), original)
            finally:
                reader.close()
        self.assertIsNone(reference())

    def test_only_declared_long_normal_profile_keeps_original_guards(self):
        factory=owner_tests.OwnerSplitProfileTests().owner
        for duration in (30,300):
            args=factory(endurance_seconds=duration,ticks=duration*200,paired_renderer_port=2300,
                         paired_condition='normal',paired_export_hz=20)
            validate_client(args)
            for changes in ({'hv_dependency_ms':50},{'step_ms':10},{'paired_export_hz':50},
                            {'ticks':400},{'paired_condition':'stall-crash'},{'paired_renderer_port':None}):
                bad=copy.copy(args)
                for k,v in changes.items():setattr(bad,k,v)
                with self.assertRaises(ValueError):validate_client(bad)
        for value in (True,31,301,30.0):
            with self.assertRaises(ValueError):limits(value)

    def test_lossless_shards_keep_all_frames_and_exact_rgb_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            recorder=ShardRecorder(d,12,1_000_000,capacity=8,shard_bytes=200)
            raw={frame:bytes([frame])+(bytes(range(256))*16)[1:] for frame in range(1,7)}
            try:
                for frame in range(1,7):
                    self.assertTrue(recorder.offer(dict(frame=frame,width=32,height=32),raw[frame]))
            finally:self.assertTrue(recorder.close())
            report=recorder.report();self.assertEqual(report['errors'],[]);self.assertEqual(report['overflow'],[])
            self.assertEqual(report['offered'],6);self.assertGreater(len(report['archives']),1)
            reader=RawReader(d)
            try:
                for row in report['records']:self.assertEqual(reader.read(row),raw[row['frame']])
                bad=copy.deepcopy(report['records'][0]);bad['stored_sha256']='f'*64
                with self.assertRaises(ValueError):reader.read(bad)
            finally:reader.close()

    def test_overflow_is_failure_but_original_frame_is_still_retained(self):
        with tempfile.TemporaryDirectory() as d:
            recorder=ShardRecorder(d,1,1_000_000)
            try:
                self.assertTrue(recorder.offer(dict(frame=1,width=4,height=4),bytes(64)))
                self.assertFalse(recorder.offer(dict(frame=2,width=4,height=4),bytes([1])*64))
            finally:self.assertTrue(recorder.close())
            self.assertTrue(recorder.failed())
            self.assertEqual([r['frame'] for r in recorder.report()['records']],[1,2])
            self.assertEqual(recorder.report()['overflow'],[2])

    def test_byte_limit_and_corrupt_compressed_input_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            recorder=ShardRecorder(d,2,1)
            recorder.offer(dict(frame=1,width=4,height=4),bytes(64));self.assertTrue(recorder.close())
            self.assertTrue(recorder.report()['errors']);self.assertEqual(len(recorder.report()['records']),1)
        codec=Zstd()
        with self.assertRaises(ValueError):codec.decompress(b'invalid',64)
        with self.assertRaises(ValueError):codec.decompress(codec.compress(bytes(64)),63)

    def test_seal_links_exact_shards_and_chains_all_raw_exclusions(self):
        from seal_endurance_v1 import seal
        from check_endurance_archive_v1 import checked_members
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run=root/'run';folder=run/'capture/paired/renderer'
            recorder=ShardRecorder(folder,2,1_000_000)
            recorder.offer(dict(frame=1,width=4,height=4),bytes(64));self.assertTrue(recorder.close())
            raw=recorder.report()['records'];(folder/'result.json').write_text(json.dumps(dict(raw=raw)))
            prior=root/'prior.json';prior.write_text(json.dumps(dict(count=1,rgb_sha256=['a'*64])))
            bundle=root/'bundle';summary=seal(run,bundle,prior)
            self.assertEqual(summary['raw_packets'],1);self.assertEqual(summary['future_exclusion'],2)
            manifest=json.loads((bundle/'raw-manifest.json').read_text())['archives'][0]
            self.assertEqual((bundle/manifest['archive']).stat().st_ino,(folder/manifest['archive']).stat().st_ino)
            checked_members(bundle/manifest['archive'],manifest)
            manifest['members'][raw[0]['path']]['sha256']='f'*64
            with self.assertRaises(AssertionError):checked_members(bundle/manifest['archive'],manifest)

    def test_full_worker_queue_records_emergency_frame_and_reports_failure(self):
        entered=threading.Barrier(3);release=threading.Event();codec=Zstd()
        class HeldCodec:
            def compress(self,raw):
                if raw[0]<2:entered.wait(timeout=3)
                if not release.wait(3):raise RuntimeError('fixture release timeout')
                return codec.compress(raw)
        with tempfile.TemporaryDirectory() as d:
            recorder=ShardRecorder(d,8,1_000_000,capacity=1,codec=HeldCodec())
            try:
                recorder.offer(dict(frame=1,width=4,height=4),bytes(64))
                while recorder.queue.qsize():time.sleep(.001)
                recorder.offer(dict(frame=2,width=4,height=4),bytes([1])*64)
                entered.wait(timeout=3)
                self.assertTrue(recorder.offer(dict(frame=3,width=4,height=4),bytes([2])*64))
                timer=threading.Timer(.03,release.set);timer.start()
                self.assertFalse(recorder.offer(dict(frame=4,width=4,height=4),bytes([3])*64));timer.join()
            finally:release.set();self.assertTrue(recorder.close())
            self.assertEqual(recorder.report()['overflow'],[4]);self.assertEqual(len(recorder.report()['records']),4)


if __name__=='__main__':unittest.main()
