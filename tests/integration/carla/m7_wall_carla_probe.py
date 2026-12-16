#!/usr/bin/env python3
"""Explicit dual-clock CARLA experiment. A failed attempt is never driving acceptance."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import tempfile
import time
import traceback
import carla
from m7_1p_bridge import require
from m7_sensor_capture import Capture


class ArrayFile:
    """Append a JSON array without retaining a trial's observations in RAM."""
    def __init__(self,path):
        self.file=path.open('x')
        self.file.write('[')
        self.count=0

    def append(self,row):
        if self.count:self.file.write(',\n')
        json.dump(row,self.file,separators=(',',':'))
        self.count+=1

    def close(self):
        self.file.write(']\n')
        self.file.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--wall-route-profile',type=Path)
    p.add_argument('--wall-live-view',action='store_true')
    p.add_argument('--m12-absolute-grid',action='store_true')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--native',type=Path,required=True)
    p.add_argument('--model',type=Path,required=True)
    p.add_argument('--scenario',type=Path,required=True)
    p.add_argument('--ticks',type=int,default=400)
    p.add_argument('--fault',choices=('none','wall-gap','protection','observer-loss'),default='none')
    p.add_argument('--cameras',action='store_true')
    p.add_argument('--warmup-ticks',type=int,choices=(0,150),default=0)
    p.add_argument('--step-ms',type=int,choices=(5,10),default=10)
    p.add_argument('--hv-dependency-ms',type=int,choices=(30,50),default=30)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False)
    remote_hv50 = os.environ.get("STRATADRIVE_M12_HV_PROFILE") == "m12-wall10-hv50-v1"
    if remote_hv50 and not (a.step_ms == 10 and a.hv_dependency_ms == 50 and
                            os.environ.get("STRATADRIVE_M12_ROUTE") in ("straight", "curve") and
                            os.environ.get("STRATADRIVE_TARGET_MPS") == "0.5" and
                            os.environ.get("STRATADRIVE_BOUNDED_CLOCK") == "1"):
        p.error("invalid M12 wall10 HV qualification scope")
    if a.hv_dependency_ms==50 and not remote_hv50 and (a.step_ms!=5 or a.cameras):p.error('HV50 requires noncamera wall5 profile')
    report={'status':'FAIL','scope':'dual-clock experiment; acceptance requires separate audit','fault':a.fault,'model_step_ns':a.step_ms*1000000}
    report['hv_dependency_ns']=a.hv_dependency_ms*1000000
    streaming=bool(os.environ.get('STRATADRIVE_M12_EVIDENCE_DIR'))
    trace_file=(a.output/'trace.jsonl').open('x') if streaming else None
    captured=0
    rows=[];events=ArrayFile(a.output/'events.json') if streaming else []
    waits=ArrayFile(a.output/'native-waits.json') if streaming else []
    process=actor=world=original=None;bound=False;session=run=None
    signal_directory = None
    shadow_config=os.environ.get('STRATADRIVE_M12_SHADOW_CONFIG')
    if shadow_config:
        from m12_wall_shadow import WallShadow
        require(a.cameras and not a.wall_live_view, 'rendered shadow profile')
        capture=WallShadow(a.output, json.loads(Path(shadow_config).read_bytes()))
    else:
        capture=Capture(a.output,live_view=a.wall_live_view) if a.cameras else None
    c=carla.Client('127.0.0.1',2200);c.set_timeout(10)
    def rpc(op,**kw):
        request=dict(op=op,**kw,owner_key=os.environ['STRATADRIVE_M7_OWNER_KEY'])
        if op not in ('bind','describe'):request.update(session=session,run=run)
        value=json.loads(c.m7_nodrive(json.dumps(request)))
        events.append({'op':op,'wall_ns':time.monotonic_ns(),'response':
                       {'ok':value.get('ok'),'lookup':kw} if streaming and op in ('wall_ingress','wall_trace','solver_trace') else value})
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
        from m8_route_contract import wall_route
        route=wall_route(a.wall_route_profile) if a.wall_route_profile else None
        world=c.get_world()
        require(world.get_map().name.endswith('/'+(route['map'] if route else 'Town03_Opt')),'map')
        require(not list(world.get_actors().filter('vehicle.*')),'dedicated world')
        original=world.get_settings();settings=world.get_settings()
        settings.synchronous_mode=True;settings.fixed_delta_seconds=a.step_ms/1000
        # On the pinned UE4 CARLA server this episode bit disables the game
        # viewport draw. Each RGB/depth actor still owns its SceneCapture2D.
        skip_viewport=bool(shadow_config) and os.environ.get('STRATADRIVE_M12_SKIP_SPECTATOR_DRAW')=='1'
        settings.no_rendering_mode=not a.cameras or skip_viewport
        settings.substepping=True;settings.max_substep_delta_time=.01;settings.max_substeps=10
        world.apply_settings(settings);world.tick()
        if skip_viewport:
            require(world.get_settings().no_rendering_mode,'offscreen viewport readback')
            report['spectator_draw_skipped']=True
        bp=world.get_blueprint_library().find('vehicle.lincoln.mkz_2020');bp.set_attribute('role_name','m7_wall_actual')
        spawn=world.get_map().get_spawn_points()[0]
        if route:
            require(hashlib.sha256(world.get_map().to_opendrive().encode()).hexdigest()==route['xodr_sha256'],'frozen M8 OpenDRIVE')
            first=route['points'][0]
            spawn=carla.Transform(carla.Location(x=first['x'],y=first['y'],z=first['z']+.3),
                                  carla.Rotation(yaw=first['yaw'],pitch=first['pitch']))
            shift=spawn.transform(carla.Location(x=route['rear_axle_actor_m'][0],y=route['rear_axle_actor_m'][1],z=0))
            spawn.location.x+=first['x']-shift.x
            spawn.location.y+=first['y']-shift.y
            report['route']={k:route[k] for k in ('map','xodr_sha256','original_sha256','start_index')}
        if os.environ.get('STRATADRIVE_M13_PREPARE_ROUTE_CAMERAS')=='1':
            require(shadow_config and route and a.m12_absolute_grid and a.warmup_ticks,
                    'route camera preparation requires the wall shadow fixture')
            from m12_wall_shadow import prepare_route_cameras
            world.set_weather(carla.WeatherParameters.ClearNoon)
            report['prebind_route_cameras']=prepare_route_cameras(world,carla,route)
        actor=world.spawn_actor(bp,spawn);world.set_weather(carla.WeatherParameters.ClearNoon)
        if shadow_config:
            capture.attach(world,actor,carla,spawn,route)
        if a.wall_live_view:
            capture.attach(world,actor,carla)
            capture.viewer.root.title('StrataDrive M12 wall | CARLA')
        if a.warmup_ticks:
            # Passive pre-bind settling is a diagnostic, never native driving.
            # The NoDrive component does not supply stock VehicleControl state.
            warm=[]
            for _ in range(a.warmup_ticks):
                frame=world.tick();snapshot=world.get_snapshot();state=snapshot.find(actor.id)
                v=state.get_velocity();warm.append({'frame':frame,'time':snapshot.timestamp.elapsed_seconds,'velocity':[v.x,v.y,v.z]})
                if a.wall_live_view:
                    capture.show_live(snapshot.timestamp.elapsed_seconds,3.6*(v.x*v.x+v.y*v.y+v.z*v.z)**.5)
            if a.wall_live_view:report['prebind_live_frames']=capture.viewer.frames_shown
            report['pre_init_warmup']={'ticks':a.warmup_ticks,'control_writes':0,'native_session_started':False,'observations':warm}
        if capture and not a.wall_live_view and not shadow_config:
            capture.attach(world,actor,carla)
        binding=rpc('bind',actor=str(actor.id),application='1' if os.environ.get('STRATADRIVE_CARLA_PLANT')=='1' else '42',model_sha256=hashlib.sha256(a.model.read_bytes()).hexdigest())
        require(binding['ok'],'bind');bound=True;session=binding['session'];run=binding['run'];report['binding']=binding
        if a.m12_absolute_grid:require('wall_grid_skipped' in binding,'M12 absolute grid missing from server')
        if os.environ.get('STRATADRIVE_CARLA_PLANT')=='1':
            (a.output/'plant-request').touch(exist_ok=False)
            deadline=time.monotonic()+20
            while not (a.output/'plant-ready').is_file():
                require(time.monotonic()<deadline,'NX ECU discovery timeout')
                time.sleep(.02)
        model=int(binding['logical_begin_ns'])
        if (os.environ.get('STRATADRIVE_CARLA_PLANT') == '1' and
                os.environ.get('STRATADRIVE_M13_OPERATING') == '1'):
            # The bridge carries live IPC only. File writeback must not stall
            # the ordered proof or physical receipt on either side.
            signal_directory = tempfile.TemporaryDirectory(prefix='stratadrive-wall-', dir='/dev/shm')
            signal = Path(signal_directory.name) / 'wall-signal'
            report['wall_signal_storage'] = 'tmpfs'
        else:
            signal=(a.output/'wall-signal').resolve()
        stderr=(a.output/'native.stderr').open('w')
        channel=None
        options={}
        if os.environ.get('STRATADRIVE_M13_DIRECT_POSE')=='1':
            require(shadow_config and capture.config.get('live_planner') and capture.metric and
                    capture.metric.live_receipts and capture.metric.pose_timing is not None and
                    os.environ.get('STRATADRIVE_CARLA_PLANT')=='1' and
                    os.environ.get('STRATADRIVE_M13_WALL_ACTIVE') in ('classical','learned'),
                    'direct pose requires an Active Plant and timed live receipts')
            capture.metric.pose_socket,channel=socket.socketpair(type=socket.SOCK_SEQPACKET)
            options=dict(pass_fds=(channel.fileno(),),
                         env=dict(os.environ,STRATADRIVE_M13_POSE_FD=str(channel.fileno())))
            report['pose_source']='settled-plant-v1'
        try:
            process=subprocess.Popen(['chrt','-f','18',str(a.native.resolve()),str(signal),str((a.output/'native').resolve()),str(a.scenario.resolve()),str(a.step_ms),str(a.hv_dependency_ms)],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,text=True,**options)
        finally:
            if channel is not None:
                channel.close()
        # Bind before START so the Plant workers inherit a consistent mask.
        # The UE process and the forwarding tunnel have separate schedules.
        if 'STRATADRIVE_M13_PLANT_CPU' in os.environ:
            plant_cpu = int(os.environ['STRATADRIVE_M13_PLANT_CPU'])
            require(plant_cpu >= 0 and plant_cpu != int(os.getenv('STRATADRIVE_M13_TUNNEL_CPU', '-1')),
                    'invalid or shared Plant and tunnel CPU')
            os.sched_setaffinity(process.pid, {plant_cpu})
            require(os.sched_getaffinity(process.pid) == {plant_cpu}, 'Plant affinity was not applied')
            report['plant_cpu'] = plant_cpu
        started=native(f'START {actor.id} {model} {session} {binding["physics"]["generation"]} {run}');report['native_initial']=started
        require(rpc('wall_start',initial=str(started['initial']),signal_path=str(signal),limit=str(a.ticks))['ok'],'same host wall start')
        if shadow_config:
            capture.bind(session, run)
        report['wall_clock_contract']=('Host CLOCK_MONOTONIC acquisition, bounded NX CLOCK_MONOTONIC P05, separate CARLA model dt'
            if os.environ.get('STRATADRIVE_CARLA_PLANT')=='1' else
            'host CLOCK_MONOTONIC acquisition; separate original CARLA model dt; no offset conversion')
        fault_sent=False;writers_checked=False;deadline=time.monotonic()+max(18, a.ticks*a.step_ms/1000+10)
        last_progress=time.monotonic();last_count=0
        # The remote native reader counts real settled CARLA receipts. During
        # headless operation it can observe progress without synchronous UE RPC
        # on the game thread. The final status and stall/latch checks stay live.
        observe_native=(a.m12_absolute_grid and a.step_ms==10 and (not capture or shadow_config) and
                        a.fault=='none' and os.environ.get('STRATADRIVE_CARLA_PLANT')=='1')
        close_after_hold = os.environ.get('STRATADRIVE_M13_END_AT_HOLD') == '1'
        if observe_native:rpc('wall_status')
        while time.monotonic()<deadline:
            r=native('GET');report['last_native']=r
            events.append({'op':'native_get','wall_ns':time.monotonic_ns(),'response':r})
            if observe_native:
                count=r['completed_physics']
                if count!=last_count:last_progress=time.monotonic();last_count=count
                if not r.get('terminal_end_frame') and count<a.ticks and time.monotonic()-last_progress<.6:
                    time.sleep(.05)
                    continue
            status=rpc('wall_status');count=int(status['wall_frames'])
            if a.wall_live_view and count!=last_count:
                snapshot=world.get_snapshot()
                velocity=snapshot.find(actor.id).get_velocity()
                capture.show_live(snapshot.timestamp.elapsed_seconds,3.6*(velocity.x**2+velocity.y**2+velocity.z**2)**.5)
                report['live_frames_shown']=capture.viewer.frames_shown
            if count!=last_count:last_progress=time.monotonic();last_count=count
            if close_after_hold and r.get('terminal_end_frame') and not status['awaiting_ev_settlement']:
                require(int(status['frame'])==r['terminal_end_frame'] and count==r['completed_physics'],
                        'matching sealed final physical frame')
                report['operating_terminal_frame']=r['terminal_end_frame']
                break
            if count>=a.ticks and not status['awaiting_ev_settlement']:
                require(not close_after_hold, 'operating terminal hold did not complete within its maximum horizon')
                break
            if a.step_ms==5 and int(status.get('wall_normal_intervals','0'))>=10 and not writers_checked:
                foreign=carla.Client('127.0.0.1',2200);foreign.set_timeout(10)
                checks={'begin_ns':time.monotonic_ns(),'normal_before':int(status['wall_normal_intervals'])}
                blocked=foreign.apply_batch_sync([carla.command.ApplyVehicleControl(actor.id,carla.VehicleControl(throttle=1))],False)
                checks['batch_denied']=len(blocked)==1 and blocked[0].has_error() and 'M7 exclusive zero-probe owner' in blocked[0].error
                caught=None
                try:foreign.get_world().tick()
                except RuntimeError as error:caught=str(error)
                checks['tick_error']=caught
                checks['tick_denied']=caught is not None and 'M7 exclusive zero-probe owner' in caught
                stage=rpc('stage_native')
                checks['external_stage_denied']=not stage['ok'] and stage['reason']=='wall_single_tick_owner'
                checks['end_ns']=time.monotonic_ns();report['writer_checks']=checks
                require(all(checks[k] for k in ('batch_denied','tick_denied','external_stage_denied')),'active wall single writer')
                writers_checked=True
            if a.fault=='observer-loss' and not fault_sent:
                marker=a.output.parent/'cut-ns'
                if marker.is_file() and marker.read_text().strip().isdigit():
                    report['fault_request']={'wall_ns':int(marker.read_text()),'completed_frames':count,'kind':a.fault}
                    fault_sent=True
            if int(status.get('wall_normal_intervals','0'))>=50 and a.fault not in ('none','observer-loss') and not fault_sent:
                report['fault_request']={'wall_ns':time.monotonic_ns(),'completed_frames':count,'kind':a.fault}
                fault_sent=True
                if a.fault=='wall-gap':require(rpc('wall_gap')['ok'],'gap injection')
                elif a.fault=='protection':native('PROTECT')
                else:raise RuntimeError('this fault is not implemented for shared runtime')
            if capture and not shadow_config and capture.snapshot()['errors']:
                native('PROTECT');raise RuntimeError('camera missing; terminal protection selected')
            if status['latched']:raise RuntimeError('server latch '+status.get('latched_reason',status['reason']))
            if time.monotonic()-last_progress>.7:
                raise RuntimeError('no eligible physical tick: '+status.get('wall_wait',''))
            time.sleep(.005)
        else:raise RuntimeError('finite diagnostic execution horizon exhausted')
        report.update(status='EXECUTED_REQUIRES_AUDIT',normal=int(status['wall_normal_intervals']),
            protected=int(status['wall_protected_intervals']),settlements=count,final_server=status)
    except Exception:report['error']=traceback.format_exc()
    finally:
        if process:
            try:
                if process.poll() is None:
                    process.stdin.write('STOP\n');process.stdin.flush()
                process.stdin.close();report['native_exit']=process.wait(timeout=5)
            except Exception:
                process.kill();process.wait();report['native_forced_stop']=True
            stderr.close()
        shadow_stopped=False
        if bound:
            try:
                final=rpc('describe');count=int(final['wall_frames']);report['completed_physics']=count
                if a.m12_absolute_grid:report['skipped_wall_releases']=int(final['wall_grid_skipped'])
                terminal_camera = streaming and shadow_config and report.get('operating_terminal_frame')
                if terminal_camera:
                    require(rpc('wall_stream_finish', drain_terminal_camera=True)['ok'],
                            'sealed physics and terminal camera drain')
                if shadow_config:
                    # The socket peer can close once the last live sensor exposure drains.
                    # Exporting thousands of durable solver records can take minutes.
                    capture.finish(int(final['frame']))
                    shadow_stopped=True
                if streaming and not terminal_camera:require(rpc('wall_stream_finish')['ok'],'bounded engine evidence drain')
                ingress=ArrayFile(a.output/'ingress.json') if streaming else []
                ingress_count=int(final.get('wall_ingress_count','0'))
                sealed=report.get('operating_terminal_frame')
                durable=None
                if (streaming and os.environ.get('STRATADRIVE_M13_EXPORT_SPOOL')=='1' and
                        os.environ.get('STRATADRIVE_M12_STATE_PATH')!='1'):
                    if sealed and report.get('native_exit')==0:
                        durable=sealed
                        last=rpc('wall_trace',index=str(count-1))
                    elif (not sealed and a.m12_absolute_grid and count==a.ticks and
                          report.get('native_exit')==1 and int(final.get('wall_protected_intervals',0))>0):
                        # The bounded protection run remains a failed normal
                        # close. Confirm durability separately, after the drain.
                        from m13_spool_export import protected_export_frame
                        last=rpc('wall_trace',index=str(count-1))
                        durable=protected_export_frame(binding,final,count,last)
                if durable:
                    from m13_spool_export import export
                    require(last['ok'] and last['storage_committed'] and int(last['receipt']['frame'])==durable,
                            'engine confirmed durable final physical frame')
                    raw=rpc('solver_trace',ticket=last['receipt']['ticket'])
                    ingress_example=rpc('wall_ingress',index='0') if ingress_count else {}
                    require(raw['ok'] and (not ingress_count or ingress_example['ok']), 'sealed evidence format')
                    def append_trace(entry):
                        nonlocal captured
                        trace_file.write(json.dumps(entry,separators=(',',':'))+'\n')
                        captured+=1
                    export(Path(os.environ['STRATADRIVE_M12_EVIDENCE_DIR']),binding,count,ingress_count,
                           durable,raw,ingress_example,append_trace,ingress.append)
                    report['physical_export']='sealed-ordered-spool' if sealed else 'protected-ordered-spool'
                else:
                    for index in range(ingress_count):
                        reply=rpc('wall_ingress',index=str(index));require(reply['ok'],'complete CAN ingress history')
                        ingress.append(reply)
                    previous=binding['physics']
                    for index in range(count):
                        reply=rpc('wall_trace',index=str(index));require(reply['ok'],'complete receipt history')
                        receipt=reply['receipt'];raw=rpc('solver_trace',ticket=receipt['ticket'])
                        require(raw['ok'],'complete solver history')
                        entry={'index':index,'frame':int(receipt['frame'])-1,'physics':previous,
                            'receipt':receipt,'raw_solver':raw,'settlement':reply.get('settlement')}
                        if a.m12_absolute_grid:entry['storage_committed']=reply['storage_committed']
                        if a.m12_absolute_grid and os.environ.get('STRATADRIVE_M12_STATE_PATH')=='1':
                            require('state_path' in reply,'complete engine state path')
                            entry['state_path']=reply['state_path']
                            if os.environ.get('STRATADRIVE_M12_INTERFRAME')=='1':
                                phases=reply['state_path'].get('interframe',{})
                                require('carla_post_tick_done' in phases,'installed CARLA interframe probe')
                        if streaming:
                            trace_file.write(json.dumps(entry,separators=(',',':'))+'\n')
                            captured+=1
                        else:rows.append(entry)
                        previous=receipt['physics']
                if streaming:ingress.close()
                else:(a.output/'ingress.json').write_text(json.dumps(ingress,indent=2)+'\n')
                before=rpc('describe')['frame'];paused=rpc('pause');time.sleep(.05);after=rpc('describe')
                report['pause']={'stable':before==after['frame'],'clear':after['physics']['inputs_zero'],'latched':paused['latched']}
                report['reset']=rpc('reset');report['close']=rpc('close')
                require(report['reset']['ok'] and report['close']['ok'] and not report['close']['registry_actor_present'],'closed actor')
                bound=False;actor=None
            except Exception:report['cleanup_error']=traceback.format_exc()
        if capture:
            try:
                if not shadow_stopped:capture.stop()
                capture.destroy()
            except Exception:report['camera_cleanup_error']=traceback.format_exc()
            (a.output/'sensors.json').write_text(json.dumps(capture.snapshot(),indent=2)+'\n')
        if world and original and not bound:
            if actor:actor.destroy()
            world.apply_settings(original)
        if os.environ.get('STRATADRIVE_M12_ENGINE_CLOSE')=='1' and not bound and report.get('close',{}).get('ok'):
            try:
                report['engine_close']=rpc('wall_closed_exit')
                require(report['engine_close']['ok'],'engine close acknowledgement')
            except Exception:report['engine_close_error']=traceback.format_exc();report['status']='FAIL'
        if signal_directory is not None:
            signal_directory.cleanup()
        report['receipts']=captured if streaming else sum('receipt' in r for r in rows)
        if streaming:
            trace_file.close();events.close();waits.close()
        else:
            (a.output/'native-waits.json').write_text(json.dumps(waits,indent=2)+'\n')
            (a.output/'trace.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in rows))
            (a.output/'events.json').write_text(json.dumps(events,indent=2)+'\n')
        (a.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    return 0 if report['status']=='EXECUTED_REQUIRES_AUDIT' else 1
if __name__=='__main__':raise SystemExit(main())
