"""Run one bounded 30s instrumented Host case with the registered renderer-only detector."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from m10_asset_cache import install, restore, load
from m10_start_owner_gc_unattended import HELPER, helper_check

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests/integration/perception"
BASE = ROOT / "docs/test-plan/evidence/m10_cuda_resize_v1"
PYTHON = ROOT / "build/m10-perception/cuda-venv/bin/python"
sys.path[:0] = [str(TESTS), str(BASE)]
from runtime_restore import restore as restore_runtime  # noqa: E402
from run_carla_control_shadow_v1 import sha  # noqa: E402
from quality_shadow_v1 import REFERENCE, LIBRARY, ENGINE, binding  # noqa: E402
from profile_host_v1 import host  # noqa: E402


def save(p, obj):
    with p.open("x") as f:
        json.dump(obj, f, indent=2, allow_nan=False)
        f.write("\n")


def run_log(args, path, **kwargs):
    with path.open("x") as stream:
        subprocess.run(
            list(map(str, args)),
            stdout=stream,
            stderr=subprocess.STDOUT,
            check=True,
            **kwargs,
        )


@contextmanager
def lease(work):
    # A dedicated unprivileged lifetime owner lets the fixed helper restore on
    # normal return or a launcher crash, independently of the UE processes.
    owner = subprocess.Popen(["cat"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    try:
        with (work / "power.jsonl").open("x") as log:
            helper = subprocess.Popen(
                [
                    "sudo",
                    "-n",
                    "-k",
                    str(HELPER),
                    "--owner-pid",
                    str(owner.pid),
                    "--seconds",
                    "1800",
                ],
                stdout=log,
            )
            try:
                for _ in range(100):
                    if helper.poll() is not None:
                        raise RuntimeError("host lease exited before trial")
                    events = (work / "power.jsonl").read_text().splitlines()
                    if any('"APPLIED"' in line for line in events) and cap() == "70":
                        break
                    time.sleep(0.1)
                else:
                    raise TimeoutError("host lease activation")
                yield
            finally:
                owner.stdin.close()
                owner.wait(timeout=5)
                if helper.wait(timeout=10) or cap() != "100":
                    raise RuntimeError("host power restoration")
    finally:
        if not owner.stdin.closed:
            owner.stdin.close()
        owner.wait(timeout=5)


def cap():
    return Path("/sys/devices/system/cpu/intel_pstate/max_perf_pct").read_text().strip()


def capture_spool_root(override):
    if override is None and (ROOT / ".git").exists():
        config = subprocess.run(
            ["git", "config", "--local", "--get", "stratadrive.captureSpoolRoot"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if config.returncode != 1:  # An unset key is the only expected non-zero exit.
            config.check_returncode()
            override = Path(config.stdout.rstrip("\n"))
    if override is None:
        override = Path("/tmp")
    if not override.is_absolute() or not override.is_dir():
        raise ValueError(f"capture spool root must be an existing absolute directory: {override}")
    return override.resolve()


def freeze(
    work,
    indices=None,
    fitted=False,
    reuse_outputs=False,
    batch=False,
    camera_build=None,
    native_binary=None,
    resource_profile=None,
    early_yolo=False,
    edge_consensus=False,
    batch_cuda_graph=False,
):
    spec = binding(indices, fitted, reuse_outputs, batch, early_yolo, edge_consensus, batch_cuda_graph)
    original = json.loads((BASE / "sources.json").read_text())
    names = set(original["files"])
    for folder in (TESTS, ROOT / "physical_ai/perception", ROOT / "tools"):
        names.update(str(p.relative_to(ROOT)) for p in folder.glob("*.py"))
    names.add(str(REFERENCE.relative_to(ROOT)))
    if fitted:
        from quality_shadow_v1 import VIEW_REGISTRATION, fitted_verifier

        names.add(str(VIEW_REGISTRATION.relative_to(ROOT)))
    if batch:
        from quality_shadow_v1 import BATCH_REGISTRATION, batch_assets

        names.update(
            [
                str(BATCH_REGISTRATION.relative_to(ROOT)),
                str((TESTS / "quality_batch_crop.cu").relative_to(ROOT)),
                str((TESTS / "quality_crop.cu").relative_to(ROOT)),
            ]
        )
    if resource_profile:
        names.add(str(resource_profile.relative_to(ROOT)))
    if camera_build and json.loads((camera_build / "manifest.json").read_text()).get("wall_wheel_observation"):
        for name in ("build_visual_inspect.py", "visual_wall_wheels.hpp", "visual_wheels.hpp", "visual_inspect.hpp"):
            names.add("tools/carla/m7_nodrive/" + name)
    if camera_build and json.loads((camera_build / "manifest.json").read_text()).get("wall_scene_samples"):
        names.add("tools/carla/m7_nodrive/visual_completed.hpp")
    if native_binary:
        names.update(("interfaces/common/e2e_profile5.cpp", "interfaces/remote/owner_wire.cpp",
                      "tests/integration/carla/m7_1g/carla_wall_owner.cpp",
                      "tests/integration/carla/m7_1g/native_wake_trace.hpp",
                      "tests/integration/carla/m7_1g/render_box_trace.hpp",
                      "tests/integration/carla/m7_1f/functional_rig.cpp",
                      "tests/integration/carla/m7_1f/wall_rig.hpp",
                      "tests/integration/carla/m7_1h/actuator_electrical.cpp",
                      "tests/integration/carla/m7_1h/actuator_electrical.hpp",
                      "simulation/runtime/async_leaf_owner.cpp","simulation/runtime/async_leaf_owner.hpp",
                      "tools/carla/m7_nodrive/wall_rejoin.hpp",
                      "tools/carla/m7_nodrive/wall_rejoin_server.inl",
                      "tests/integration/carla/scenarios/m10_pedestrian_stop_v1.txt",
                      "tests/integration/carla/scenarios/m10_continuous_stop_v1.txt",
                      "profiles/m10-continuous-stop-host-v1.json"))
    files = {
        n: dict(bytes=(ROOT / n).stat().st_size, sha256=sha(ROOT / n))
        for n in sorted(names)
    }
    external = dict(original["external"])
    if native_binary:
        if not native_binary.is_file() or not os.access(native_binary, os.X_OK):
            raise ValueError("native owner executable")
        external[str(native_binary)] = sha(native_binary)
    for asset in (
        "m10-multiview-v1/verifier.joblib",
        "m10-vehicle-class-v1/arbiter.joblib",
        "m10-vehicle-conflict-v1/appearance.joblib",
        "m10-bus-support-v1/appearance.joblib",
        "m10-perception/yolox.onnx",
        "m10-parking-verifier-v1/export-bus-truck/parking-dfine-960.onnx",
        "m10-parking-verifier-v1/export-bus-truck/manifest.json",
    ):
        path = ROOT / "build" / asset
        external[str(path)] = sha(path)
    if fitted:
        external[str(fitted_verifier(indices))] = spec["view_verifier_sha256"]
    if batch:
        external.update({str(path): sha(path) for path in batch_assets().values()})
    if camera_build:
        manifest = camera_build / "manifest.json"
        module = json.loads(manifest.read_text())
        path = camera_build / "libUE4Editor-Carla.so"
        if sha(path) != module["module_sha256"]:
            raise ValueError("camera phase module hash")
        external.update(
            {
                str(manifest): sha(manifest),
                str(path): sha(path),
                module["module_path"]: sha(path),
            }
        )
    external[str(ENGINE)] = spec["engine_sha256"]
    external[str(LIBRARY)] = spec["library_sha256"]
    save(
        work / "freeze.json",
        dict(
            files=files,
            external=external,
            previous=sha(BASE / "sources.json"),
            candidate=spec,
        ),
    )


def launch(
    work,
    indices=None,
    fitted=False,
    renderer_max_fps=None,
    reuse_outputs=False,
    batch=False,
    camera_build=None,
    small_renderer_window=False,
    native_binary=None,
    resource_profile=None,
    early_yolo=False,
    render_box_trace=False,
    skip_spectator_draw=False,
    edge_consensus=False,
    source_witness=False,
    visual_witness=False,
    source_loss_protection=False,
    camera_20hz=False,
    shuffle_recording=False,
    pedestrian_stop=False,
    wall_rejoin=False,
    continuous_stop=False,
    *,
    spool_root=None,
):
    spool = capture_spool_root(spool_root) / ("stratadrive-" + work.name)
    if spool.exists() or spool.is_symlink():
        raise FileExistsError(spool)
    work.mkdir(parents=True, exist_ok=False)
    cache_declaration = json.loads((BASE / "cache-manifest.json").read_text())
    cache = Path(cache_declaration["cache"])
    if load(cache)["entries"] != cache_declaration["entries"]:
        raise ValueError("asset cache declaration")
    helper_check(ROOT / "tools/m10_boost_lease.py")
    metadata = work / "preparation-config" / work.name
    metadata.mkdir(parents=True)
    shutil.copyfile(BASE / "pre-install.json", work / "pre-install.json")
    for name in ("pre-install.json", "preparation-argv.json", "runtime_restore.py"):
        shutil.copyfile(BASE / name, metadata / name)
    stop_profile = json.loads((ROOT / "profiles/m10-continuous-stop-host-v1.json").read_text()) if continuous_stop else {}
    freeze(work, indices, fitted, reuse_outputs, batch, camera_build, native_binary, resource_profile, early_yolo, edge_consensus,
           batch_cuda_graph=stop_profile.get("batch_cuda_graph", False))
    argv = json.loads((BASE / "normal-30s-01/case.json").read_text())["argv"]
    if "native_service_us" in stop_profile:
        argv[argv.index("--native-service-us") + 1] = str(stop_profile["native_service_us"])
    if resource_profile:
        argv[argv.index("--resource-profile") + 1] = str(resource_profile)
    if native_binary:
        argv[argv.index("--native") + 1] = str(native_binary)
    argv[argv.index("--freeze") + 1] = str(work / "freeze.json")
    argv[argv.index("--output") + 1] = str(spool)
    module_build = (
        camera_build or ROOT / "build/m10-gc-feedback-v1/visual-tags-build-01"
    )
    argv[argv.index("--endurance-build") + 1] = str(module_build / "manifest.json")
    if edge_consensus:
        argv += ["--edge-consensus"]
    if shuffle_recording:
        if not camera_20hz:
            raise ValueError("shuffle recording requires the registered 20 Hz comparison")
        argv += ["--shuffle-recording"]
    if camera_20hz:
        argv[argv.index("--camera-period-ms") + 1] = "50"
        argv.remove("--raw-recording")
        argv.remove("--release-recording-cache")
        argv += ["--camera-20hz"]
    if continuous_stop:
        argv += ["--continuous-stop"]
    if wall_rejoin:
        argv += ["--wall-rejoin"]
    if pedestrian_stop:
        argv += ["--pedestrian-stop"]
    if source_loss_protection:
        argv += ["--source-loss-protection"]
    if visual_witness:
        argv += ["--visual-witness"]
    if source_witness:
        argv += ["--source-witness"]
    if render_box_trace:
        argv += ["--render-box-trace"]
    if early_yolo:
        argv += ["--early-yolo"]
    if batch:
        argv += ["--batch-views"]
    if reuse_outputs:
        argv += ["--reuse-view-outputs"]
    if skip_spectator_draw:
        argv += ["--skip-spectator-draw"]
    if small_renderer_window:
        argv += ["--small-renderer-window"]
    if renderer_max_fps is not None:
        argv[argv.index("--renderer-max-fps") + 1] = str(renderer_max_fps)
    argv += ["--quality-shadow"]
    if indices is not None:
        argv += ["--quality-views", *map(str, indices)]
    if fitted:
        argv += ["--fitted-views"]
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(map(str, (TESTS, ROOT / "tools", ROOT))),
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    save(
        work / "case.json",
        dict(argv=argv, freeze_sha256=sha(work / "freeze.json"), spool=str(spool)),
    )
    with (ROOT / "build/m10-cuda-resize-v1/launcher.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        install_result = install(cache)
        try:
            save(work / "cache-install.json", install_result)
            run_log(
                [
                    PYTHON,
                    ROOT / "tools/m10_prepare_empty_pair.py",
                    "--series",
                    metadata,
                ],
                work / "prepare.log",
                env=env,
            )
            with lease(work):
                try:
                    engine = argv[argv.index("--engine") + 1]
                    source = argv[argv.index("--source") + 1]
                    run_log(
                        [
                            PYTHON,
                            ROOT / "tools/carla/m7_nodrive/build_endurance.py",
                            "--engine",
                            engine,
                            "--source",
                            source,
                            "--output",
                            module_build,
                            "--install",
                        ],
                        work / "module.log",
                    )
                    run_log(
                        [
                            PYTHON,
                            ROOT / "tools/carla/m7_nodrive/build_dxc_lifetime.py",
                            "--engine",
                            engine,
                            "--output",
                            ROOT / "build/m10-dxc-lifetime-v1",
                            "--install",
                        ],
                        work / "dxc.log",
                    )
                    deadline = time.monotonic() + 180
                    while True:
                        temperature = max(
                            v / 1000 for k, v in host().items() if "/temp" in k
                        )
                        if temperature <= 70 or time.monotonic() >= deadline:
                            break
                        time.sleep(1)
                    if cap() != "70" or temperature > 70:
                        raise ValueError(
                            f"live host preflight cap={cap()} temperature={temperature}"
                        )
                    save(
                        work / "preflight.json", dict(max_cpu_c=temperature, cap=cap())
                    )
                    run_log(argv, work / "live.log", env=env)
                    if cap() != "70":
                        raise RuntimeError("lease ended during trial")
                finally:
                    try:
                        if camera_build:
                            from runtime_restoration_v1 import restore_component

                            info = json.loads(
                                (camera_build / "manifest.json").read_text()
                            )

                            def restore_camera():
                                run_log(
                                    [
                                        PYTHON,
                                        ROOT
                                        / "tools/carla/m7_nodrive/build_endurance.py",
                                        "--engine",
                                        engine,
                                        "--source",
                                        source,
                                        "--output",
                                        camera_build,
                                        "--restore",
                                    ],
                                    work / "camera-restore.log",
                                )
                                return 0

                            report = restore_component(
                                info["module_path"],
                                info["original_sha256"],
                                info["module_sha256"],
                                restore_camera,
                            )
                            save(work / "camera-restoration.json", report)
                    finally:
                        restore_runtime(
                            ROOT, work, work, work / "runtime-restoration.json"
                        )
        finally:
            result = restore(cache)
            save(work / "asset-restoration.json", result)
            # The engine writes its derived cache. Retain those bytes separately
            # and repopulate only the staged copy from the verified original.
            changed = set(result["modified_cache_files"])
            for e in cache_declaration["entries"]:
                if e["target"] not in changed:
                    continue
                src, dst = Path(e["path"]), Path(e["target"])
                if src.suffix not in (".ddc", ".udd") or sha(src) != e["sha256"]:
                    raise ValueError("unexpected modified cache entry")
                shutil.copyfile(dst, work / ("after-" + dst.name))
                shutil.copyfile(src, dst)
                if sha(dst) != e["sha256"]:
                    raise ValueError("staged cache reset")
            save(
                work / "readback.json",
                dict(
                    cap=cap(),
                    restored=result["restored"],
                    staged_mutable_reset=len(changed),
                ),
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", help="new attempt name under build/")
    p.add_argument(
        "--spool-root",
        type=Path,
        help="existing absolute directory for raw captures (overrides stratadrive.captureSpoolRoot)",
    )
    p.add_argument("--quality-views", nargs="+", type=int)
    p.add_argument("--fitted-views", action="store_true")
    p.add_argument("--reuse-view-outputs", action="store_true")
    p.add_argument("--renderer-max-fps", type=int, choices=(60, 120, 240))
    p.add_argument("--shuffle-recording", action="store_true")
    p.add_argument("--camera-20hz", action="store_true")
    p.add_argument("--continuous-stop", action="store_true")
    p.add_argument("--wall-rejoin", action="store_true")
    p.add_argument("--pedestrian-stop", action="store_true")
    p.add_argument("--source-loss-protection", action="store_true")
    p.add_argument("--visual-witness", action="store_true")
    p.add_argument("--source-witness", action="store_true")
    p.add_argument("--render-box-trace", action="store_true")
    p.add_argument("--edge-consensus", action="store_true")
    p.add_argument("--early-yolo", action="store_true")
    p.add_argument("--batch-views", action="store_true")
    p.add_argument("--camera-phase-build", type=Path)
    p.add_argument("--skip-spectator-draw", action="store_true")
    p.add_argument("--small-renderer-window", action="store_true")
    p.add_argument("--native-binary", type=Path, help="freeze and run this native owner")
    p.add_argument("--resource-profile", type=Path, help="freeze and apply a repository Host CPU profile")
    args = p.parse_args()
    name = args.name
    if not name.startswith("m10-quality-shadow-") or Path(name).name != name:
        p.error("use a new m10-quality-shadow-* name")
    launch(
        ROOT / "build" / name,
        args.quality_views,
        args.fitted_views,
        args.renderer_max_fps,
        args.reuse_view_outputs,
        args.batch_views,
        args.camera_phase_build.resolve() if args.camera_phase_build else None,
        args.small_renderer_window,
        args.native_binary.resolve() if args.native_binary else None,
        args.resource_profile.resolve() if args.resource_profile else None,
        args.early_yolo,
        args.render_box_trace,
        args.skip_spectator_draw,
        args.edge_consensus,
        args.source_witness,
        args.visual_witness,
        args.source_loss_protection,
        args.camera_20hz,
        args.shuffle_recording,
        args.pedestrian_stop,
        args.wall_rejoin,
        args.continuous_stop,
        spool_root=args.spool_root,
    )
