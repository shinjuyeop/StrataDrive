"""Run independent saved-frame and Classical input streams on the same Orin NX."""

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import argparse
import json
import io
import hashlib
import os
import subprocess
import time
import multiprocessing as mp
from m14_obstacle_replay import checked_source, translate, require
from m14_camera_views import detector_config
from compare_horizon_contention import orders
from audit_m11_classical import replay_input
from m12_1b_transport import DepthRows
from m12_1c_perception import ProfileDetector

now = time.monotonic_ns
all_cpus = os.sched_getaffinity(0)


def wait(t):
    gap = t - now()
    if gap > 0:
        time.sleep(gap / 1e9)


def camera(sync, layout, args):
    os.sched_setaffinity(
        0, all_cpus - {3} if layout in ("camera", "split") else all_cpus
    )
    with ExitStack() as stack:
        config = detector_config(args.runtime)
        config.cuda_graph = True
        worker = ProfileDetector(config, stack)
        health = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        out = bytearray(2560 * 1536 * 4)
        depth = DepthRows(stack, args.codec.resolve(), output=memoryview(out))
        packer = DepthRows(stack, args.codec.resolve())
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        pairs = []
        for obj in json.loads((args.folder / "images.json").read_text()):
            f = obj["frame"]
            require(isinstance(f, int) and f > 0, "invalid frame")
            rgb, d = [
                (args.folder / f"{f}-{k}.bgra").read_bytes() for k in ["rgb", "depth"]
            ]
            require(
                hashlib.sha256(rgb).hexdigest() == obj["rgb"]
                and hashlib.sha256(d).hexdigest() == obj["depth"],
                "exposure",
            )
            packed = packer.compress(1, d)
            pairs.append((f, rgb, packed, bytes.fromhex(obj["depth"])))

        require(len(pairs) == 6, "expected six retained pairs")

        def run(i):
            f, image, packed, sha = pairs[i % len(pairs)]
            t0 = now()
            job = pool.submit(depth.decompress, 1, io.BytesIO(packed), len(packed), sha)
            t1 = now()
            boxes, stages = worker.infer(image, health_pool=health)
            t2 = now()
            decode = job.result()
            return [f, t0, t1, t2, now(), decode, stages, boxes]

        for i in range(10):
            run(i)
        sync.send(
            dict(
                pid=os.getpid(),
                camera=sorted(os.sched_getaffinity(0)),
                cuda_graph=worker.cuda_graph,
                provider=worker.session.get_providers()[0],
            )
        )
        require(sync.poll(10), "no start")
        first = sync.recv()
        samples = []
        for i in range(43):
            slot = first + i * 70_000_000
            wait(slot)
            samples.append([slot, *run(i)])
        return samples


def exercise(case, layout, offset, args):
    source = args.objects / "improved" / ("double-" + case)
    _, rows = checked_source(source)
    env = dict(
        os.environ,
        STRATADRIVE_REPLAY_PROFILE_FOLLOWING="1",
        STRATADRIVE_LIVE_PLAN_SLOT="1",
        STRATADRIVE_M13_WALL_ACTIVE="classical",
        STRATADRIVE_M13_EARLY_REFERENCE="1",
    )
    cmd = [
        args.objects / "m11_classical_replay",
        source / "route",
        str(40.0 / 3.6),
        args.manifest,
        "nominal",
    ]
    if layout in ("native", "split"):
        cmd = ["taskset", "-c", "2,7", *cmd]
    ctx = mp.get_context("spawn")
    main, worker = ctx.Pipe()
    pool = (
        ProcessPoolExecutor(max_workers=1, mp_context=ctx)
        if layout == "process"
        else ThreadPoolExecutor(max_workers=1)
    )
    evidence = []
    with (
        main,
        worker,
        pool,
        subprocess.Popen(
            cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        ) as proc,
    ):

        def submit(payload):
            proc.stdin.write(payload + "\n")
            proc.stdin.flush()
            r = json.loads(proc.stdout.readline())
            if r.get("dispatch"):
                early, r = r, json.loads(proc.stdout.readline())
                require(
                    early["active_reference"] == r["active_reference"],
                    "inconsistent authority",
                )
            return r

        submit("1 0 0")
        bg = pool.submit(camera, worker, layout, args)
        while not main.poll(0.2):
            if bg.done():
                bg.result()
        os.sched_setaffinity(0, {3} if layout in ("io", "split") else all_cpus)
        first = now() + 150_000_000
        shift = first - rows[0]["release_ns"]
        for row in rows:
            translate(row, shift)
        masks = main.recv()
        pids = [os.getpid(), masks.pop("pid")]
        masks.update(
            io=sorted(os.sched_getaffinity(0)),
            planner=sorted(os.sched_getaffinity(proc.pid)),
        )
        main.send(first + offset)
        try:
            for row in rows:
                slot = row["release_ns"]
                wait(slot)
                began = now()
                payload = replay_input(row) + " 0"
                ready = now()
                answer = submit(payload)
                done = now()
                require(
                    answer["release_ns"] == slot
                    and answer["scheduled_ns"] == slot + 10_000_000,
                    "wrong slot",
                )
                evidence.append(
                    [
                        slot,
                        began,
                        ready,
                        answer["classical_input_ns"],
                        answer["decision_ns"],
                        done,
                        answer["replay_selection"],
                        bool(answer.get("active_reference")),
                        bool(answer.get("active_stop")),
                    ]
                )
        finally:
            os.sched_setaffinity(0, all_cpus)
            proc.stdin.close()
        require(proc.wait(timeout=10) == 0, "native replay")
        samples = bg.result()
    return dict(
        masks=masks,
        pids=pids,
        case=case,
        layout=layout,
        offset=offset,
        releases=evidence,
        images=samples,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("paired", "individual", "process"))
    for name in ("folder", "runtime", "objects", "codec", "manifest"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument(
        "--smoke", action="store_true", help="only run the first two trials"
    )
    args = parser.parse_args()
    require(all_cpus == set(range(8)), "expected the full Orin NX CPU mask")
    for index, (case, layout, offset) in enumerate(orders(args.mode)):
        if args.smoke and index >= 2:
            break
        require(
            int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) < 75000,
            "board temperature",
        )
        print(json.dumps(exercise(case, layout, offset, args)), flush=True)
