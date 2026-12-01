"""Opt-in paired scene observer. It never owns a physical tick or control write."""
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
import traceback
import uuid

from physical_ai.perception.scene_capture_v1 import ReceiptSceneJoiner, observe, catalog_digest
from physical_ai.perception.scene_mailbox_v1 import SceneBinding, ScenePublisher, encode, socket_pair
from paired_fault_v1 import STOP_INTERVAL,CRASH_INTERVAL,STALL_NS
from endurance_profile_v1 import aligned_scene_release, limits, next_scene_release
from endurance_host_v1 import command as placed_command

WEATHER_FIELDS=('cloudiness','precipitation','precipitation_deposits','wind_intensity',
    'sun_azimuth_angle','sun_altitude_angle','fog_density','fog_distance','fog_falloff',
    'wetness','scattering_intensity','mie_scattering_scale','rayleigh_scattering_scale','dust_storm')


def environment(world):
    weather=world.get_weather()
    lights=[dict(matrix=x.get_transform().get_matrix(),state=str(x.get_state()),frozen=x.is_frozen())
            for x in world.get_actors().filter('traffic.traffic_light')]
    return dict(weather={n:getattr(weather,n) for n in WEATHER_FIELDS if hasattr(weather,n)},
                traffic_lights=sorted(lights,key=lambda x:json.dumps(x['matrix'])))


def prepare_actors(world,ego,carla):
    """One declared parked vehicle and walker; no autonomous traffic controller."""
    extras=[]
    try:
        # SpawnActor returns before the SDK episode cache necessarily contains
        # the new ego. Its immediate Actor.get_transform() can still be identity.
        # This explicit preparation tick precedes native bind/START.
        frame=world.tick();snapshot=world.get_snapshot();state=snapshot.find(ego.id)
        if snapshot.frame!=frame or state is None:raise ValueError('ego preparation snapshot')
        pose=state.get_transform()
        for light in world.get_actors().filter('traffic.traffic_light'):
            light.set_state(carla.TrafficLightState.Red);light.freeze(True)
        bp=world.get_blueprint_library().find('vehicle.tesla.model3');bp.set_attribute('role_name','m10_static_car')
        parked=world.spawn_actor(bp,world.get_map().get_spawn_points()[1]);extras.append(parked)
        parked.set_simulate_physics(False)
        bp=world.get_blueprint_library().find('walker.pedestrian.0001')
        if bp.has_attribute('is_invincible'):bp.set_attribute('is_invincible','true')
        point=pose.transform(carla.Location(x=8,y=3,z=1));requested=carla.Transform(point,pose.rotation)
        walker=world.spawn_actor(bp,requested);extras.append(walker)
        walker.set_simulate_physics(False)
        return extras,dict(frame=frame,world=snapshot.id,ego_actor=ego.id,
            ego_matrix=pose.get_matrix(),walker_actor=walker.id,walker_requested_matrix=requested.get_matrix(),
            walker_relative_m=[8.,3.,1.],native_session_started=False,control_writes=0)
    except Exception:
        for actor in reversed(extras):actor.destroy()
        raise


