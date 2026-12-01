#!/usr/bin/env python3
"""Finite actual-native CARLA shadow IPC attempt; no perception authority."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import time
import traceback
import sys
import carla
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "carla"))
from m7_1p_bridge import require
from control_shadow_capture_v1 import Capture
from owner_split_profile_v1 import PROFILES, validate_client
from endurance_profile_v1 import HostStopGCWindow,limits
from endurance_host_v1 import command as placed_command


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--native',type=Path,required=True)
    p.add_argument('--model',type=Path,required=True)
    p.add_argument('--scenario',type=Path,required=True)
    p.add_argument('--ticks',type=int,default=400)
    p.add_argument('--continuous-stop',action='store_true')
    p.add_argument('--wall-rejoin',action='store_true')
    p.add_argument('--pedestrian-stop',action='store_true')
    p.add_argument('--fault',choices=('none','wall-gap','protection','physical-source-loss'),default='none')
    p.add_argument('--cameras',action='store_true')
    p.add_argument('--camera-absent-control',action='store_true')
    p.add_argument('--execution-profile',choices=PROFILES,default='shadow10ms')
    p.add_argument('--warmup-ticks',type=int,choices=(0,150),default=0)
    p.add_argument('--step-ms',type=int,choices=(5,10),default=10)
    p.add_argument('--hv-dependency-ms',type=int,choices=(30,50),default=30)
    p.add_argument('--wall-profile',choices=('wall5-hv30-v1','wall5-hv50-v1'),default='wall5-hv30-v1')
    for name in ("detector", "models", "library"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--wall-clock", type=int, required=True)
    p.add_argument('--paired-renderer-port',type=int)
    p.add_argument('--paired-renderer-pid',type=int)
    p.add_argument('--paired-renderer-executable',type=Path)
    p.add_argument('--prefetch-owner-pid',type=int)
    p.add_argument('--paired-condition',choices=('normal','stall-exit','stall-crash'),default='normal')
    p.add_argument('--paired-export-hz',type=int,choices=(20,50),default=20)
    p.add_argument('--endurance-seconds',type=int,choices=(0,30,300),default=0)
    p.add_argument('--profile-state-path',action='store_true')
    p.add_argument('--native-service-us',type=int,choices=(125,250,500,1000),default=1000)
    p.add_argument('--profile-owner-gc',action='store_true')
    p.add_argument('--structured-state',action='store_true')
    a=p.parse_args()
    bounds=limits(a.endurance_seconds)
    if a.profile_state_path and not a.endurance_seconds:p.error('state path profiling requires endurance')
    if a.native_service_us!=1000 and not (a.profile_state_path and a.endurance_seconds):p.error('explicit profiled endurance service cadence')
    if a.native_service_us<500 and not (a.endurance_seconds==30 and getattr(a,'continuous_stop',False)):
        p.error('sub-500us service requires the 30s continuous stop profile')
    if a.profile_owner_gc and not a.profile_state_path:p.error('GC profiling requires state path')
    if a.structured_state and not a.endurance_seconds:p.error('structured state requires endurance')
    try:validate_client(a)
    except ValueError as error:p.error(str(error))
    if a.paired_renderer_port is not None and (a.execution_profile!='owner5ms' or
            a.paired_renderer_port!=2300 or not a.paired_renderer_pid or a.paired_renderer_pid<=0):
        p.error('paired renderer requires the declared owner5ms and owned renderer port/PID')
    a.output.mkdir(parents=True,exist_ok=False)
    report={'status':'FAIL','scope':'dual-clock experiment; acceptance requires separate audit','fault':a.fault,'model_step_ns':a.step_ms*1000000}
    report['perception_authority']='shadow only; no torque/planner/protection writes'
    if a.wall_rejoin and not a.pedestrian_stop:
        raise ValueError('rejoin requires an admitted pedestrian stop')
    if a.pedestrian_stop:
        if a.fault != 'none' or os.environ.get('STRATADRIVE_M10_VISUAL_WITNESS') != '1':
            raise ValueError('normal stop requires the live visual witness')
        report['perception_authority'] = 'native normal stop until original perception expiry'
    if a.fault == 'physical-source-loss':
        if os.environ.get('STRATADRIVE_M10_VISUAL_WITNESS') != '1':
            raise ValueError('source transport fault requires the registered live visual configuration')
        report['perception_authority'] = 'native protection on failed physical source transport'
    report['world_tick_owner']='existing native server wall owner; no client ticks after bind'
    report['hv_dependency_ns']=a.hv_dependency_ms*1000000
    report['wall_profile']=a.wall_profile
    report['camera_condition']='absent' if a.camera_absent_control else '2k'
    report['execution_profile']=a.execution_profile
    report['endurance_seconds']=a.endurance_seconds
    report['profile_state_path']=a.profile_state_path
    report['native_service_us']=a.native_service_us
    report['structured_state']=a.structured_state
    report['requested_intervals']=a.ticks
    gc_window=HostStopGCWindow(report)
    rows=[];events=[];waits=[];process=actor=world=original=None;bound=False;session=run=None
    paired=None;extras=[]
    original_visual_responses = {}
    streamed_rows=0
    trace_stream=gzip.open(a.output/'trace.jsonl.gz','wt',compresslevel=1) if a.endurance_seconds else None
    capture=Capture(a)
    c=carla.Client('127.0.0.1',2200);c.set_timeout(10)
    def rpc(op,**kw):
        request=dict(op='wall_visual_record' if op == 'wall_visual_record_live' else op,**kw,owner_key=os.environ['STRATADRIVE_M7_OWNER_KEY'])
        if op not in ('bind','describe'):request.update(session=session,run=run)
        begin = time.monotonic_ns()
        wire = c.m7_nodrive(json.dumps(request))
        value = json.loads(wire)
        if a.endurance_seconds and op in ('wall_trace','solver_trace','wall_ingress'):
            events.append(dict(op=op,wall_ns=time.monotonic_ns(),arguments=kw,ok=value.get('ok'),retained_in='trace.jsonl.gz/ingress.json'))
        else:
            if op == 'receipt_wheels' and 'visual_sample' in value:
                # Keep the original server bytes. Decode the large diagnostic graph after STOP.
                original_visual_responses[len(events)] = wire
                del value['visual_sample']
            event = {'op':op,'begin_ns':begin,'wall_ns':time.monotonic_ns(),'response':value}
            if op in ('wall_visual_record','wall_visual_record_live'):
                event['arguments'] = kw
            events.append(event)
        return value
    def native(line):
        require(process.poll() is None,'native exited')
        process.stdin.write(line+'\n');process.stdin.flush()
        require(select.select([process.stdout],[],[],2)[0],'native IO timeout')
        value=process.stdout.readline();require(bool(value),'native EOF')
        return json.loads(value)
    try:
        report['versions']=[c.get_client_version(),c.get_server_version()]
        require(report['versions']==['294096e-dirty']*2,'versions')
        world=c.get_world();require(world.get_map().name.endswith('/Town03_Opt'),'map')
        require(not any(list(world.get_actors().filter(k)) for k in ('vehicle.*','sensor.*','walker.*')),'dedicated world')
        original=world.get_settings();settings=world.get_settings()
        settings.synchronous_mode=True;settings.fixed_delta_seconds=a.step_ms/1000;settings.no_rendering_mode=not a.cameras
        settings.substepping=True;settings.max_substep_delta_time=.01;settings.max_substeps=10
        report['rendering_enabled']=not settings.no_rendering_mode
        world.apply_settings(settings);world.tick()
        bp=world.get_blueprint_library().find('vehicle.lincoln.mkz_2020');bp.set_attribute('role_name','m7_wall_actual')
        actor=world.spawn_actor(bp,world.get_map().get_spawn_points()[0]);world.set_weather(carla.WeatherParameters.ClearNoon)
        if a.paired_renderer_port is not None:
            from paired_scene_capture_v1 import prepare_actors
            extras,a.paired_actor_preparation=prepare_actors(world,actor,carla)
            report['paired_actor_preparation']=a.paired_actor_preparation
        if a.warmup_ticks:
            # Passive pre-bind settling is a diagnostic, never native driving.
            # The NoDrive component does not supply stock VehicleControl state.
            warm=[]
            for _ in range(a.warmup_ticks):
                frame=world.tick();snapshot=world.get_snapshot();state=snapshot.find(actor.id)
                v=state.get_velocity();warm.append({'frame':frame,'time':snapshot.timestamp.elapsed_seconds,'velocity':[v.x,v.y,v.z]})
            report['pre_init_warmup']={'ticks':a.warmup_ticks,'control_writes':0,'native_session_started':False,'observations':warm}
        if capture:capture.attach(world,actor,carla)
        if os.environ.get("STRATADRIVE_M10_WALL_SCENE_SAMPLES") == "1":
            from wall_visual_sample import inspect_actors
            present = sorted([actor, *extras], key=lambda item: item.id)
            frame = world.get_snapshot().frame
            a.visual_reference = inspect_actors(c, [item.id for item in present], frame)
            require(world.get_snapshot().frame == frame, "pre-bind source scene changed")
        binding=rpc('bind',actor=str(actor.id),application='42',model_sha256=hashlib.sha256(a.model.read_bytes()).hexdigest())
        require(binding['ok'],'bind');bound=True;session=binding['session'];run=binding['run'];report['binding']=binding
        if a.structured_state:
            check=rpc('structured_json_check');report['structured_json_check']=check
            from audit_structured_state_v1 import validate_self_check
            validate_self_check(check)
        if a.paired_renderer_port is not None:
            from paired_scene_capture_v1 import PairedCapture
            geometry=rpc('geometry');require(geometry['ok'],'body/actor rest geometry')
            paired=PairedCapture(a,world,actor,binding,geometry['geometry'])
            report['paired_condition']=a.paired_condition
            report['paired_export_hz']=a.paired_export_hz
        model=int(binding['logical_begin_ns'])
        if a.prefetch_owner_pid:
            require(a.endurance_seconds and paired is not None,'parked paired endurance preparation')
            from owner_code_prefetch_v1 import prefetch
            report['owner_code_prefetch']=prefetch(a.prefetch_owner_pid)
        if paired:paired.start()
        signal=(a.output/'wall-signal').resolve()
        stderr=(a.output/'native.stderr').open('w')
        command=['chrt','-f','18',str(a.native.resolve()),str(signal),str((a.output/'native').resolve()),str(a.scenario.resolve()),str(a.step_ms),str(a.hv_dependency_ms), '--perception-shadow', f'{capture.rx.fileno()}:{world.id}:{a.wall_clock}']
        if a.endurance_seconds:command+=['--endurance-seconds',str(a.endurance_seconds)]
        if a.profile_state_path:command.append('--profile-state-path')
        if a.native_service_us!=1000:command+=['--service-us',str(a.native_service_us)]
        descriptors = [capture.rx.fileno()]
        if paired and paired.box_receiver is not None:
            descriptors.append(paired.box_receiver.fileno())
            command += ['--render-box-trace-fd', f'{paired.box_receiver.fileno()}:{paired.box_identity.hex()}']
        if paired and paired.witness_receiver is not None:
            descriptors.append(paired.witness_receiver.fileno())
            flag = '--visual-source-fd' if paired.visual_receiver is not None else '--physical-source-fd'
            if a.pedestrian_stop:
                flag = '--pedestrian-rejoin-fd' if a.wall_rejoin else '--pedestrian-stop-fd'
            if a.continuous_stop:
                if not a.wall_rejoin or not a.pedestrian_stop:
                    raise ValueError('continuous stop requires the registered pedestrian session')
                flag = '--continuous-stop-fd'
            if a.fault == 'physical-source-loss':
                flag = '--protect-source-fd'
            command += [flag, str(paired.witness_receiver.fileno())]
        process=subprocess.Popen(placed_command('native',command),
            pass_fds=descriptors, stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,text=True)
        if paired and paired.box_receiver is not None:
            paired.box_receiver.close()
        if paired and paired.witness_receiver is not None:
            paired.witness_receiver.close()
        capture.rx.close()
        capture.start_publisher()
        if a.profile_state_path and a.endurance_seconds:
            from gpu_irq_observation_v1 import sample_gpu_irq
            report['gpu_irq_before_start'] = sample_gpu_irq()
        gc_window.start()
        started=native(f'START {actor.id} {model} {session} {binding["physics"]["generation"]} {run}');report['native_initial']=started
        assert started.get('service_period_ns',1_000_000)==a.native_service_us*1000,'declared native service cadence'
        require(rpc('wall_start',initial=str(started['initial']),signal_path=str(signal),limit=str(a.ticks))['ok'],'same host wall start')
        report['wall_clock_contract']='host CLOCK_MONOTONIC acquisition; separate original CARLA model dt; no offset conversion'
        fault_sent=False;writers_checked=False;deadline=time.monotonic()+bounds['execution_seconds']
        last_progress=time.monotonic();last_count=0
        while time.monotonic()<deadline:
            status=rpc('wall_status');count=int(status['wall_frames'])
            r=native('GET');report['last_native']=r
            events.append({'op':'native_get','wall_ns':time.monotonic_ns(),'response':r})
            if count>=a.ticks and not status['awaiting_ev_settlement']:break
            if a.fault == 'physical-source-loss' and not fault_sent and count >= 500:
                import socket
                began = time.monotonic_ns()
                paired.witness_sender.shutdown(socket.SHUT_WR)
                report['fault_request'] = dict(kind=a.fault, wall_ns=began, shutdown_end_ns=time.monotonic_ns(),
                                               completed_frames=count, normal_before=int(status['wall_normal_intervals']))
                fault_sent = True
            if paired:paired.pump(status,rpc,capture.rejoin if a.wall_rejoin else None)
            if a.execution_profile=='owner5ms' and int(status.get('wall_normal_intervals','0'))>=10 and not writers_checked:
                checks={'begin_ns':time.monotonic_ns(),'normal_before':int(status['wall_normal_intervals'])}
                blocked=c.apply_batch_sync([carla.command.ApplyVehicleControl(actor.id,carla.VehicleControl(throttle=1))],False)
                checks['batch_denied']=len(blocked)==1 and blocked[0].has_error() and 'M7 exclusive zero-probe owner' in blocked[0].error
                try:world.tick(.05);checks['tick_denied']=False
                except RuntimeError as error:checks['tick_denied']='M7 exclusive zero-probe owner' in str(error)
                denied=rpc('stage_native',frame=str(int(status['frame'])+1),native={})
                checks['external_stage_denied']=not denied['ok'] and denied['reason']=='wall_single_tick_owner'
                checks['end_ns']=time.monotonic_ns();report['writer_checks']=checks
                require(all(checks[k] for k in ('batch_denied','tick_denied','external_stage_denied')),'active wall single writer')
                writers_checked=True
            if count!=last_count:last_progress=time.monotonic();last_count=count
            if capture.snapshot()['errors']:
                raise RuntimeError('shadow observer/recording error; ending finite trial')
            if status['latched']:raise RuntimeError('server latch '+status.get('latched_reason',status['reason']))
            if time.monotonic()-last_progress>.7:
                raise RuntimeError('no eligible physical tick: '+status.get('wall_wait',''))
            wait_ns=5_000_000
            if paired and a.continuous_stop:
                wait_ns=min(wait_ns,max(0,paired.next_export_ns-time.monotonic_ns()))
            if wait_ns:
                time.sleep(wait_ns/1e9)
        else:raise RuntimeError('finite diagnostic execution horizon exhausted')
        report.update(status='EXECUTED_REQUIRES_AUDIT',normal=int(status['wall_normal_intervals']),
            protected=int(status['wall_protected_intervals']),settlements=count,final_server=status)
    except Exception:report['error']=traceback.format_exc()
    finally:
        gc_window.finish()
        if process:
            try:
                if process.poll() is None:
                    process.stdin.write('STOP\n');process.stdin.flush()
                process.stdin.close();report['native_exit']=process.wait(timeout=30 if a.endurance_seconds else 5)
            except Exception:
                process.kill();process.wait();report['native_forced_stop']=True
            report['native_stopped_ns'] = time.monotonic_ns()
            stderr.close()
        if capture:
            try:capture.stop()
            except Exception:report['camera_cleanup_error']=traceback.format_exc()
        if 'gpu_irq_before_start' in report:
            report['gpu_irq_after_stop'] = sample_gpu_irq()
        if paired:
            try:paired.stop()
            except Exception:report['paired_cleanup_error']=traceback.format_exc()
        if bound:
            try:
                final=rpc('describe');count=int(final['wall_frames']);report['completed_physics']=count
                try:
                    references = [e['response']['visual_reference'] for e in events
                                  if e['op'] == 'receipt_wheels' and 'visual_reference' in e['response']]
                    for index, ref in enumerate(references):
                        require(ref['index'] == str(index), 'contiguous original visual references')
                        reply = rpc('wall_visual_record', index=ref['index'])
                        require(reply['ok'] and reply['record']['reference'] == ref, 'original visual record identity')
                except Exception:
                    report['visual_readback_error'] = traceback.format_exc()
                if a.profile_owner_gc:
                    gc=rpc('wall_gc_trace');require(gc['ok'],'complete bounded GC history')
                    (a.output/'owner-gc.json').write_text(json.dumps(gc['gc_profile'],indent=2)+'\n')
                ingress=[]
                for index in range(int(final.get('wall_ingress_count','0'))):
                    reply=rpc('wall_ingress',index=str(index));require(reply['ok'],'complete CAN ingress history')
                    ingress.append(reply)
                (a.output/'ingress.json').write_text(json.dumps(ingress,indent=2)+'\n')
                previous=binding['physics']
                for index in range(count):
                    reply=rpc('wall_trace',index=str(index));require(reply['ok'],'complete receipt history')
                    receipt=reply['receipt'];raw=rpc('solver_trace',ticket=receipt['ticket'])
                    require(raw['ok'],'complete solver history')
                    row={'index':index,'frame':int(receipt['frame'])-1,'physics':previous,
                        'receipt':receipt,'raw_solver':raw,'settlement':reply.get('settlement')}
                    if a.profile_state_path:
                        require('state_path' in reply,'complete diagnostic path history')
                        row['state_path']=reply['state_path']
                    if trace_stream:
                        trace_stream.write(json.dumps(row,separators=(',',':'))+'\n');streamed_rows+=1
                    else:rows.append(row)
                    previous=receipt['physics']
                before=rpc('describe')['frame'];paused=rpc('pause');time.sleep(.05);after=rpc('describe')
                report['pause']={'stable':before==after['frame'],'clear':after['physics']['inputs_zero'],'latched':paused['latched']}
                report['reset']=rpc('reset');report['close']=rpc('close');bound=False;actor=None
            except Exception:report['cleanup_error']=traceback.format_exc()
        if capture:
            try:capture.destroy(ownership_released=not bound)
            except Exception:report['camera_cleanup_error']=traceback.format_exc()
            (a.output/'sensors.json').write_text(json.dumps(capture.snapshot(),indent=2)+'\n')
        if any(report.get(k) for k in ('cleanup_error','camera_cleanup_error','paired_cleanup_error','native_forced_stop','visual_readback_error')) or capture.snapshot()['cleanup_errors']:
            report['status']='FAIL'
        if world and original and not bound:
            if actor:actor.destroy()
            for extra in reversed(extras):
                if not extra.destroy():report['status']='FAIL';report['extra_actor_cleanup_error']=extra.id
            world.apply_settings(original)
        report['receipts']=streamed_rows if trace_stream else sum('receipt' in r for r in rows)
        (a.output/'native-waits.json').write_text(json.dumps(waits,indent=2)+'\n')
        if trace_stream:trace_stream.close()
        else:(a.output/'trace.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in rows))
        for index, wire in original_visual_responses.items():
            events[index]['response'] = json.loads(wire)
        (a.output/'events.json').write_text(json.dumps(events,indent=2)+'\n')
        (a.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    return 0 if report['status']=='EXECUTED_REQUIRES_AUDIT' else 1
if __name__=='__main__':raise SystemExit(main())
