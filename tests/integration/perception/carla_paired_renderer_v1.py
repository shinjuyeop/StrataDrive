#!/usr/bin/env python3
"""Finite concurrent actor-root rendering and diagnostic inference; no ECU output."""
from dataclasses import asdict, replace
from collections import deque
import argparse
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import sys
import threading
import time
import traceback
import uuid
import zlib

import carla
import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from physical_ai.perception.scene_capture_v1 import catalog_digest, matrix, multiply, quaternion
from physical_ai.perception.scene_mailbox_v1 import SceneBinding, ActorPose, SceneConsumer
from physical_ai.perception.carla_render_adapter_v1 import KinematicRenderer, spawn_clone
from physical_ai.perception.render_provenance_v1 import RenderSession, RenderAssociations, RenderAssociation, RetainedCameraBuffer
from physical_ai.perception.async_native_2k_v1 import BgraPacket
from physical_ai.perception.contract import FrameIdentity
from physical_ai.perception.staged_kernel_2k_v1 import StagedKernelBackend
from paired_scene_capture_v1 import environment
from renderer_lifecycle_v1 import hold,verify_hold
from native_memory_recorder_v1 import MemoryRecorder
from paired_fault_v1 import observed_process_exit
from endurance_profile_v1 import HostStopGCWindow,aligned_scene_release,limits,camera_pacing,next_scene_release,first_render_phase
from endurance_recording_v1 import ShardRecorder
from endurance_host_v1 import mark_thread,configure_pipeline_threads,pipeline_backend,prefetch_pipeline_libraries


def sha(data):return hashlib.sha256(data).hexdigest()


