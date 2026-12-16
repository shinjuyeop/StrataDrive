#!/usr/bin/env python3
"""One fresh, owned, isolated NoDrive server. Never retries an ambiguous tick.

Caller supplies existing engine/source/venv/fixture; no downloads or builds.
Owner credential exists only in child environments, never in argv or evidence.
"""
import argparse
import fcntl
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import time
import traceback


# Explicit transitive inputs to the frozen Host client and its audit.
NATIVE_PROBE_SOURCES = (
    "m7_1q_probe.py",
    "m7_wall_carla_probe.py",
    "m13_spool_export.py",
    "audit_m7_1r_work.py",
    "audit_m7_1q_native.py",
    "m7_1p_bridge.py",
    "m7_1k_server_probe.py",
    "m7_sensor_capture.py",
    "m8_route_contract.py",
    "m8_reference_feasibility.py",
    "m8_stop_wire.py",
    "m11_localization.py",
    "m11_metric_camera.py",
)


class LoadingAbort(Exception):
    pass


class CollectionServer:
    """Private owner for sequential, independently reset collection worlds."""
    def __init__(self, startup_lock):
        self.startup_lock = startup_lock
        self.process = self.recipe = self.environment = self.runtime = self.episode = None

    def close(self):
        process = self.process
        self.process = self.recipe = self.runtime = self.environment = self.episode = None
        if process is None:
            return None
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
        return process.returncode


def freeze_route_dependencies(route, snapshot, report):
    """The bend is a suffix. Freeze the approach where the child loader expects it."""
    if route['schema'] != 'm14-bend40-v1':
        return
    source = Path(__file__).with_name('scenarios')/'m8_straight30_v1.json'
    dest = snapshot/'scenarios'/source.name
    dest.parent.mkdir()
    shutil.copy2(source, dest)
    report['executed_artifact_sha256'][str(dest)] = hashlib.sha256(dest.read_bytes()).hexdigest()
    report['native_source_snapshots'][str(source)] = str(dest)


def main(arguments=None, collection_server=None):
    from contextlib import ExitStack
    with ExitStack() as assets:
        return run(arguments, collection_server, assets)


