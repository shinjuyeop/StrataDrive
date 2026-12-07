"""Exercise ordinary CARLA world/actor lifetime with UE's own timed exit.

The supervising interpreter and the CARLA client are separate processes so
client completion and the actual engine wait status can both be recorded.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import time


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def client_session(args):
    import carla

    def record(event, **details):
        with (args.output / 'client.jsonl').open('a') as stream:
            print(json.dumps(dict(event=event, at_ns=time.monotonic_ns(), **details)), file=stream)

    client = carla.Client('127.0.0.1', 2200)
    client.set_timeout(2)
    deadline = time.monotonic() + 180
    while True:
        try:
            world = client.get_world()
            frame = world.get_snapshot().frame
            if frame:
                break
        except RuntimeError as error:
            record('world_wait', error=str(error))
        if time.monotonic() >= deadline:
            raise TimeoutError('world readiness')
        time.sleep(.2)
    map_name = world.get_map().name
    if map_name.rsplit('/', 1)[-1] != args.map:
        raise ValueError(f'unexpected world {map_name!r}')
    record('world_ready', frame=frame, episode=world.id, map=map_name)
    if args.actor:
        bp = world.get_blueprint_library().find('vehicle.lincoln.mkz_2020')
        actor = world.spawn_actor(bp, world.get_map().get_spawn_points()[0])
        try:
            record('spawn', actor=actor.id, blueprint=actor.type_id)
            initial = world.get_snapshot().frame
            actor.apply_control(carla.VehicleControl(throttle=.15))
            for _ in range(3):
                snap = world.wait_for_tick(3)
                if snap.frame <= initial or snap.find(actor.id) is None:
                    raise ValueError('actor physics snapshot missing')
                record('physics', frame=snap.frame, elapsed=snap.timestamp.elapsed_seconds)
                initial = snap.frame
        finally:
            if not actor.destroy():
                raise ValueError('actor destroy RPC failed')
            record('destroy_requested', actor=actor.id)
            removal_deadline = time.monotonic() + 3
            while time.monotonic() < removal_deadline:
                snapshot = world.wait_for_tick(1)
                if snapshot.find(actor.id) is None and world.get_actors().find(actor.id) is None:
                    record('destroy', actor=actor.id, frame=snapshot.frame)
                    break
            else:
                raise ValueError('actor still present in the world after destroy RPC')
    record('disconnect')

    if args.solver_native or args.wall_plant:
        carla_tests = Path(__file__).resolve().parents[2] / 'tests/integration/carla'
        probe = 'm7_1q_probe.py' if args.solver_native else 'm7_wall_carla_probe.py'
        model = carla_tests.parents[2] / 'tools/carla/m7_nodrive/virtual_ev_v1.json'
        command = [sys.executable, str(carla_tests/probe), '--native', str(args.solver_native or args.wall_plant),
                   '--model', str(model), '--output', str(args.output/'session'),
                   '--scenario', str(carla_tests/'scenarios/m7_integrated_v1.txt')]
        if args.solver_native:
            command.extend(('--solver-work', '--compact-work', '--ticks', '400'))
        else:
            command.extend(('--m12-absolute-grid', '--ticks', '800'))
        # Reuse the probes' own cleanup, receipt, and process checks.
        del world, client
        os.execv(sys.executable, command)


def stop_owned(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def supervise(args):
    source = Path(os.environ['CARLA_SOURCE'])
    engine = Path(os.environ['CARLA_ENGINE']) / 'Engine/Binaries/Linux/UE4Editor'
    project = source / 'Unreal/CarlaUE4'
    module = project / 'Plugins/Carla/Binaries/Linux/libUE4Editor-Carla.so'
    if subprocess.run(['pgrep', '-x', 'UE4Editor'], stdout=subprocess.DEVNULL).returncode != 1:
        raise RuntimeError('dedicated engine required')
    for port in (2200, 2201, 2202):
        with socket.socket() as guard:
            guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            guard.bind(('127.0.0.1', port))
    module_hash = digest(module)
    if module_hash != args.module_sha256:
        raise ValueError(f'installed module hash mismatch: {module_hash}')
    args.output.mkdir(parents=True, exist_ok=False)
    settings = args.output / 'CarlaSettings.ini'
    settings.write_text('[CARLA/Server]\nDisableRendering=True\n')
    server_args = [str(engine), str(project/'CarlaUE4.uproject'), '/Game/Carla/Maps/'+args.map,
                   '-game', '-FixedSeed', '-RenderOffScreen', '-nosound', '-unattended', '-nosplash',
                   '-carla-server', '-carla-rpc-port=2200', '-quality-level=Low',
                   '-carla-settings='+str(settings), '-nullrhi', '-norenderthread',
                   '-DisablePlugins=PythonScriptPlugin', f'-SECONDS={args.seconds}',
                   '-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False',
                   '-ini:Engine:[CrashReportClient]:bAgreeToCrashUpload=False,[CrashReportClient]:bImplicitSend=False',
                   '-abslog='+str(args.output/'unreal.log'), '-log', '-stdout', '-FullStdOutLogOutput']
    if args.early_zpass:
        server_args.append('-ini:Engine:[SystemSettings]:r.EarlyZPass=2')
    if args.solver_native or args.wall_plant:
        server_args.extend(('-StrataM7NativeProbe', '-StrataM7V1Substeps320',
                            '-StrataM7SolverWork', '-StrataM7CompactWork'))
    if args.wall_plant:
        server_args.extend(('-StrataM7WallNative', '-StrataM12AbsoluteGrid', '-StrataM7HeldSteerSleep'))
    source_git = subprocess.run(['git', '-C', str(source), 'rev-parse', 'HEAD'],
                                capture_output=True, text=True, check=True).stdout.strip()
    report = dict(map=args.map, actor=args.actor, startup_only=args.startup_only, source_commit=source_git,
                  module=str(module), module_sha256=module_hash, engine_sha256=digest(engine),
                  harness_sha256=digest(Path(__file__)), argv=server_args, forced_stop=False)
    child_args = [os.environ['CARLA_PY'], str(Path(__file__).resolve()), str(args.output),
                  '--client', '--map', args.map]
    if args.actor:
        child_args.append('--actor')
    for flag, binary in (('--solver-native', args.solver_native), ('--wall-plant', args.wall_plant)):
        if binary:
            child_args.extend((flag, str(binary)))
            report['native'] = dict(path=str(binary), sha256=digest(binary))
    env = dict(os.environ, STRATADRIVE_M7_OWNER_KEY=secrets.token_hex(32))
    if args.wall_plant:
        spool = args.output/'engine-spool'
        spool.mkdir()
        env['STRATADRIVE_M12_EVIDENCE_DIR'] = str(spool)
    for key in ('STRATADRIVE_CARLA_PLANT', 'STRATADRIVE_M12_ENGINE_CLOSE', 'STRATADRIVE_M12_WAL_FILE'):
        env.pop(key, None)
    samples = []
    with (args.output/'server.log').open('x') as log, (args.output/'client.log').open('x') as client_log:
        server = subprocess.Popen(server_args, stdout=log, stderr=subprocess.STDOUT,
                                  start_new_session=True, env=env)
        client = None
        try:
            deadline = time.monotonic() + 240 + args.seconds
            proc = Path('/proc') / str(server.pid)
            while server.poll() is None and time.monotonic() < deadline:
                if client is None and not args.startup_only:
                    try:
                        with socket.create_connection(('127.0.0.1', 2200), timeout=.2):
                            pass
                    except OSError:
                        pass
                    else:
                        client = subprocess.Popen(child_args, stdout=client_log, stderr=subprocess.STDOUT,
                                                  start_new_session=True, env=env)
                if client is not None and client.poll() is not None:
                    report.setdefault('client_exit_seen_ns', time.monotonic_ns())
                try:
                    status = (proc/'status').read_text().splitlines()
                    rss = next(int(line.split()[1]) for line in status if line.startswith('VmRSS:'))
                    threads = {}
                    for task in (proc/'task').iterdir():
                        try:
                            threads[task.name] = (task/'comm').read_text().strip()
                        except FileNotFoundError:
                            continue
                    samples.append(dict(at_ns=time.monotonic_ns(), rss_kib=rss, threads=threads))
                except (FileNotFoundError, StopIteration, ProcessLookupError):
                    pass
                time.sleep(.25)
            report['forced_stop'] = server.poll() is None
        finally:
            stop_owned(server)
            report['server_exit'] = server.returncode
            report['server_exit_seen_ns'] = time.monotonic_ns()
            if client:
                try:
                    client.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    stop_owned(client)
                report['client_exit'] = client.returncode
    lines = (args.output/'server.log').read_text(errors='replace').splitlines()
    report['plugins'] = sorted({s.split('Mounting plugin ', 1)[1] for s in lines if 'Mounting plugin ' in s})
    report['stack'] = list(dict.fromkeys(line for line in lines if
                                       line.startswith(('0x', 'Pure virtual function called', 'Signal ')) or
                                       'Unhandled Exception:' in line))
    report['rss_peak_kib'] = max((s['rss_kib'] for s in samples), default=None)
    (args.output/'resources.json').write_text(json.dumps(samples)+'\n')
    report['map_loaded'] = any(f'Took ' in line and f'LoadMap(/Game/Carla/Maps/{args.map})' in line
                               for line in lines)
    client_closed = report.get('client_exit') == 0 and 'client_exit_seen_ns' in report
    report['passed'] = (report['server_exit'] == 0 and report['map_loaded'] and
                        (args.startup_only or client_closed) and not report['forced_stop'] and
                        any('LogExit: Exiting.' in line for line in lines))
    (args.output/'result.json').write_text(json.dumps(report, indent=2)+'\n')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--map', choices=['Town03_Opt', 'Town04_Opt'], default='Town03_Opt')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--actor', action='store_true')
    mode.add_argument('--startup-only', action='store_true')
    mode.add_argument('--solver-native', type=lambda name: Path(name).resolve(strict=True))
    mode.add_argument('--wall-plant', type=lambda name: Path(name).resolve(strict=True))
    parser.add_argument('--module-sha256')
    parser.add_argument('--early-zpass', action='store_true',
                        help='use the final Low/NullRHI startup setting for this lifecycle trial')
    parser.add_argument('--seconds', type=int, default=15, choices=range(5, 61), metavar='5–60')
    parser.add_argument('--client', action='store_true', help=argparse.SUPPRESS)
    options = parser.parse_args()
    options.output = options.output.resolve()
    if (options.solver_native or options.wall_plant) and options.map != 'Town03_Opt':
        parser.error('the existing native probes require Town03_Opt')
    if options.client:
        client_session(options)
    else:
        if not options.module_sha256:
            parser.error('--module-sha256 is required')
        sys.exit(supervise(options))