class DiagnosticInference:
    """One numerical owner, one pending latest image; result remains unavailable."""
    def __init__(self,args,world_id,report):
        self.box_socket = None
        if args.render_box_trace_fd is not None:
            from render_box_packet import binding_digest, packet
            self.box_socket = socket.socket(fileno=args.render_box_trace_fd)
            self.box_socket.setblocking(False)
            self.box_binding = json.loads(args.catalog.read_bytes())["binding"]
            self.encode_boxes = packet
            self.binding_digest = binding_digest
        self.args,self.world_id,self.report=args,world_id,report
        self.max_calls=limits(args.endurance_seconds)['camera_frames']
        self.condition=threading.Condition();self.pending=None;self.closed=False
        self.ready=threading.Event();self.replaced=0;self.raw=[]
        self.thread=threading.Thread(target=self.run,name='paired-diagnostic-inference',daemon=True);self.thread.start()

    def run(self):
        backend=None
        try:
            mark_thread('m10-inference')
            if os.environ.get('STRATADRIVE_M10_QUALITY_SHADOW')=='1':
                from quality_shadow_v1 import detector,predict
                indices=json.loads(os.environ.get('STRATADRIVE_M10_QUALITY_VIEWS','null'))
                with detector(indices,os.environ.get("STRATADRIVE_M10_FITTED_VIEWS")=="1",
                              os.environ.get("STRATADRIVE_M10_REUSE_VIEW_OUTPUTS")=="1",
                              os.environ.get("STRATADRIVE_M10_BATCH_VIEWS")=="1",
                              os.environ.get("STRATADRIVE_M10_EARLY_YOLO")=="1",
                              os.environ.get("STRATADRIVE_M10_EDGE_CONSENSUS")=="1",
                              os.environ.get("STRATADRIVE_M10_BATCH_CUDA_GRAPH")=="1") as (model,spec):
                    self.report['quality_binding']=spec
                    if self.box_socket is not None:
                        self.box_model = self.binding_digest(spec)
                    warm=np.empty((1536,2560,4),np.uint8)
                    warm[:,:,:3]=(np.arange(2560,dtype=np.uint16)%256)[None,:,None];warm[:,:,3]=255
                    for _ in range(3):
                        begin=time.monotonic_ns();predict(model,warm)
                        self.report['preparation'].append(dict(begin_ns=begin,end_ns=time.monotonic_ns()))
                    self.ready.set()
                    self.consume(lambda image:predict(model,image.pixels))
                return
            import cv2
            cv_threads=int(os.environ.get('STRATADRIVE_M10_CV_THREADS','0'))
            resize_threads=int(os.environ.get('STRATADRIVE_M10_RESIZE_THREADS','0'))
            self.report['library_prefetch']={}
            prefetch_pipeline_libraries(self.report['library_prefetch'])
            backend=pipeline_backend(StagedKernelBackend)(self.args.detector,self.args.models,self.args.library,
                'f851fa22a24576d4e76fa2fa8749f3f4517d5ee625b64de390a360fd32fb0721',trace_capacity=max(4096,self.max_calls+3))
            configure_pipeline_threads(backend,cv_threads,resize_threads)
            self.report['host_pipeline']=dict(thread_id=threading.get_native_id(),cv_threads=cv2.getNumThreads(),
                tensor_workspace=os.environ.get('STRATADRIVE_M10_TENSOR_WORKSPACE')=='1',
                resize_threads=backend.resize.threads,cuda_wait=getattr(backend.detector,'cuda_wait_policy',None))
            metadata = getattr(backend.resize, 'metadata', None)
            if isinstance(metadata, dict):
                self.report['cuda_resize'] = metadata
            self.report['providers']=backend.detector.session.get_providers()
            if os.environ.get('STRATADRIVE_ORT_PASSIVE_THREADS'):
                options=backend.detector.session.get_session_options()
                self.report['ort_thread_policy']={kind:options.get_session_config_entry(f'session.{kind}_op.allow_spinning') for kind in ('intra','inter')}
            # These private numeric identities never enter a publisher. Actual
            # camera/session provenance stays on RenderedImage and each report.
            gradient=np.empty((1536,2560,4),np.uint8)
            gradient[:,:,:3]=(np.arange(2560,dtype=np.uint16)%256)[None,:,None];gradient[:,:,3]=255
            for i in range(3):
                begin=time.monotonic_ns();backend.infer(BgraPacket(FrameIdentity(42,self.world_id,i+1,0),gradient.tobytes(),begin))
                self.report['preparation'].append(dict(begin_ns=begin,end_ns=time.monotonic_ns()))
            self.ready.set()
            original=backend.detector.raw
            def retained(feed):
                raw=original(feed);self.raw.append({k:v.copy() for k,v in raw.items()});return raw
            backend.detector.raw=retained
            def predict_legacy(image):
                a=image.association
                result=backend.infer(BgraPacket(FrameIdentity(42,self.world_id,a.renderer_frame,a.renderer_source_ns),
                                                   image.bgra,image.received_wall_ns))
                return dict(detections=[asdict(d) for d in result.detections],model_sha256=result.model_sha256,
                        raw_index=len(self.raw)-1,preprocess_ns=result.preprocess_ns,inference_ns=result.inference_ns,
                        postprocess_ns=result.postprocess_ns)
            self.consume(predict_legacy)
            self.report['backend_stages']=backend.stages
        except Exception:self.report['errors'].append(traceback.format_exc());self.ready.set()
        finally:
            if backend is not None and callable(getattr(backend,'close',None)):backend.close()

    def consume(self,predict):
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.closed or self.pending is not None)
                if self.closed:break
                image,offered=self.pending;self.pending=None
            a=image.association;begin=time.monotonic_ns();cpu_begin=time.thread_time_ns()
            row=dict(epoch=a.scene.binding.epoch,renderer_frame=a.renderer_frame,physical_frame=a.scene.frame,
                original_acquisition_ns=a.scene.acquired_begin_ns,callback_ns=image.received_wall_ns,
                begin_ns=begin,scene_sha256=a.scene_sha256,accepted_for_control=False,
                unavailable_reason='complete_visual_scene_unavailable')
            if 'quality_binding' in self.report:row['worker_offer_ns']=offered
            try:
                row.update(predict(image))
            except Exception:row['error']=traceback.format_exc()
            row['end_ns']=time.monotonic_ns();row['thread_cpu_ns']=time.thread_time_ns()-cpu_begin;self.report['inference'].append(row)
            if self.box_socket is not None and 'detections' in row:
                mapping = dict(physical_source_ns=a.scene.source_ns, renderer_source_ns=a.renderer_source_ns,
                               original_acquisition_end_ns=a.scene.acquired_end_ns)
                payload = self.encode_boxes(dict(self.box_binding,epoch=a.scene.binding.epoch), self.report['session'], self.box_model, mapping, row)
                try:
                    row['box_send_begin_ns'] = time.monotonic_ns()
                    if self.box_socket.send(payload) != len(payload):
                        raise RuntimeError("partial separate-world packet")
                    row['box_transport'] = 'sent'
                except BlockingIOError:
                    row['box_transport'] = 'backpressure'
                except (BrokenPipeError, ConnectionResetError):
                    row['box_transport'] = 'closed'
            if len(self.report['inference'])>=self.max_calls:raise ValueError('bounded diagnostic inference trace')

    def offer(self,image):
        with self.condition:
            if self.closed:raise ValueError('closed diagnostic inference')
            if self.pending is not None:self.replaced+=1
            self.pending=(image,time.monotonic_ns());self.condition.notify()

    def stop(self):
        with self.condition:self.closed=True;self.pending=None;self.condition.notify()
        self.thread.join(8)
        if self.thread.is_alive():raise TimeoutError('diagnostic inference stop')
        if self.box_socket is not None:
            self.box_socket.close()
        self.report['inference_pending_replaced']=self.replaced