class PairedCapture:
    def __init__(self,args,world,ego,binding,geometry):
        self.args,self.world=args,world
        self.bounds=limits(getattr(args,'endurance_seconds',0))
        self.root=args.output/'paired';self.root.mkdir()
        self.visual_receiver = None
        self.original_visuals = {}
        self.box_receiver = None
        self.witness_sender = self.witness_receiver = None
        self.lock=threading.Lock();self.stopping=False;self.process=None;self.publisher=None;self.tick_id=None
        self.report=dict(schema='m10-paired-scene-source-v1',observations=[],exports=[],queries=[],events=[],errors=[],
                         query_timings=[],cleanup_errors=[],complete_visual_scene=False,perception_publications=0)
        if getattr(args, 'continuous_stop', False):
            self.report['scheduled_queries'] = []
        self.poll_period_ns=1_000_000_000//args.paired_export_hz
        self.report['export_period_ns']=self.poll_period_ns
        self.report['endurance_seconds']=self.bounds['seconds']
        self.next_export_ns=0;self.last_poll=0;self.stopped_at=None;self.resumed=False;self.exited=False
        # Keep a pidfd for the runner-owned renderer; PID reuse cannot retarget a fault.
        cmdline=Path(f'/proc/{args.paired_renderer_pid}/cmdline').read_bytes().split(b'\0')
        executable=getattr(args,'paired_renderer_executable',None)
        expected=str(executable.resolve()).encode() if executable else None
        correct=cmdline[0]==expected if expected else cmdline[0].endswith(b'/UE4Editor')
        if b'-carla-rpc-port=2300' not in cmdline or not correct:
            raise ValueError('expected dedicated renderer process')
        self.renderer_fd=os.pidfd_open(args.paired_renderer_pid)
        actors=sorted([a for a in world.get_actors() if a.type_id.startswith(('vehicle.','walker.'))],key=lambda a:a.id)
        if len(actors)!=3 or ego.id not in [a.id for a in actors]:raise ValueError('declared three-actor scene')
        ids=tuple(a.id for a in actors);snap=world.get_snapshot();now=time.monotonic_ns()
        initial=observe(snap,ids,now,time.monotonic_ns)
        road=world.get_map()
        self.catalog=dict(schema='m10-live-actor-catalog-v1',map=road.name,
            xodr_sha256=hashlib.sha256(road.to_opendrive().encode()).hexdigest(),
            source_world=world.id,ego_id=ego.id,world_actor_ids=list(initial.inventory),
            actors=[dict(id=a.id,blueprint=a.type_id,attributes=dict(a.attributes),
                         initial_pose=asdict(p)) for a,p in zip(actors,initial.actors)],
            environment=environment(world),geometry=geometry,
            actor_preparation=args.paired_actor_preparation,
            export_period_ns=self.poll_period_ns,
            camera_relative=dict(x=1.4,y=0.,z=1.7,pitch=0.,yaw=0.,roll=0.),
            visual_state_missing=['same-frame wheel/bone animation','material/asset-content verification'],
            scope='same-frame actor roots and frozen environment; diagnostic rendering, no visual admission')
        self.visual_reference = getattr(args, "visual_reference", None)
        if self.visual_reference:
            self.catalog["visual_reference"] = self.visual_reference
        self.wheel_capture = os.environ.get("STRATADRIVE_M10_WALL_WHEELS") == "1"
        if self.wheel_capture:
            self.catalog["wheel_observation"] = "authenticated-game-thread-v1"
            self.report["wheel_queries"] = []
        self.binding=SceneBinding(42,uuid.UUID(binding['run']).bytes,world.id,int(binding['physics']['generation']),
            5_000_000,catalog_digest(self.catalog),bytes.fromhex(binding['model_sha256']),ids)
        self.joiner=ReceiptSceneJoiner(self.binding,initial.inventory,ego.id,int(binding['session']),geometry)
        b=asdict(self.binding)
        for key in ('run','scene_sha256','model_sha256'):b[key]=b[key].hex()
        (self.root/'catalog.json').write_text(json.dumps(dict(catalog=self.catalog,binding=b),indent=2)+'\n')

    def start(self):
        tx,rx=socket_pair();self.publisher=ScenePublisher(tx,self.binding)
        visual_sender = box_sender = None
        try:
            if os.environ.get('STRATADRIVE_M10_RENDER_BOX_TRACE') == '1':
                self.box_receiver, box_sender = socket_pair()
                if os.environ.get('STRATADRIVE_M10_SOURCE_WITNESS') == '1':
                    self.witness_sender, self.witness_receiver = socket_pair()
                    if os.environ.get('STRATADRIVE_M10_VISUAL_WITNESS') == '1':
                        from visual_witness_v1 import channel
                        self.visual_receiver, visual_sender = channel()
                        self.report['live_visual_comparisons'] = []
            command=[os.sys.executable,str(Path(__file__).with_name('carla_paired_renderer_v1.py')),
                '--catalog',str(self.root/'catalog.json'),'--socket-fd',str(rx.fileno()),
                '--server-pidfd',str(self.renderer_fd),
                '--port',str(self.args.paired_renderer_port),'--output',str(self.root/'renderer'),
                '--condition',self.args.paired_condition,'--detector',str(self.args.detector),
                '--endurance-seconds',str(self.bounds['seconds']),
                '--models',str(self.args.models),'--library',str(self.args.library)]
            descriptors = [rx.fileno(), self.renderer_fd]
            if box_sender is not None:
                command += ['--render-box-trace-fd', str(box_sender.fileno())]
                descriptors.append(box_sender.fileno())
            if visual_sender is not None:
                command += ['--visual-observation-fd', str(visual_sender.fileno())]
                descriptors.append(visual_sender.fileno())
            self.log=(self.root/'renderer-client.log').open('w')
            env=dict(os.environ);env.pop('STRATADRIVE_M7_OWNER_KEY',None)
            self.process=subprocess.Popen(placed_command('pipeline',command),pass_fds=descriptors,stdout=self.log,stderr=subprocess.STDOUT,env=env)
        finally:
            rx.close()
            if visual_sender is not None:
                visual_sender.close()
            if box_sender is not None:
                box_sender.close()
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            if self.process.poll() is not None:raise RuntimeError('renderer preparation failed; see renderer-client.log')
            if (self.root/'renderer/ready.json').exists():break
            time.sleep(.02)
        else:raise TimeoutError('bounded paired renderer preparation')
        if self.box_receiver is not None:
            from render_box_packet import session_bytes
            ready = json.loads((self.root/'renderer/ready.json').read_bytes())
            ready['camera_id'] = ready['camera']
            if self.visual_receiver is not None:
                self.clone_ids = {int(k): v for k, v in ready['clone_ids'].items()}
                self.kinds = {a['id']: a['blueprint'] for a in self.catalog['actors']}
                if self.clone_ids.keys() != self.kinds.keys() or len(set(self.clone_ids.values())) != 3:
                    raise ValueError('visual clone inventory')
            trusted = json.loads((self.root/'catalog.json').read_bytes())['binding']
            self.box_identity = session_bytes(trusted, ready, bytes.fromhex(os.environ['STRATADRIVE_M10_RENDER_BOX_MODEL']))
        self.tick_id=self.world.on_tick(self.observed)

    def observed(self,snapshot):
        begin=time.monotonic_ns()
        with self.lock:
            if self.stopping:return
            try:
                o=observe(snapshot,self.binding.actor_ids,begin,time.monotonic_ns)
                self.joiner.add(o)
                if len(self.report['observations'])>=self.bounds['observations']:raise ValueError('bounded paired observer')
                self.report['observations'].append(asdict(o))
            except Exception:self.report['errors'].append(traceback.format_exc());self.stopping=True

    def pump(self,status,rpc,rejoin_observer=None):
        now=time.monotonic_ns();count=int(status['wall_frames'])
        if self.report['errors']:raise RuntimeError('paired scene observer failed')
        if self.args.paired_condition in ('stall-exit','stall-crash'):
            crash=self.args.paired_condition=='stall-crash'
            if count>=(STOP_INTERVAL if crash else 120) and self.stopped_at is None:
                signal.pidfd_send_signal(self.renderer_fd,signal.SIGSTOP);self.stopped_at=now
                self.report['events'].append(dict(action='SIGSTOP',wall_ns=now,physical_intervals=count))
                self.save_events()
            if self.stopped_at and not self.resumed and crash:
                event=self.report['events'][0]
                if 'observed_stopped_ns' not in event:
                    stat=Path(f'/proc/{self.args.paired_renderer_pid}/stat').read_text()
                    state=stat[stat.rfind(')')+2:].split()[0]
                    if state=='T':
                        event.update(observed_stopped_ns=time.monotonic_ns(),observed_proc_state=state)
                        self.save_events()
            if self.stopped_at and not self.resumed and now-self.stopped_at>=STALL_NS:
                signal.pidfd_send_signal(self.renderer_fd,signal.SIGCONT);self.resumed=True
                self.report['events'].append(dict(action='SIGCONT',wall_ns=now,physical_intervals=count))
                self.save_events()
            if count>=(CRASH_INTERVAL if crash else 280) and self.resumed and not self.exited:
                signal.pidfd_send_signal(self.renderer_fd,signal.SIGKILL if crash else signal.SIGINT);self.exited=True
                self.report['events'].append(dict(action='SIGKILL' if crash else 'SIGINT',wall_ns=now,physical_intervals=count))
                self.save_events()
        if getattr(self.args, "continuous_stop", False):
            if not self.next_export_ns:
                self.next_export_ns=aligned_scene_release(now,self.poll_period_ns)
            if now < self.next_export_ns:
                if self.visual_receiver is not None:
                    self.compare_visual()
                now=time.monotonic_ns()
                if now < self.next_export_ns:
                    self.publisher.pump(now)
                    return
                compare_after=False
            else:
                compare_after=True
            scheduled = self.next_export_ns
            self.next_export_ns=next_scene_release(scheduled,now,self.poll_period_ns)
            self.export_scene(rpc,rejoin_observer,scheduled,now)
            if compare_after and self.visual_receiver is not None:
                self.compare_visual()
        else:
            if self.visual_receiver is not None:
                self.compare_visual()
            if now-self.last_poll<self.poll_period_ns:return
            self.last_poll=now
            self.export_scene(rpc,rejoin_observer,None,now)

    def export_scene(self,rpc,rejoin_observer,scheduled,now):
        params = {"actors": list(self.binding.actor_ids)} if self.visual_reference else {}
        begin=time.monotonic_ns();response=rpc('receipt_wheels' if self.wheel_capture else 'receipt', **params);end=time.monotonic_ns();receipt=response.get('receipt')
        self.report['query_timings'].append(dict(begin_ns=begin,end_ns=end,frame=receipt.get('frame') if receipt else None))
        if scheduled is not None:
            self.report['scheduled_queries'].append(dict(scheduled_ns=scheduled, pump_ns=now, query_begin_ns=begin))
        if self.wheel_capture:
            reading = response.get('wall_wheels')
            self.report['wheel_queries'].append(reading)
        if receipt is None:return
        incoming=int(receipt['application'])
        if incoming!=self.binding.epoch:
            if rejoin_observer is None or self.binding.epoch!=42 or incoming!=43:
                raise ValueError('unexpected physical application epoch')
            # The new original receipt came from the authoritative physical
            # adapter. Old in-flight snapshots retain their immutable binding.
            rejoin_observer(incoming)
            with self.lock:
                self.binding=replace(self.binding,epoch=incoming)
                self.joiner.binding=self.binding
            self.publisher.binding=self.binding
            self.original_visuals.clear()
            self.report['rejoin_frame']=int(receipt['frame'])
        with self.lock:scene=self.joiner.join(receipt,time.monotonic_ns())
        self.report['queries'].append(receipt)
        if scene is not None and self.wheel_capture:
            if reading is None:
                scene = None
            else:
                from physical_ai.perception.wheel_observation_v1 import WheelObservation
                wheels = WheelObservation.from_receipt_query(receipt, reading, end)
                scene = replace(scene, wheels=wheels, acquired_end_ns=max(scene.acquired_end_ns, wheels.end_ns))
        if scene is not None:
            at=time.monotonic_ns();offered=self.publisher.offer(scene,at)
            encoded = encode(scene)
            disposition = {}
            if self.witness_sender is not None and offered:
                from render_box_packet import source_witness
                data = source_witness(scene, encoded)
                try:
                    if self.witness_sender.send(data) != len(data):
                        raise RuntimeError('partial source witness packet')
                    disposition['witness'] = 'sent'
                except BlockingIOError:
                    disposition['witness'] = 'backpressure'
                except (BrokenPipeError, ConnectionResetError):
                    disposition['witness'] = 'closed'
            self.report['exports'].append(dict(frame=scene.frame,source_ns=scene.source_ns,
                acquired_begin_ns=scene.acquired_begin_ns,acquired_end_ns=scene.acquired_end_ns,
                offered_wall_ns=at,offered=offered,packet_hex=encoded.hex(),**disposition))
            ref = response.get('visual_reference')
            if self.visual_receiver is not None and offered and ref is not None:
                # Export the small scene first. The renderer can expose it while
                # the observer reads this immutable record from the physical server.
                read = rpc('wall_visual_record_live', index=ref['index'])
                record = read['record']
                visual = record['visual']
                if (not read['ok'] or record['reference'] != ref or int(ref['frame']) != scene.frame
                        or ref['ticket'] != receipt['ticket'] or ref['begin_ns'] != visual['begin_ns']
                        or ref['end_ns'] != visual['end_ns']
                        or not scene.wheels.end_ns <= int(visual['begin_ns']) <= int(visual['end_ns']) <= end):
                    raise ValueError('physical inspection receipt bracket')
                if len(self.original_visuals) >= 8:
                    del self.original_visuals[next(iter(self.original_visuals))]
                self.original_visuals[scene.frame] = (hashlib.sha256(encoded).hexdigest(), visual)
        else:self.publisher.pump(time.monotonic_ns())

    def compare_visual(self):
        from visual_witness_v1 import MAX_BYTES, VISUAL_WIRE, compare
        try:
            data = self.visual_receiver.recv(MAX_BYTES + 1)
        except BlockingIOError:
            return
        if not data:
            return
        if len(data) > MAX_BYTES:
            raise ValueError('oversize renderer inspection')
        row = json.loads(data)
        physical, frame = row['physical_frame'], row['renderer_frame']
        observed = row['observed']
        if (frame != int(observed['frame']) or frame <= 0 or not observed['ok']
                or round(observed['source_seconds'] * 1e9) != row['renderer_source_ns']
                or not 0 < int(observed['acquired_begin_ns']) <= int(observed['acquired_end_ns']) <= time.monotonic_ns()):
            raise ValueError('renderer inspection identity or clock')
        original = self.original_visuals.pop(physical, None)
        outcome = 'missing_source'
        if original is not None and original[0] == row['scene_sha256']:
            outcome = compare(original[1], observed, self.clone_ids, self.kinds)
        end = time.monotonic_ns()
        sent = False
        if outcome == 'matched':
            wire = VISUAL_WIRE.pack(b'VSW1', self.binding.run, physical, frame, row['renderer_source_ns'],
                                    end, bytes.fromhex(original[0]))
            try:
                sent = self.witness_sender.send(wire) == len(wire)
            except (BlockingIOError, BrokenPipeError, ConnectionResetError):
                pass
        self.report['live_visual_comparisons'].append(dict(physical_frame=physical, renderer_frame=frame,
                renderer_source_ns=row['renderer_source_ns'], scene_sha256=row['scene_sha256'],
                compared_ns=end, outcome=outcome, sent=sent))

    def save_events(self):
        path=self.root/'control.tmp'
        path.write_text(json.dumps(self.report['events'])+'\n');path.replace(self.root/'control.json')

    def stop(self):
        for sock in (self.witness_sender, self.witness_receiver, self.visual_receiver):
            if sock is not None:
                sock.close()
        if self.box_receiver is not None:
            self.box_receiver.close()
        if self.stopped_at and not self.resumed:
            try:signal.pidfd_send_signal(self.renderer_fd,signal.SIGCONT)
            except ProcessLookupError:pass
        if self.tick_id is not None:self.world.remove_on_tick(self.tick_id)
        with self.lock:self.stopping=True
        if self.publisher:
            self.report['publisher']=dict(sent=self.publisher.sent,replaced=self.publisher.replaced,
                expired=self.publisher.expired,closed=self.publisher.closed)
            self.publisher.close()
        if self.process:
            try:self.report['renderer_client_exit']=self.process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                self.process.kill();self.process.wait();self.report['cleanup_errors'].append('renderer client forced stop')
            self.log.close()
        os.close(self.renderer_fd)
        self.report['joiner']=dict(joined=self.joiner.joined,missing=self.joiner.missing,evicted=self.joiner.evicted,
                                  body_to_actor=self.joiner.body_to_actor,failed=self.joiner.failed)
        self.report['environment_after']=environment(self.world)
        if self.report['environment_after']!=self.catalog['environment']:self.report['errors'].append('source environment changed')
        (self.root/'source.json').write_text(json.dumps(self.report,indent=2)+'\n')