def run(arguments, collection_server, assets):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--engine", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--python", type=Path, required=True)
    p.add_argument("--fixture", type=Path, required=True)
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--vehicle-substeps", type=int, choices=(0, 20, 40, 80, 160, 320, 640), default=20)
    p.add_argument("--settle-mode", choices=("fixed100", "sleep"), default="fixed100")
    p.add_argument("--zero", action="store_true")
    p.add_argument("--native-actual", type=Path)
    p.add_argument("--solver-work", action="store_true")
    p.add_argument("--compact-work", action="store_true")
    p.add_argument("--wall-live-view",action="store_true",help="show the wall10 chase RGB in a local window")
    p.add_argument("--m12-absolute-grid",action="store_true",help="skip missed releases on the independent wall clock")
    p.add_argument("--wall-native", action="store_true")
    p.add_argument("--wall-step-ms", type=int, choices=(5,10), default=10)
    p.add_argument("--wall-hv-dependency-ms", type=int, choices=(30,50), default=30)
    p.add_argument("--rpc-nodelay",type=Path)
    p.add_argument("--wall-server-priority",type=int,choices=(0,10),default=0)
    p.add_argument("--wall-warmup-ticks",type=int,choices=(0,150),default=0)
    p.add_argument("--wall-nullrhi","--nullrhi",action="store_true",help="diagnostic only; disables renderer and cannot validate cameras")
    p.add_argument("--wall-inline-render",action="store_true",help="experimental owned server render scheduling; budgets unchanged")
    p.add_argument("--scenario", type=Path)
    p.add_argument("--route-profile", type=Path)
    p.add_argument("--wall-route-profile",type=Path)
    p.add_argument("--propulsion-aware", action="store_true")
    p.add_argument("--route-startup-seconds","--startup-seconds",dest="route_startup_seconds",type=int,choices=(180,600,1200),default=180)
    p.add_argument("--cameras", action="store_true")
    p.add_argument("--m10-functional-camera", nargs=3, type=Path, metavar=("PROFILE", "MODEL", "MANIFEST"))
    p.add_argument("--record-video", action="store_true", help="save960x540 chase RGB frames for the fixed STOP30 nominal camera profile")
    p.add_argument("--live-view", action="store_true", help="show STOP30 chase camera in a local Tk window; requires DISPLAY and SDK tkinter")
    p.add_argument("--terminal-response", action="store_true")
    p.add_argument("--held-steer-sleep", action="store_true")
    p.add_argument("--abort-on-port", action="store_true", help="Interrupt owned server before world readiness; no ego or ticks")
    p.add_argument("--shutdown-diagnostic", action="store_true", help="Owned loading-abort only: capture blocked shutdown stacks within original 30s budget")
    p.add_argument("--simulation-continuous", action="store_true")
    p.add_argument("--speed-loop", action="store_true", help="M8 V1 speed profile, simulation-time only")
    p.add_argument("--ticks", type=int, default=400)
    p.add_argument("--native-fault", choices=("none","credit","command","snapshot","work-missing","work-duplicate","ev-ack-missing","ev-ack-duplicate","ev-ack-energy","rgb-drop","protection","observer-loss","wall-gap","client-loss","native-stall","pose-stale"), default="none")
    p.add_argument("--response-fixture", type=Path)
    p.add_argument("--require-solver-wheel", action="store_true")
    p.add_argument("--native-wheel-bridge", type=Path)
    p.add_argument("--bridge-drop-snapshot", action="store_true")
    p.add_argument("--flag-check", choices=("ambiguous", "requires-v1", "disabled"),
                   help="Read-only describe rejection, without creating an ego")
    p.add_argument("--speed-terminal", choices=("none","normal-stop","input-loss","stop-protection"), default="none")
    p.add_argument('--diagnostic-fault',choices=('none','input-loss','stop-ack-loss','front-command-loss','braking-timeout','front-link-failure'))
    p.add_argument('--sampled-actual',action='store_true',help='explicit diagnostic simulation10ms Actual sample/hold; current command authority and original expiries')
    p.add_argument('--supervised-speed',help='opt-in state supervisor/governor, fixed road load minimum:maximum in N')
    p.add_argument('--supervised-recovery',action='store_true')
    from m11_localization import profile_args, configure
    from m11_metric_camera import metric_args, metric_config
    profile_args(p)
    metric_args(p)
    a = p.parse_args(arguments)
    metric = metric_config(a)
    if a.supervised_recovery and not (a.supervised_speed and a.speed_terminal=='none' and a.native_fault=='none' and a.ticks==6000):p.error('supervised recovery requires supervised speed, no terminal override and 6000 ticks')
    if a.supervised_speed:
        try:
            bounds=tuple(map(float,a.supervised_speed.split(':')))
            if len(bounds)!=2 or not all(map(math.isfinite,bounds)) or bounds[0]>bounds[1]:raise ValueError()
        except ValueError:p.error('supervised-speed requires finite ordered minimum:maximum newtons')
        if not (a.speed_loop and a.simulation_continuous and a.solver_work and a.speed_terminal in ('none','input-loss')):
            p.error('supervised-speed currently requires simulation speed loop, nominal or input-loss')
    if a.sampled_actual and not (a.diagnostic_fault is not None and a.solver_work and a.native_actual and not a.wall_native):
        p.error('sampled-actual requires functional diagnostic solver work')
    if (a.record_video or a.live_view) and not (a.cameras and a.native_actual and not a.wall_native and a.native_fault=="none"):
        p.error("video recording requires functional nominal native cameras")
    if a.speed_terminal!="none" and not (a.speed_loop and a.native_fault=="none"):p.error("speed terminal requires speed loop without another injected fault")
    from m8_route_contract import load_route
    route_definition=load_route(a.route_profile, collection=a.classical_collection,
              endurance=bool(a.classical and a.metric_camera and a.metric_camera[1].startswith('endurance-'))) if a.route_profile else None
    localization, route_definition = configure(a, route_definition)
    if a.diagnostic_fault is not None and not (route_definition and route_definition['schema']=='m8-normal-stop30-v1' and a.native_fault=='none' and a.speed_terminal=='none' and not a.wall_native):p.error('diagnostics require the frozen simulation STOP30 profile')
    if (a.record_video or a.live_view) and (not route_definition or route_definition['schema']!='m8-normal-stop30-v1'):
        p.error('video recording requires the fixed STOP30 profile')
    if route_definition and route_definition['schema']=='m8-normal-stop30-v1' and (a.propulsion_aware or a.native_fault!='none' or a.speed_terminal!='none'):p.error('stop30 frozen nominal scope')
    if a.propulsion_aware:
        if not route_definition or not route_definition["schema"].startswith("m8-reference-"):p.error("propulsion-aware mode requires reference route")
        from m8_reference_feasibility import require_feasible_route
        try:require_feasible_route(route_definition)
        except ValueError as e:p.error(str(e))
    if a.route_profile and not (a.simulation_continuous and not a.speed_loop and not a.scenario and a.ticks==route_definition["ticks"] and a.native_fault in ("none","snapshot","work-missing","pose-stale")):
        p.error("route requires its frozen tick count and simulation profile")
    if a.route_startup_seconds!=180 and not (a.route_profile or a.speed_loop or a.wall_native):
        p.error("extended startup requires a route, speed or wall-native simulation profile")
    distributed = os.environ.get("STRATADRIVE_M12_BRIDGE") and a.classical
    if a.route_startup_seconds==1200 and not (a.classical_collection or distributed):
        p.error("1200s startup requires registered collection or distributed planning simulation")
    if a.native_fault=="pose-stale" and not a.route_profile:p.error("pose fault requires route")
    if a.speed_loop and not (a.simulation_continuous and not a.scenario and a.ticks==(900 if a.m10_functional_camera else 6000 if a.supervised_recovery else 4000) and a.native_fault in ("none","snapshot","work-missing")):
        p.error("speed loop requires 4000-tick functional simulation profile without fixed requests")
    if a.simulation_continuous and not (a.native_actual and a.solver_work and (a.scenario or a.speed_loop or a.route_profile) and
                                       not a.wall_native and not a.compact_work and (a.native_fault=="none" or a.speed_loop or a.route_profile) and 150<=a.ticks<=(route_definition["ticks"] if route_definition else 6000)):
        p.error("continuous simulation requires explicit functional native/work/scenario; bounded frozen horizon")
    if a.m10_functional_camera and not (
        a.cameras and a.simulation_continuous and a.solver_work and a.speed_loop and
        a.speed_terminal=="none" and a.native_fault=="none" and not a.supervised_speed and a.ticks==900
    ):
        p.error("M10 functional camera requires the bounded nominal native speed profile")
    if a.wall_live_view and not (a.m12_absolute_grid and a.cameras and a.wall_step_ms==10):p.error("wall Live View requires the M12 10ms camera fixture")
    if a.m12_absolute_grid and not a.wall_native:p.error("the M12 release grid requires wall-native")
    if a.wall_native and not (a.native_actual and a.solver_work and a.compact_work and a.scenario):
        p.error("wall native requires explicit native/work/compact/scenario")
    if a.wall_native and a.native_fault not in ('none','wall-gap','protection','observer-loss'):
        p.error("this fault is not implemented for the experimental wall runtime")
    if a.wall_nullrhi and (not (a.wall_native or localization) or a.cameras):
        p.error("null RHI requires a non-camera wall-native or localization run")
    if a.wall_inline_render and not a.wall_native:p.error("inline render is a wall-only experiment")
    if a.wall_step_ms==5 and (not a.wall_native or a.cameras):p.error("5ms profile requires noncamera wall native")
    if a.native_fault=="observer-loss" and not (a.wall_native and a.m12_absolute_grid and os.environ.get("STRATADRIVE_M12_LINK_GUARD")):
        p.error("observer-loss requires the dedicated M12 guard fixture")
    remote_hv50 = os.environ.get("STRATADRIVE_M12_HV_PROFILE") == "m12-wall10-hv50-v1"
    if remote_hv50 and not (a.wall_step_ms == 10 and a.wall_hv_dependency_ms == 50 and
                            os.environ.get("STRATADRIVE_M12_ROUTE") in ("straight", "curve") and
                            os.environ.get("STRATADRIVE_TARGET_MPS") == "0.5" and
                            os.environ.get("STRATADRIVE_BOUNDED_CLOCK") == "1"):
        p.error("invalid M12 wall10 HV qualification scope")
    if a.wall_hv_dependency_ms==50 and not remote_hv50 and (not a.wall_native or a.wall_step_ms!=5 or a.cameras):p.error("HV50 requires noncamera wall5 profile")
    if a.compact_work and (not a.native_actual or not a.solver_work or a.native_fault=="client-loss"):
        p.error("compact work requires native solver work and surviving probe")
    if a.held_steer_sleep and not (a.native_actual and a.solver_work):
        p.error("held steering sleep requires native solver work")
    if a.terminal_response and (not a.solver_work or a.native_fault!="wall-gap"):
        p.error("terminal response requires solver-work wall-gap")
    if a.shutdown_diagnostic and not (a.abort_on_port or a.native_fault=="client-loss"):
        p.error("shutdown diagnostic is limited to loading-abort/client-loss")
    if a.cameras and not a.native_actual:
        p.error("camera integration requires native Actual")
    if a.scenario and not a.solver_work:
        p.error("scenario requires native solver work")
    if a.solver_work and not a.native_actual:
        p.error("solver work requires native Actual")
    if a.native_actual and (a.zero or a.response_fixture or a.native_wheel_bridge or a.flag_check or a.vehicle_substeps != 320):
        p.error("native Actual requires exclusive vehicle320 profile")
    root = Path(__file__).resolve().parents[3]
    if a.wall_route_profile:
        from m8_route_contract import wall_route
        if not (a.m12_absolute_grid and os.environ.get("STRATADRIVE_CARLA_PLANT")=="1" and not a.route_profile):
            p.error("wall route requires the distributed CARLA wall profile")
        map_name=wall_route(a.wall_route_profile)["map"]
    else:map_name = route_definition["map"] if route_definition else "Town03_Opt"
    walker = {"f03-pedestrian": "-StrataM11WalkerFixture",
              "s01-20-crossing": "-StrataM14CrossingFixture"}.get(a.metric_camera[1]) if a.classical else None
    lead = None
    if metric and metric[4] and metric[4].get("target", {}).get("deceleration"):
        lead = "-StrataM14LeadFixture" if metric[1] in ("s01-20-braking", "s01-40-braking", "flat-60-braking") else "-StrataM13LeadFixture"
    recipe = (a.engine,a.source,a.rpc_port,map_name,walker,lead,a.vehicle_substeps)
    previous_episode = None
    if collection_server:
        if not a.classical_collection or a.wall_native or a.learned_shadow or a.learned_control:
            p.error('owned world reuse is limited to registered Classical collection')
        if collection_server.process:
            if collection_server.recipe != recipe or collection_server.process.poll() is not None:
                if collection_server.close()!=130:
                    raise RuntimeError("owned collection server exit")
            else:
                previous_episode = collection_server.episode
    # Refuse another process's ports before any server mutation.
    if previous_episode is None:
        guards = []
        try:
            for port in range(a.rpc_port,a.rpc_port+3):
                sock = socket.socket()
                guards.append(sock)
                # A previous owned server may leave TCP TIME_WAIT behind.
                # A live listener still makes this bind fail.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", port))
                sock.listen(1)
        finally:
            for sock in guards:
                sock.close()
    if a.output.exists():
        raise FileExistsError(a.output)
    a.runtime.mkdir(parents=True, exist_ok=False)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    settings = a.runtime/"CarlaSettings.ini"
    settings.write_text("[CARLA/Server]\nDisableRendering=True\n")
    argv = [str(a.engine/"Engine/Binaries/Linux/UE4Editor"),
            str(a.source/"Unreal/CarlaUE4/CarlaUE4.uproject"), "/Game/Carla/Maps/"+map_name,
            "-game", "-FixedSeed", "-RenderOffScreen", "-nosound", "-unattended", "-nosplash", "-carla-server",
            "-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False",
            "-ini:Engine:[CrashReportClient]:bAgreeToCrashUpload=False,[CrashReportClient]:bImplicitSend=False",
            # Under -nullrhi, World->Scene is FNULLSceneInterface, not FScene.
            # Pre-setting r.EarlyZPass=2 prevents CARLA's Low-quality startup
            # command from triggering UE4.26 RendererScene.cpp:708 unchecked
            # (FScene*) cast heap corruption while preserving Low tick timing.
            f"-carla-rpc-port={a.rpc_port}", "-quality-level=Low", "-carla-settings="+str(settings),
            *(("-ini:Engine:[SystemSettings]:r.EarlyZPass=2",) if a.wall_nullrhi else ()),
            "-StrataM7NativeProbe" if a.native_actual else ("-StrataM7ZeroProbe" if a.zero else "-StrataM7V1Probe")]
    if map_name == "OpenDriveMap":
        argv.extend(["-StrataM14RoadDepth",
                     "-ini:Game:[/Script/Carla.CarlaSettings]:LowStaticMeshMaxDrawDistance=18000.0"])
    if a.classical_collection or a.learned_shadow or a.learned_control:
        argv.append("-abslog="+str(a.runtime/"unreal.log"))
    if a.vehicle_substeps and not a.zero:
        argv.append(f"-StrataM7V1Substeps{a.vehicle_substeps}")
    if a.m12_absolute_grid and os.environ.get("STRATADRIVE_M12_SUPPLY_TIMING") == "1":
        argv.append("-StrataM12SupplyTiming")
    if a.m12_absolute_grid and os.environ.get("STRATADRIVE_M12_GATE_TRACE") == "1":
        argv.append("-StrataM12GateTrace")
    if a.m12_absolute_grid and os.environ.get("STRATADRIVE_M12_COMPACT_WALL_RECEIPT") == "1":
        argv.append("-StrataM12CompactWallReceipt")
    if a.m12_absolute_grid and os.environ.get("STRATADRIVE_M12_STATE_PATH") == "1":
        argv.append(f"-StrataM12StatePathFrames={a.ticks}")
        if os.environ.get("STRATADRIVE_M12_INTERFRAME") == "1":
            argv.append("-StrataM12InterFrame")
    if a.cameras:
        argv.append("-StrataM7SensorFrame5")
        readback=os.environ.get("STRATADRIVE_M12_CAMERA_READBACK")
        if readback and a.m12_absolute_grid and os.environ.get("STRATADRIVE_M12_SHADOW_CONFIG"):
            if readback not in ("blocking","deferred"):
                raise ValueError("unknown wall camera readback")
            argv.append("-StrataM12CameraReadback")
            if readback=="deferred":
                argv.append("-StrataM12DeferredReadback")
        if a.wall_native and os.environ.get("STRATADRIVE_M12_SHADOW_CONFIG") and os.environ.get("STRATADRIVE_M12_SMALL_VIEWPORT") == "1":
            # Only the offscreen spectator window changes. Sensor render targets keep their calibration.
            argv.extend(["-windowed", "-ResX=320", "-ResY=180"])
        if (a.wall_native and os.environ.get("STRATADRIVE_M12_SHADOW_CONFIG") and
                os.environ.get("STRATADRIVE_M12_SHADOW_GROW_TARGETS","1")=="1"):
            argv.extend(["-ini:Engine:[SystemSettings]:r.SceneRenderTargetResizeMethod=2",
                         "-ini:Engine:[SystemSettings]:r.SceneRenderTargetResizeMethodForceOverride=1"])
    if a.solver_work:
        argv.append("-StrataM7SolverWork")
    if walker:
        argv.append(walker)
    if lead:
        argv.append(lead)
    if a.compact_work:
        argv.append("-StrataM7CompactWork")
    if a.m12_absolute_grid:
        argv.append("-StrataM12AbsoluteGrid")
        if os.environ.get("STRATADRIVE_M12_REFERENCE_SOLVER_MEANS") == "1":
            argv.append("-StrataM12ReferenceSolverMeans")
        if os.environ.get("STRATADRIVE_M12_ENGINE_CLOSE")=="1":
            # The ECU fixture uses an external CARLA client. The embedded
            # editor interpreter otherwise creates an unrelated graph/type
            # purge in the process exit callback after the world is closed.
            argv.append("-DisablePlugins=PythonScriptPlugin")
            if os.environ.get("STRATADRIVE_M12_ANSI_ALLOCATOR")=="1":
                argv.append("-ansimalloc")
        if a.wall_server_priority:
            argv.append("-StrataM10IdleWait")
    if a.wall_native:
        argv.append("-StrataM7WallNative")
    if a.diagnostic_fault=="braking-timeout":argv.append("-StrataM9ExternalLoad")
    if a.sampled_actual:argv.append("-StrataM9SampledActual")
    if a.wall_step_ms==5:argv.append("-StrataM7Wall5ms")
    if a.wall_nullrhi:
        argv.append("-nullrhi")
    if a.wall_inline_render:argv.append("-norenderthread")
    if a.held_steer_sleep:
        argv.append("-StrataM7HeldSteerSleep")
    if a.flag_check == "ambiguous":
        argv.append("-StrataM7V1Substeps40" if a.vehicle_substeps == 20 else "-StrataM7V1Substeps20")
    elif a.flag_check == "requires-v1":
        argv = [v for v in argv if v not in ("-StrataM7V1Probe", "-StrataM7ZeroProbe")]
    elif a.flag_check == "disabled":
        argv = [v for v in argv if not v.startswith("-StrataM7")]
    argv += ["-log", "-stdout", "-FullStdOutLogOutput"]
    env = (collection_server.environment if previous_episode is not None else
           dict(os.environ, STRATADRIVE_M7_OWNER_KEY=secrets.token_hex(32)))
    if a.m12_absolute_grid and env.get("STRATADRIVE_M12_ENGINE_CLOSE")=="1":
        release=(a.runtime/"closed-session.release").resolve()
        if release.exists():raise RuntimeError("closed session marker already exists")
        env["STRATADRIVE_M12_CLOSE_GATE"]=str(release)
    frame_sync_probe = os.environ.get("STRATADRIVE_M12_FRAME_SYNC_PROBE")
    preload = a.rpc_nodelay
    server_env = env
    if frame_sync_probe:
        if not a.m12_absolute_grid or previous_episode is not None or preload:
            raise RuntimeError("frame sync timing requires a fresh M12 wall engine")
        preload = Path(frame_sync_probe)
        server_env = dict(env, STRATADRIVE_M12_FRAME_SYNC_LOG=str((a.runtime/"frame-sync.bin").resolve()))
    if preload:
        if not preload.is_file():raise FileNotFoundError(preload)
        if env.get("LD_PRELOAD"):raise RuntimeError("refuse to replace existing LD_PRELOAD")
        server_env["LD_PRELOAD"]=str(preload.resolve())
    report = dict(status="FAIL", argv=argv, started_utc=datetime.now(timezone.utc).isoformat(),
                  startup_budget_seconds=a.route_startup_seconds, normal_driving_enabled=False, owner_key="ephemeral child environment; value never recorded")
    def sha(path):
        digest = hashlib.sha256()
        with path.open("rb") as file:
            for block in iter(lambda: file.read(1024*1024), b""):
                digest.update(block)
        return digest.hexdigest()
    report["executed_artifact_sha256"] = {
        str(path): sha(path) for path in (
            Path(__file__), Path(__file__).with_name("m7_1m_effort.py"), a.fixture,
            a.engine/"Engine/Plugins/Runtime/PhysXVehicles/Binaries/Linux/libUE4Editor-PhysXVehicles.so",
            a.source/"Unreal/CarlaUE4/Plugins/Carla/Binaries/Linux/libUE4Editor-Carla.so",
            a.source/"Unreal/CarlaUE4/Plugins/Carla/Binaries/Linux/libUE4Editor-M7Native.so")}
    if preload:
        report["executed_artifact_sha256"][str(preload.resolve())]=sha(preload)
    if a.native_actual:
        # Freeze exact child inputs before server startup; a subsequent IDE build
        # must not silently change the executable behind the recorded hash.
        snapshot = a.runtime/"probe"
        snapshot.mkdir()
        report["native_source_snapshots"] = {}
        sources = [Path(__file__).with_name(name) for name in NATIVE_PROBE_SOURCES]
        if a.wall_native and os.environ.get("STRATADRIVE_M12_SHADOW_CONFIG"):
            sources.extend((Path(__file__).with_name("m12_wall_shadow.py"),
                            Path(__file__).with_name("m12_metric_capture.py"),root/"profiles/m11-localization-v1.json",
                            root/"deploy/m12_1b_transport.py", root/"central/world_model/shadow_camera_input.py"))
        for path in (a.native_actual, *sources):
            dest = snapshot/path.name
            shutil.copy2(path, dest)
            report["executed_artifact_sha256"][str(dest)] = sha(dest)
            report["native_source_snapshots"][str(path)] = str(dest)
        if metric:
            profile = Path(a.metric_camera[0]).resolve(strict=True)
            destination = snapshot/profile.name
            shutil.copy2(profile,destination)
            report["executed_artifact_sha256"][str(destination)] = sha(destination)
            a.metric_camera = [str(destination), a.metric_camera[1],
                               *[str(Path(asset).resolve(strict=True)) for asset in a.metric_camera[2:]]]
        if a.m10_functional_camera:
            profile, model, manifest = (path.resolve(strict=True) for path in a.m10_functional_camera)
            camera_source = Path(__file__).with_name("m10_simulation_camera.py")
            for path in (profile, camera_source):
                dest = snapshot / path.name
                shutil.copy2(path, dest)
                report["executed_artifact_sha256"][str(dest)] = sha(dest)
            a.m10_functional_camera = (snapshot / profile.name, model, manifest)
        a.native_actual = snapshot/a.native_actual.name
        if a.classical:
            profile = a.classical.resolve(strict=True)
            destination = snapshot / profile.name
            shutil.copy2(profile, destination)
            report["executed_artifact_sha256"][str(destination)] = sha(destination)
            report["native_source_snapshots"][str(profile)] = str(destination)
            a.classical = destination
        if localization:
            profile = Path(a.localization[0])
            destination = snapshot / profile.name
            shutil.copy2(profile, destination)
            report["executed_artifact_sha256"][str(destination)] = sha(destination)
            report["native_source_snapshots"][str(profile)] = str(destination)
            a.localization[0] = str(snapshot / profile.name)
        if a.wall_route_profile:
            dest=snapshot/a.wall_route_profile.name
            shutil.copy2(a.wall_route_profile,dest)
            report["executed_artifact_sha256"][str(dest)]=sha(dest)
            a.wall_route_profile=dest
        if a.route_profile:
            freeze_route_dependencies(route_definition, snapshot, report)
            dest=snapshot/a.route_profile.name
            shutil.copy2(a.route_profile,dest)
            report["executed_artifact_sha256"][str(dest)]=sha(dest)
            a.route_profile=dest
        if a.scenario:
            dest=snapshot/a.scenario.name
            shutil.copy2(a.scenario,dest)
            report["executed_artifact_sha256"][str(dest)]=sha(dest)
            a.scenario=dest
    if a.response_fixture:
        report["executed_artifact_sha256"][str(a.response_fixture)] = sha(a.response_fixture)
    if a.native_wheel_bridge:
        for path in (a.native_wheel_bridge, Path(__file__).with_name("m7_1p_bridge.py")):
            report["executed_artifact_sha256"][str(path)] = sha(path)
    server = None
    shared_runtime = collection_server.runtime if previous_episode is not None else a.runtime
    debugger_parent = os.getpid()
    def allow_owned_debugger():
        # Linux PR_SET_PTRACER: authorize only this supervisor and its children,
        # only for this child process. Never change host Yama/ASLR settings.
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.prctl(0x59616d61,debugger_parent,0,0,0)!=0:
            raise OSError(ctypes.get_errno(),"PR_SET_PTRACER supervisor")
    started = time.monotonic()
    loading_slot = None
    if map_name == "OpenDriveMap":
        from m14_visibility_probe import map_asset
        if not (metric and metric[1] in ('flat-60', 'flat-60-dropout', 'flat-60-command-loss', 'flat-60-car', 'flat-60-braking') and not collection_server and
                route_definition['schema'] == 'm14-flat60-v1'):
            raise ValueError('isolated functional flat road only')
        directory = a.source.resolve()/'Unreal/CarlaUE4/Content/Carla/Maps/OpenDrive'
        assets.enter_context(map_asset(directory, True))
        import hashlib as digest
        if digest.sha256((directory/'OpenDriveMap.xodr').read_bytes()).hexdigest() != route_definition['xodr_sha256']:
            raise ValueError('changed flat road asset')
    try:
        if collection_server:
            loading_slot = collection_server.startup_lock.open('a')
            fcntl.flock(loading_slot.fileno(), fcntl.LOCK_EX)
            report['startup_queue_wall_seconds'] = time.monotonic()-started
        loading_started = time.monotonic()
        if previous_episode is not None:
            server = collection_server.process
            report["reused_world"] = dict(previous_episode=previous_episode, launch_runtime=str(shared_runtime))
            report["argv"] = server.args
        else:
            with (a.runtime/"server.log").open("w") as log:
                server = subprocess.Popen(argv, env=server_env, stdout=log, stderr=subprocess.STDOUT,
                                          start_new_session=True,preexec_fn=allow_owned_debugger if a.shutdown_diagnostic else None)
        report["pid"] = server.pid
        deadline = time.monotonic()+a.route_startup_seconds
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError("server exited before readiness")
            try:
                with socket.create_connection(("127.0.0.1", a.rpc_port), timeout=.5):
                    break
            except OSError:
                time.sleep(.5)
        else:
            raise TimeoutError("RPC port readiness timeout")
        if a.abort_on_port:
            code = """
import carla,json,sys
from pathlib import Path
c=carla.Client('127.0.0.1',{rpc_port});c.set_timeout(.2)
r={'status':'NOT_COVERED_ALREADY_READY','ticks':0,'ego_created':False}
try:
    r['snapshot_frame']=c.get_world().get_snapshot().frame
except RuntimeError as e:
    r.update(status='LOADING_ABORT_REQUESTED',error=str(e))
Path(sys.argv[1]).mkdir()
(Path(sys.argv[1])/'result.json').write_text(json.dumps(r,indent=2)+'\\n')
"""
            with (a.runtime/"client.log").open("w") as log:
                subprocess.run([str(a.python),"-c",code.replace("{rpc_port}",str(a.rpc_port)),str(a.output)],stdout=log,stderr=subprocess.STDOUT,timeout=5,check=True)
            report['abort_observation']=json.loads((a.output/'result.json').read_text())
            raise LoadingAbort()
        # A listening RPC port can precede the first usable episode snapshot
        # during cold map loading. Only read state here; never tick or mutate.
        # Share the explicit startup deadline, not the driving budgets.
        readiness = a.runtime/"readiness.json"
        ready_code = """
import carla,json,sys,time
from pathlib import Path
client=carla.Client('127.0.0.1',2200)
deadline=time.monotonic()+float(sys.argv[2])
report={'status':'FAIL','attempts':[]}
previous=int(sys.argv[3]) if len(sys.argv)>3 else None
try:
    if previous is not None:
        client.set_timeout(max(.001,deadline-time.monotonic()))
        reset=client.reload_world()
        if reset.id==previous:
            raise RuntimeError('world identity did not change at reload')
        report['reloaded_episode']=reset.id
    while time.monotonic()<deadline:
        client.set_timeout(min(2.,max(.001,deadline-time.monotonic())))
        try:
            world=client.get_world()
            snapshot=world.get_snapshot()
            if snapshot.frame>0 and (previous is None or world.id==report['reloaded_episode']):
                report.update(status='READY_READ_ONLY',episode=world.id,
                              frame=snapshot.frame,elapsed_seconds=snapshot.timestamp.elapsed_seconds)
                break
        except RuntimeError as error:
            report['attempts'].append(str(error))
        time.sleep(min(.2,max(0.,deadline-time.monotonic())))
finally:
    Path(sys.argv[1]).write_text(json.dumps(report,indent=2)+'\\n')
sys.exit(0 if report['status']=='READY_READ_ONLY' else 1)
"""
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError("world readiness deadline exhausted")
        with (a.runtime/"readiness.log").open("w") as log:
            ready_args=[str(a.python), "-c", ready_code.replace("2200",str(a.rpc_port)), str(readiness), str(remaining)]
            if previous_episode is not None:
                ready_args.append(str(previous_episode))
            ready = subprocess.run(ready_args, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=remaining+2)
        if readiness.exists():
            report["world_readiness"] = json.loads(readiness.read_text())
        if ready.returncode:
            raise RuntimeError("world snapshot not ready within startup deadline")
        report['startup_wall_seconds'] = time.monotonic()-loading_started
        if loading_slot:
            loading_slot.close()
            loading_slot = None
        if a.wall_server_priority:
            if not a.wall_native:raise RuntimeError("game thread priority is limited to the wall experiment")
            tid=server.pid
            before=os.sched_getscheduler(tid)
            before_priority=os.sched_getparam(tid).sched_priority
            name=Path(f"/proc/{tid}/task/{tid}/comm").read_text().strip()
            os.sched_setscheduler(tid,os.SCHED_FIFO,os.sched_param(a.wall_server_priority))
            report["game_thread_schedule"]={"tid":tid,"name":name,"before_policy":before,"before_priority":before_priority,
                "policy":os.sched_getscheduler(tid),"priority":os.sched_getparam(tid).sched_priority,
                "scope":"owned existing main thread only; child worker policies unchanged"}
        probe = "m7_1k_server_probe.py" if a.zero else "m7_1m_effort.py"
        cmd = [str(a.python), str(Path(__file__).with_name(probe)), "--fixture", str(a.fixture),
               "--output", str(a.output)]
        if a.zero:
            cmd += ["--expected-version", "294096e-dirty"]
        else:
            cmd += ["--model", str(root/"tools/carla/m7_nodrive/virtual_ev_v1.json"),
                    "--vehicle-substeps", str(a.vehicle_substeps), "--settle-mode", a.settle_mode]
            if a.response_fixture:
                cmd += ["--response-fixture", str(a.response_fixture)]
            if a.require_solver_wheel:
                cmd += ["--require-solver-wheel"]
            if a.native_wheel_bridge:
                cmd += ["--native-wheel-bridge", str(a.native_wheel_bridge)]
            if a.bridge_drop_snapshot:
                cmd += ["--bridge-drop-snapshot"]
        if a.wall_native:
            cmd = [str(a.python),str(a.runtime/"probe/m7_wall_carla_probe.py"),"--native",str(a.native_actual),
                   "--model",str(root/"tools/carla/m7_nodrive/virtual_ev_v1.json"),"--output",str(a.output),
                   "--scenario",str(a.scenario),"--ticks",str(a.ticks),"--fault",a.native_fault,"--warmup-ticks",str(a.wall_warmup_ticks),"--step-ms",str(a.wall_step_ms),"--hv-dependency-ms",str(a.wall_hv_dependency_ms)]
            if a.wall_route_profile:cmd += ["--wall-route-profile",str(a.wall_route_profile)]
            if a.wall_live_view:cmd += ["--wall-live-view"]
            if a.m12_absolute_grid:cmd += ["--m12-absolute-grid"]
            if a.cameras:cmd += ["--cameras"]
        elif a.native_actual:
            cmd = [str(a.python), str(a.runtime/"probe/m7_1q_probe.py"), "--native", str(a.native_actual),
                   "--model", str(root/"tools/carla/m7_nodrive/virtual_ev_v1.json"), "--output", str(a.output),
                   "--fault", a.native_fault,"--ticks",str(a.ticks)]
            if a.cameras:
                cmd += ["--cameras"]
            if a.record_video:
                cmd += ["--record-video"]
            if a.live_view:
                cmd += ["--live-view"]
            if a.scenario:
                cmd += ["--scenario",str(a.scenario)]
            if a.terminal_response:
                cmd += ["--terminal-response"]
            if a.solver_work:
                cmd += ["--solver-work"]
            if a.compact_work:
                cmd += ["--compact-work"]
        if metric:cmd += ["--metric-camera",*a.metric_camera]
        if a.classical:cmd += ["--classical",str(a.classical)]
        if a.classical_collection:cmd += ["--classical-collection"]
        if a.rpc_port!=2200:cmd += ["--rpc-port",str(a.rpc_port)]
        if a.learned_shadow or a.learned_control:
            manifest=(a.learned_control or a.learned_shadow).resolve()
            report['learned_manifest']=dict(path=str(manifest),
                sha256=sha(manifest) if manifest.is_file() else None,
                control=bool(a.learned_control),fault=a.learned_fault)
            cmd += ["--learned-control" if a.learned_control else "--learned-shadow",str(manifest)]
            if a.learned_fault!='none':cmd += ["--learned-fault",a.learned_fault]
        if a.classical_dropout:cmd += ["--classical-dropout"]
        if a.m10_functional_camera:cmd += ["--m10-functional-camera", *map(str, a.m10_functional_camera)]
        if a.simulation_continuous:cmd += ["--simulation-continuous"]
        if a.speed_loop:cmd += ["--speed-loop"]
        if a.supervised_speed:cmd += ["--supervised-speed",a.supervised_speed]
        if a.supervised_recovery:cmd += ["--supervised-recovery"]
        if a.speed_terminal!="none":cmd += ["--speed-terminal",a.speed_terminal]
        if a.diagnostic_fault is not None:cmd += ['--diagnostic-fault',a.diagnostic_fault]
        if a.sampled_actual:cmd += ['--sampled-actual']
        if a.propulsion_aware:cmd += ["--propulsion-aware"]
        if a.route_profile:cmd += ["--route-profile",str(a.route_profile)]
        if localization:cmd += ["--localization",*a.localization]
        if a.localization_gnss_hz != 10:cmd += ["--localization-gnss-hz",str(a.localization_gnss_hz)]
        if a.localization_fault:cmd += ["--localization-fault",a.localization_fault]
        if a.flag_check:
            expected = {"ambiguous": "ambiguous_numerical_profile", "requires-v1": "numerical_profile_requires_v1",
                        "disabled": "disabled"}[a.flag_check]
            # A fresh client only reads describe. It does not bind, tick or create actors.
            code = "\n".join([
                "import carla,json,sys", "from pathlib import Path",
                "c=carla.Client('127.0.0.1',2200);c.set_timeout(10)",
                "r=json.loads(c.m7_nodrive(json.dumps({'op':'describe'})))",
                "ok=not r['ok'] and r['reason']==sys.argv[2] and not r['locked']",
                "p=Path(sys.argv[1]);p.mkdir()",
                "(p/'result.json').write_text(json.dumps({'status':'PASS_FLAG_REJECTION' if ok else 'FAIL','response':r,'expected':sys.argv[2]},indent=2)+'\\n')",
                "sys.exit(0 if ok else 1)"])
            cmd = [str(a.python), "-c", code, str(a.output), expected]
        report["probe_argv"] = cmd
        with (a.runtime/"client.log").open("w") as log:
            timeout = (a.ticks * 3 // 5 - 200 if a.classical and a.metric_camera[1].startswith('endurance-') else
                       max(300,a.ticks//4+120) if os.environ.get("STRATADRIVE_M12_EVIDENCE_DIR") else
                       1200 if a.simulation_continuous else 300)
            proc = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
        report["probe_exit"] = proc.returncode
        report["status"] = "COMPLETE_ISOLATED_RUN" if proc.returncode == 0 else "PROBE_FAIL"
        if a.native_fault=="client-loss":
            loss=json.loads((a.output/'result.json').read_text())
            if proc.returncode==73 and loss['status']=='CLIENT_LOSS_INJECTED_NOT_CLEANUP' and \
               loss['receipts']==loss['settlements']==199 and loss['client_loss']['synchronous_mode']:
                report['status']='COMPLETE_CLIENT_LOSS_SHUTDOWN'
                report['client_loss']=loss['client_loss']
    except LoadingAbort:
        report["status"]="COMPLETE_LOADING_ABORT" if report["abort_observation"]["status"]=="LOADING_ABORT_REQUESTED" else "NOT_COVERED_ALREADY_READY"
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        if loading_slot:
            loading_slot.close()
        if server is not None and collection_server and report["status"]=="COMPLETE_ISOLATED_RUN" and server.poll() is None:
            collection_server.process,collection_server.recipe=server,recipe
            collection_server.environment,collection_server.runtime=env,shared_runtime
            collection_server.episode=report['world_readiness']['episode']
            report['server_retained_for_fresh_world']=True
            server=None
        if server is not None:
            if collection_server and collection_server.process is server:
                collection_server.process=collection_server.episode=None
            closed_exit=False
            if a.wall_native and env.get("STRATADRIVE_M12_ENGINE_CLOSE")=="1" and (a.output/"result.json").is_file():
                trial=json.loads((a.output/"result.json").read_text())
                close=trial.get("engine_close") or {}
                closed_exit=close.get("ok") is True
                if closed_exit and close.get("reason")=="closed_session_exit_armed":
                    closed_exit=False
                    if (report.get("probe_exit")==0 and server.poll() is None and
                        close.get("run")==trial["binding"]["run"]):
                        if a.wall_server_priority:
                            os.sched_setscheduler(server.pid,before,os.sched_param(before_priority))
                            report["game_thread_teardown"]={"policy":os.sched_getscheduler(server.pid),
                                "priority":os.sched_getparam(server.pid).sched_priority}
                        with release.open("x") as marker:
                            marker.write(close["run"])
                        report["closed_client_run"]=close["run"]
                        closed_exit=True
            if closed_exit:
                report["stop_requested"]="closed-session game thread exit"
                try:server.wait(timeout=30)
                except subprocess.TimeoutExpired:report["forced_stop"]="game thread exit timeout"
            if server.poll() is None:
                report["stop_requested"] = "SIGINT to owned process group after probe"
                report["stop_requested_monotonic_ns"]=time.monotonic_ns()
                os.killpg(server.pid, signal.SIGINT)
                try:
                    if a.shutdown_diagnostic:
                        deadline=time.monotonic()+30
                        try:server.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            report['shutdown_diagnostic']='owned process stack snapshot; timing is diagnostic only'
                            with (a.runtime/'shutdown-gdb.log').open('w') as log:
                                try:
                                    debug=subprocess.run(['gdb','-nx','-q','-batch',
                                        '-iex','set auto-solib-add off','-iex','set debuginfod enabled off',
                                        '-ex','set pagination off','-ex','set print frame-arguments none',
                                        '-ex','attach '+str(server.pid),'-ex','info sharedlibrary',
                                        '-ex','thread apply all bt 24','-ex','detach'],stdout=log,stderr=subprocess.STDOUT,
                                        timeout=min(10,max(.1,deadline-time.monotonic())))
                                    report['debugger_exit']=debug.returncode
                                except subprocess.TimeoutExpired:report['debugger_error']='bounded stack capture timeout'
                            server.wait(timeout=max(.001,deadline-time.monotonic()))
                    else:server.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    report["forced_stop"] = "SIGKILL after SIGINT timeout"
                    os.killpg(server.pid, signal.SIGKILL)
                    server.wait(timeout=10)
            report["exit_observed_monotonic_ns"]=time.monotonic_ns()
            report["server_exit"] = server.returncode
            require_clean=a.wall_native and env.get("STRATADRIVE_M12_ENGINE_CLOSE")=="1"
            if (require_clean and not closed_exit) or server.returncode != (0 if closed_exit else 130) or "forced_stop" in report:
                report["status"] = "SERVER_EXIT_FAIL"
        report["elapsed_wall_seconds"] = time.monotonic()-started
        report["logs"] = {}
        for name in ("server.log", "client.log", "readiness.log", "shutdown-gdb.log"):
            path = a.runtime/name
            if path.exists():
                data=path.read_bytes()
                report["logs"][name] = dict(path=str(path), sha256=hashlib.sha256(data).hexdigest())
                if collection_server and name=="server.log":
                    report["logs"][name]["bytes"]=len(data)
        (a.output.parent/("server-"+a.output.name+".json")).write_text(json.dumps(report, indent=2)+"\n")
    if collection_server is None:
        print(json.dumps(report))
    return 0 if report["status"] in ("COMPLETE_ISOLATED_RUN","COMPLETE_LOADING_ABORT","COMPLETE_CLIENT_LOSS_SHUTDOWN") and "forced_stop" not in report else 1


if __name__ == "__main__":
    raise SystemExit(main())