def main(a):
    bounds=limits(a.endurance_seconds)
    wall_hz=int(os.environ.get('STRATADRIVE_RENDERER_WALL_HZ','0'))
    camera_period=int(os.environ.get('STRATADRIVE_M10_CAMERA_PERIOD_MS','50'))
    raw_recording=os.environ.get('STRATADRIVE_M10_RAW_RECORDING')=='1'
    retain_camera_buffer=os.environ.get('STRATADRIVE_M10_STOP_RETAIN_CAMERA_BUFFER')=='1'
    defer_rgb_hash=os.environ.get('STRATADRIVE_M10_STOP_RGB_HASH_DEFER')=='1'
    if retain_camera_buffer and not (a.endurance_seconds and raw_recording and defer_rgb_hash
            and os.environ.get('STRATADRIVE_M10_QUALITY_SHADOW')=='1'
            and os.environ.get('STRATADRIVE_M10_SHUFFLE_RECORDING')!='1'):
        raise ValueError('retained camera buffer requires the raw 2K quality stop recording')
    continuous_grid=os.environ.get("STRATADRIVE_M10_STOP_GRID")=="1"
    target_camera_hz=camera_pacing(wall_hz,camera_period,raw_recording)
    if (wall_hz or camera_period!=50 or raw_recording) and not a.endurance_seconds:raise ValueError('declared renderer wall pacing')
    period=1_000_000_000//wall_hz if wall_hz else 0;next_tick=0
    a.output.mkdir(parents=True,exist_ok=False)
    data=json.loads(a.catalog.read_text());catalog=data['catalog'];b=data['binding']
    for key in ('run','scene_sha256','model_sha256'):b[key]=bytes.fromhex(b[key])
    b['actor_ids']=tuple(b['actor_ids']);binding=SceneBinding(**b)
    if catalog_digest(catalog)!=binding.scene_sha256:raise ValueError('source catalog digest')
    sock=socket.socket(fileno=a.socket_fd);sock.setblocking(False);consumer=SceneConsumer(sock,binding,
        next_epoch=43 if os.environ.get('STRATADRIVE_M10_WALL_REJOIN')=='1' else None)
    report=dict(schema='m10-paired-renderer-v1',status='FAIL',condition=a.condition,
        mapped=[],ticks=[],raw=[],preparation=[],inference=[],errors=[],cleanup_errors=[],
        complete_visual_scene=False,perception_publications=0,endurance_seconds=a.endurance_seconds)
    gc_window=HostStopGCWindow(report)
    visual_socket = socket.socket(fileno=a.visual_observation_fd) if a.visual_observation_fd is not None else None
    if visual_socket is not None:
        from visual_witness_v1 import send_inspection
        visual_socket.setblocking(False)
    client=carla.Client('127.0.0.1',a.port);client.set_timeout(2)
    world=sensor=history=inference=None;clones={};records=deque()
    recording_format='bgra' if raw_recording else 'zstd1'
    if os.environ.get('STRATADRIVE_M10_SHUFFLE_RECORDING')=='1':
        recording_format='blosc-lz4-shuffle'
    recorder=ShardRecorder(
        a.output,bounds['camera_frames'],bounds['stored_bytes'],encoding=recording_format,
        release_cache=os.environ.get('STRATADRIVE_M10_RELEASE_RECORDING_CACHE')=='1',
        defer_rgb_hash=defer_rgb_hash,
    ) if a.endurance_seconds else MemoryRecorder(a.output/'spill',96)
    report['retained_camera_buffer']=retain_camera_buffer
    lock=threading.Lock();accepting=True;held=None
    dispatch_live=False
    associated_frame=0
    warmup_exposures=deque(maxlen=2)
    try:
        world=client.get_world();road=world.get_map()
        if road.name!=catalog['map'] or sha(road.to_opendrive().encode())!=catalog['xodr_sha256']:
            raise ValueError('renderer map differs from authoritative source')
        if any(x.type_id.startswith(('vehicle.','walker.','sensor.')) for x in world.get_actors()):
            raise ValueError('dedicated empty renderer')
        settings=world.get_settings();settings.synchronous_mode=True;settings.fixed_delta_seconds=.05
        settings.no_rendering_mode = os.environ.get("STRATADRIVE_M10_SKIP_SPECTATOR_DRAW") == "1"
        world.apply_settings(settings)
        report["viewport_draw_disabled"] = world.get_settings().no_rendering_mode
        if report["viewport_draw_disabled"] != settings.no_rendering_mode:
            raise ValueError("renderer viewport setting readback")
        weather=carla.WeatherParameters()
        for name,value in catalog['environment']['weather'].items():setattr(weather,name,value)
        world.set_weather(weather)
        for light in world.get_actors().filter('traffic.traffic_light'):
            light.set_state(carla.TrafficLightState.Red);light.freeze(True)
        world.tick()
        if environment(world)!=catalog['environment']:raise ValueError('renderer frozen environment mismatch')
        for index,item in enumerate(catalog['actors']):
            bp=world.get_blueprint_library().find(item['blueprint'])
            for name,value in item['attributes'].items():
                if bp.has_attribute(name) and bp.get_attribute(name).is_modifiable:bp.set_attribute(name,value)
            p=item['initial_pose'];p={k:tuple(v) if isinstance(v,list) else v for k,v in p.items()}
            clone=spawn_clone(world,carla,bp,road.get_spawn_points()[index+3],ActorPose(**p))
            clones[item['id']]=clone
            if clone.type_id!=item['blueprint'] or dict(clone.attributes)!=item['attributes']:
                raise ValueError('clone blueprint/attributes differ from source')
        adapter=KinematicRenderer(client,world,carla,binding,clones)
        bp=world.get_blueprint_library().find('sensor.camera.rgb')
        attrs=dict(image_size_x='2560',image_size_y='1536',fov='90',sensor_tick=str(camera_period/1000),
                   role_name='m10_paired_diagnostic',enable_postprocess_effects='True')
        for name,value in attrs.items():bp.set_attribute(name,value)
        pose=catalog['camera_relative']
        sensor=world.spawn_actor(bp,carla.Transform(carla.Location(pose['x'],pose['y'],pose['z']),
            carla.Rotation(pose['pitch'],pose['yaw'],pose['roll'])),attach_to=clones[catalog['ego_id']])
        for name,value in attrs.items():
            actual=sensor.attributes[name]
            if name in ('role_name','enable_postprocess_effects'):
                if actual.lower()!=value.lower():raise ValueError('camera configuration readback')
            elif float(actual)!=float(value):raise ValueError('camera configuration readback')
        calibration=dict(attributes=dict(sensor.attributes),relative=pose)
        session=RenderSession(binding,uuid.uuid4().bytes,world.id,sensor.id,bytes.fromhex(sha(json.dumps(calibration,sort_keys=True).encode())))
        report['session']=dict(instance=session.renderer_instance.hex(),world=world.id,camera_id=sensor.id,
                               calibration=calibration,calibration_sha256=session.calibration_sha256.hex())
        report['clones']=[dict(source_actor_id=k,clone_actor_id=v.id,blueprint=v.type_id,attributes=dict(v.attributes)) for k,v in clones.items()]
        reference = catalog.get("visual_reference")
        if reference:
            from wall_visual_sample import apply_reference, inspect_actors
            apply_reference(carla, clones, reference)
            report["visual_samples"] = []
        history=RenderAssociations(session)
        inference=DiagnosticInference(a,world.id,report)
        if not inference.ready.wait(30) or report['errors']:raise RuntimeError('diagnostic model preparation')

        # Callback delivery and renderer registration share the lock. A frame
        # that arrives before its verified tick stays queued for that tick.
        def dispatch_pending(verified_only):
            while records:
                row,raw=records[0]
                if verified_only and row['frame']>associated_frame:
                    break
                records.popleft()
                image=history.consume(renderer_instance=session.renderer_instance,renderer_world=world.id,
                    camera_id=sensor.id,bgra=raw,**row)
                if image is not None:
                    x=image.association
                    report['mapped'].append(dict(renderer_frame=x.renderer_frame,renderer_source_ns=x.renderer_source_ns,
                        physical_frame=x.scene.frame,physical_source_ns=x.scene.source_ns,
                        original_acquisition_begin_ns=x.scene.acquired_begin_ns,
                        original_acquisition_end_ns=x.scene.acquired_end_ns,scene_sha256=x.scene_sha256,
                        callback_received_ns=image.received_wall_ns,accepted_for_control=False))
                    inference.offer(image)

        def register(association):
            nonlocal associated_frame
            with lock:
                history.record(association)
                associated_frame=association.renderer_frame
                if dispatch_live:
                    dispatch_pending(verified_only=True)

        def callback(image):
            begin=time.monotonic_ns()
            with lock:
                if not accepting:return
                row=dict(frame=image.frame,source_ns=round(image.timestamp*1e9),
                    received_wall_ns=begin,width=image.width,height=image.height)
                raw=RetainedCameraBuffer(image) if retain_camera_buffer else bytes(image.raw_data)
                saved=recorder.offer(dict(row, buffer_ready_ns=time.monotonic_ns()),raw)
                if continuous_grid and not dispatch_live:
                    warmup_exposures.append(image.frame)
                if len(records)>=8:
                    report['errors'].append('bounded callback association queue full; raw retained')
                elif saved:
                    records.append((row,raw))
                    if dispatch_live:
                        try:dispatch_pending(verified_only=True)
                        except ValueError:report['errors'].append(traceback.format_exc())
                else:report['errors'].append('camera capacity exceeded; overflow retained')
        sensor.listen(callback)
        def drain():
            with lock:dispatch_pending(verified_only=dispatch_live)
        report['renderer_wall_hz']=wall_hz
        report['target_camera_wall_hz']=target_camera_hz;report['camera_period_ms']=camera_period
        for _ in range(8):
            if period:time.sleep(max(0,(next_tick-time.monotonic_ns())/1e9))
            next_tick=time.monotonic_ns()+period
            last_warmup_frame=world.tick()
            drain()
        ready = dict(ready=True, world=world.id, camera=sensor.id)
        if a.render_box_trace_fd is not None:
            ready["instance"] = report["session"]["instance"]
            ready["calibration_sha256"] = report["session"]["calibration_sha256"]
        if visual_socket is not None:
            ready["clone_ids"] = {actor: clone.id for actor, clone in clones.items()}
        ready_path = a.output / 'ready.tmp'
        ready_path.write_text(json.dumps(ready)+'\n')
        if continuous_grid:
            phase_ns=int(os.environ["STRATADRIVE_M10_STOP_RENDER_PHASE_MS"])*1_000_000
            with lock:
                exposures=tuple(warmup_exposures)
            startup_phase=first_render_phase(period,phase_ns,last_warmup_frame,exposures)
            next_tick=aligned_scene_release(max(next_tick,time.monotonic_ns()),2*period,startup_phase)
            report['camera_grid_start']=dict(last_warmup_frame=last_warmup_frame, warmup_exposures=exposures,
                capture_phase_ns=phase_ns, first_renderer_phase_ns=startup_phase, first_scheduled_ns=next_tick)
        gc_window.start()
        with lock:dispatch_live=continuous_grid
        ready_path.replace(a.output / 'ready.json')
        deadline=time.monotonic()+bounds['renderer_seconds']
        sample_period=100 if os.environ.get('STRATADRIVE_M10_WALL_REJOIN')=='1' else 400
        sample_width=int(os.environ.get("STRATADRIVE_M10_WITNESS_WIDTH","24")) if sample_period==100 else 24
        previous_tick_complete = 0
        grid_wake_ns = first_scene_probe_ns = scene_probes = 0
        while time.monotonic()<deadline:
            if report['errors'] or (a.endurance_seconds and recorder.failed()):raise RuntimeError('camera/inference diagnostic error')
            take_started = time.monotonic_ns()
            if continuous_grid and not previous_tick_complete and take_started>=next_tick+period:
                # The physics peer can take several startup slots to publish.
                # Keep the first unexecuted tick in the same half of the grid.
                next_tick=aligned_scene_release(take_started,2*period,startup_phase)
                grid_wake_ns = first_scene_probe_ns = scene_probes = 0
            if period and take_started<next_tick:
                if continuous_grid:
                    readable, _, _ = select.select([sock], [], [], (next_tick-take_started)/1e9)
                    woke = time.monotonic_ns()
                    if readable:
                        consumer.stage_latest(woke)
                        if consumer.closed:break
                    if woke>=next_tick:
                        grid_wake_ns = woke
                else:
                    time.sleep(.001)
                    drain()
                continue
            if continuous_grid:
                if not scene_probes:
                    first_scene_probe_ns = take_started
                scene_probes += 1
            if continuous_grid:
                staged=consumer.stage_latest(take_started)
                if staged is not None and staged.acquired_begin_ns<next_tick-period and take_started<next_tick+1_000_000:
                    # A newly scheduled export may be arriving this poll. Keep
                    # the previous immutable candidate while checking once more.
                    time.sleep((next_tick+1_000_000-take_started)/1e9)
                    continue
                scene=consumer.consume_staged(time.monotonic_ns())
            else:
                scene=consumer.take(take_started)
            if consumer.closed:break
            if scene is None:
                time.sleep(.001)
                if not continuous_grid:
                    drain()
                continue
            if scene.binding!=session.physical:
                with lock:
                    history.close()
                    session=replace(session,physical=scene.binding)
                    history=RenderAssociations(session)
                adapter.binding=scene.binding
            begin=time.monotonic_ns();adapter.apply(scene)
            wall_wheels = catalog.get("wheel_observation") == "authenticated-game-thread-v1"
            if wall_wheels != (scene.wheels is not None):
                raise ValueError("wheel observation missing or undeclared")
            wheel_read = None
            if wall_wheels:
                if scene.wheels.actor != catalog['ego_id']:
                    raise ValueError("wheel source actor mismatch")
                wheel_request = dict(actor=clones[scene.wheels.actor].id, key=os.environ['STRATADRIVE_M10_VISUAL_INSPECT_KEY'])
                applied = json.loads(client.m7_nodrive(json.dumps(dict(wheel_request,
                    op="apply_measured_wheels", wheels=scene.wheels.renderer_rows()))))
                if applied.get("ok") is not True:raise ValueError("renderer wheel application")
            end=time.monotonic_ns()
            start=time.monotonic_ns()
            scheduled = next_tick
            next_tick=next_scene_release(next_tick,start,period) if continuous_grid else start+period
            frame=world.tick();snapshot=world.get_snapshot();finish=time.monotonic_ns()
            if snapshot.frame!=frame:raise ValueError('actual renderer tick identity')
            if wall_wheels:
                wheel_read = json.loads(client.m7_nodrive(json.dumps(dict(wheel_request,
                    op="read_renderer_wheels", frame=str(frame)))))
                if (wheel_read.get("ok") is not True or int(wheel_read["frame"]) != frame
                        or round(wheel_read["source_seconds"]*1e9) != round(snapshot.timestamp.elapsed_seconds*1e9)):
                    raise ValueError("renderer wheel readback frame mismatch")
            readback=adapter.verify(scene,snapshot)
            ego=next(p for p in scene.actors if p.actor_id==catalog['ego_id'])
            expected_camera=multiply(matrix(ego.position_m,ego.quaternion_xyzw),
                matrix((pose['x'],pose['y'],pose['z']),quaternion(pose['pitch'],pose['yaw'],pose['roll'])))
            camera_matrix=sensor.get_transform().get_matrix()
            camera_error=max(abs(expected_camera[i][j]-camera_matrix[i][j]) for i in range(4) for j in range(4))
            if camera_error>1e-4:raise ValueError('same-frame camera calibration readback')
            association=RenderAssociation(session,scene,frame,round(snapshot.timestamp.elapsed_seconds*1e9),begin,end,start,finish)
            association_ready_ns=time.monotonic_ns()
            if continuous_grid:
                register(association)
            observed = None
            if reference and scene.frame % sample_period < sample_width:
                observed = inspect_actors(client, sorted(clone.id for clone in clones.values()), frame)
                if round(observed["source_seconds"] * 1e9) != round(snapshot.timestamp.elapsed_seconds * 1e9):
                    raise ValueError("renderer visual sample time differs from tick")
                report["visual_samples"].append(observed)
            if visual_socket is not None and observed is not None:
                # A witness designates the actual exposed pose of all four wheels.
                if (wheel_read["actor"] != clones[scene.wheels.actor].id or
                        wheel_read["wheel_animation"] != scene.wheels.renderer_rows()):
                    observed["transport"] = "wheel_mismatch"
                else:
                    observed["transport"] = send_inspection(visual_socket, association, observed)
            if not continuous_grid:
                register(association)
            if wall_wheels:
                report.setdefault("wheel_readbacks", []).append(wheel_read)
            report['ticks'].append(dict(renderer_frame=frame,renderer_source_ns=association.renderer_source_ns,
                physical_frame=scene.frame,scene_sha256=association.scene_sha256,
                apply_begin_ns=begin,apply_end_ns=end,tick_begin_ns=start,tick_end_ns=finish,clone_readback=readback,
                camera_world_matrix=camera_matrix,camera_max_error=camera_error))
            if continuous_grid:
                report['ticks'][-1].update(scheduled_tick_ns=scheduled, scene_take_ns=take_started,
                                           previous_tick_complete_ns=previous_tick_complete,
                                           association_ready_ns=association_ready_ns, grid_wake_ns=grid_wake_ns,
                                           first_scene_probe_ns=first_scene_probe_ns, scene_probes=scene_probes)
            if continuous_grid:
                # Live callbacks and tick registration dispatch verified images.
                # The scene wait path can run independently of their shared lock.
                previous_tick_complete=time.monotonic_ns()
                grid_wake_ns = first_scene_probe_ns = scene_probes = 0
            else:
                consumer.release()
                drain()
        else:raise TimeoutError('paired renderer finite horizon')
        drain();report['status']='EXECUTED_REQUIRES_AUDIT'
    except Exception:
        report['error']=traceback.format_exc();report['error_wall_ns']=time.monotonic_ns()
        # Parent audit, not this exception handler, decides whether an RPC error
        # occurred after its declared renderer-exit injection.
    finally:
        report['cleanup_begin_ns']=time.monotonic_ns()
        with lock:dispatch_live=False
        gc_window.finish()
        dead=observed_process_exit(a.server_pidfd) if a.condition=='stall-crash' else None
        if visual_socket is not None:
            visual_socket.close()
        consumer.close()
        if inference:
            try:inference.stop()
            except Exception:report['cleanup_errors'].append(traceback.format_exc())
        if sensor and dead is None:
            try:sensor.stop()
            except Exception:report['cleanup_errors'].append(traceback.format_exc())
        with lock:accepting=False
        actors=[actor for actor in [sensor,*reversed(list(clones.values()))] if actor]
        if dead is not None:
            report['dead_server_cleanup']=dict(observed_exit_ns=dead,
                skipped_actor_ids=[actor.id for actor in actors],
                skipped_operations=['sensor.stop','actor.destroy','world.hold'])
        for actor in ([] if dead is not None else actors):
            if actor:
                try:
                    if not actor.destroy():raise ValueError('renderer actor destroy failed')
                except Exception:report['cleanup_errors'].append(traceback.format_exc())
        if world and dead is None:
            try:held=hold(world)
            except Exception:report['cleanup_errors'].append(traceback.format_exc())
        if not recorder.close():report['cleanup_errors'].append('raw recorder stop')
        report['recorder']=recorder.report()
        records.clear()
        if a.endurance_seconds:report['raw']=report['recorder']['records']
        for index,(row,raw) in enumerate([] if a.endurance_seconds else recorder.iter_raw()):
            path=f'{index:03d}-{row["frame"]}.bgra.z';stored=zlib.compress(raw,1);(a.output/path).write_bytes(stored)
            rgb=Image.frombytes('RGB',(2560,1536),raw,'raw','BGRX').tobytes()
            report['raw'].append(dict(**row,path=path,stored_sha256=sha(stored),bgra_sha256=sha(raw),rgb_sha256=sha(rgb)))
        if inference:
            report['numeric_raw']=[]
            for i,raw in enumerate(inference.raw):
                path=a.output/f'numeric-{i:03d}.npz';np.savez_compressed(path,**raw)
                report['numeric_raw'].append(dict(index=i,path=path.name,sha256=sha(path.read_bytes())))
        if held:
            try:report['quiescent_cleanup']=verify_hold(world,held)
            except Exception:report['cleanup_errors'].append(traceback.format_exc())
        report['consumer']=dict(received=consumer.received,expired=consumer.expired)
        if continuous_grid:report['consumer']['staged_replaced']=consumer.staged_replaced
        os.close(a.server_pidfd)
        if report['cleanup_errors'] and report['status']=='EXECUTED_REQUIRES_AUDIT':report['status']='FAIL'
        (a.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:report[k] for k in ('status','error') if k in report}))
    return 0 if report['status']=='EXECUTED_REQUIRES_AUDIT' else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--catalog',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--socket-fd',type=int,required=True);p.add_argument('--port',type=int,choices=(2300,),required=True)
    p.add_argument('--visual-observation-fd', type=int)
    p.add_argument('--render-box-trace-fd', type=int)
    p.add_argument('--server-pidfd',type=int,required=True)
    p.add_argument('--endurance-seconds',type=int,choices=(0,30,300),default=0)
    p.add_argument('--condition',choices=('normal','stall-exit','stall-crash'),required=True)
    for name in ('detector','models','library'):p.add_argument('--'+name,type=Path,required=True)
    raise SystemExit(main(p.parse_args()))
