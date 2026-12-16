"""Own one NX simulation-time experiment with independent control and vision lanes."""
import argparse
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, suppress
from pathlib import Path
from threading import Event
import os
import socket
import tempfile
import traceback

import control
from slot import VisionSlot
from vision import VisionWorker
from wire import ENDURANCE_TICKS, S01, Session, straight_scope


def listener(port):
    sock = socket.create_server(("127.0.0.1", port), backlog=1)
    sock.settimeout(int(os.environ.get("STRATADRIVE_M12_STARTUP_SECONDS", "600")) + 60)
    return sock


def serve(sock, args, lane, worker, *, accepted=None):
    connection, _ = sock.accept()
    with connection, (args.output / (lane + ".jsonl")).open("x") as stream:
        if accepted is not None:
            accepted.set_result(connection)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        worker(Session(connection, args.run, lane, timeout_s=5), stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("--warmup-images", required=True, type=Path)
    for name in ("control_port", "vision_port", "plant_port"):
        parser.add_argument(name, type=int)
    for item in ("native", "learned", "model", "manifest", "resize", "codec", "output"):
        parser.add_argument(f"--{item}", required=True, type=Path)
    args = parser.parse_args()
    if os.environ.get("STRATADRIVE_M12_HOST_EVIDENCE") == "1":
        if not args.output.is_mount() or not (args.output / ".evidence-functional").is_file():
            raise ValueError("functional Host evidence requires its own volume")
    else:
        args.output.mkdir()
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/dev/shm", prefix="stratadrive-m12-")))
        shadow = os.environ.get("STRATADRIVE_M12_ASYNC_CAMERA") == "1"
        vision = stack.enter_context(listener(args.vision_port))
        owner = stack.enter_context(listener(args.control_port))
        warmed = Event()
        camera_connection = Future()
        # One exposure per ten logical barriers, plus one in-flight frame.
        # The control lane independently bounds a missing barrier at five seconds.
        synchronous = not shadow and os.environ.get("STRATADRIVE_M12_ACTIVE_CAMERA") != "1"
        camera_idle_s = 55 if synchronous and os.environ.get("STRATADRIVE_M12_HOST_EVIDENCE") == "1" else None

        ticks = int(os.environ.get("STRATADRIVE_M12_ENDURANCE_TICKS", "0"))
        if ticks and (ticks not in ENDURANCE_TICKS.values() or camera_idle_s is None):
            raise ValueError("endurance camera requires the bounded synchronous fixture")
        if mission := straight_scope(os.environ.get("STRATADRIVE_M14_S01_SIL")):
            if ticks or not synchronous:
                raise ValueError("S01 camera requires its own synchronous scope")
            ticks = S01[mission].ticks
        # The producer and native child share one plane only on a serialized
        # M14 mission. Join the worker before the parent closes the descriptors.
        mapped = stack.enter_context(control.depth_channel(None, mapped=True)) if mission else None
        slot = None if shadow else VisionSlot(mapped)
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        camera_count = ticks // 10 + 10 if ticks else 310

        def camera():
            worker = VisionWorker(args.model, args.manifest, args.resize, args.output / "cuda-first-frame")
            try:
                worker.warm(args.warmup_images)
                warmed.set()
                serve(vision, args, "vision", lambda channel, evidence:
                      worker.serve(channel, args.codec, evidence, camera_count, slot, live_shadow=shadow,
                                   idle_timeout_s=camera_idle_s), accepted=camera_connection)
            finally:
                worker.close()

        future = pool.submit(camera)

        def log_failure(task):
            error = task.exception()
            if error is not None:
                traceback.print_exception(error)

        future.add_done_callback(log_failure)
        if not warmed.wait(timeout=10):
            if future.done():
                future.result()
            raise TimeoutError("M960 warmup did not complete")
        print("ready", flush=True)
        try:
            serve(owner, args, "control", lambda channel, evidence: control.serve(args, channel, slot, root, evidence))
        except Exception:
            if camera_idle_s is not None and camera_connection.done():
                with suppress(OSError):
                    camera_connection.result().shutdown(socket.SHUT_RDWR)
            raise
        finally:
            if not future.done():
                # Successful Host completion sends an explicit video end. On
                # early control failure close the owned listener as well.
                try:
                    vision.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        future.result(timeout=8)


if __name__ == "__main__":
    main()
