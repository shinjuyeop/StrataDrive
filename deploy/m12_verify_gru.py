"""Pack the sealed M11 GRU tests, replay them, and check Host versus Target."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import time

import numpy as np

DTYPE = np.dtype([("status", "<u4"), ("runtime_ns", "<u8"), ("out", "<f4", (86,))])
SAMPLES_SHA256 = "7993c7d4a9997e143ae76a8342b69d8b88fd23f0a82919d41e799b0e7905886f"
FAULTS = {"timeout": 4, "late": 3, "stale": 3, "epoch": 2, "clock": 2, "missing": 5}


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")


def stats(values):
    ms = np.asarray(values) / 1e6
    p50, p95, p99 = np.percentile(ms, [50, 95, 99])
    return dict(samples=len(ms), mean=float(ms.mean()), p50=float(p50), p95=float(p95),
                p99=float(p99), max=float(ms.max()))


def stage(args):
    from physical_ai.learned_planner.dataset import SHAPES
    from physical_ai.learned_planner.parity import fixtures
    from physical_ai.learned_planner.shadow import replay_lines
    from evidence_io import json_rows

    folder = args.output
    folder.mkdir()
    if hashlib.sha256(args.evaluation.read_bytes()).hexdigest() != SAMPLES_SHA256:
        raise ValueError("sealed independent samples hash")
    with np.load(args.evaluation) as source:
        data = {name: source[name] for name in SHAPES}
    count = len(data["ego"])
    if count != 2851:
        raise ValueError("sealed sample count")
    boundaries = fixtures(data)
    with (folder / "independent.f32").open("wb") as stream:
        for i in range(count):
            for value in data.values():
                np.asarray(value[i], dtype="<f4").tofile(stream)
        for row in boundaries.values():
            for value in row.values():
                np.asarray(value, dtype="<f4").tofile(stream)
    (folder / "empty.f32").touch()
    for seed in (11, 29):
        trial = args.following / f"f04-{seed}-4204" / "trial"
        raw = [row["native"] for row in json_rows(trial / "trace.jsonl")
               if row["native"].get("classical") or row["native"].get("learned_shadow")]
        releases = {row["classical"]["release_ns"]: row["classical"] for row in raw if row.get("classical")}
        recorded = {row["learned_shadow"]["release_ns"]: row["learned_shadow"]
                    for row in raw if row.get("learned_shadow")}
        geometry = {r["source_ns"]: r["imu"] for r in json_rows(trial / "localization-sensors.jsonl") if r.get("imu")}
        seed_folder = folder / str(seed)
        seed_folder.mkdir()
        config = json.loads((trial / "metric-config.json").read_text())
        write(seed_folder / "speed-cap.json", config["classical"]["speed_cap_mps"])
        shutil.copyfile(trial / "route.txt", seed_folder / "route.txt")
        (seed_folder / "release.txt").write_text(replay_lines(geometry, releases))
        if len(recorded) != 416:
            raise ValueError("sealed F04 release count")
        write(folder.parent / f"recorded-f04-{seed}.json", list(recorded.values()))
    write(folder / "source.json", dict(evaluation_sha256=SAMPLES_SHA256, independent=count,
                                       boundary=list(boundaries)))


def run(args):
    folder = args.output
    folder.mkdir()
    binaries = args.build / "tests/integration/carla/m7_1f"
    infer = binaries / "m11_learned_infer"
    manifest = args.manifest.resolve()
    boot = []
    for _ in range(5):
        start = time.perf_counter_ns()
        subprocess.run([infer, manifest, args.inputs / "empty.f32", folder / "empty.bin"], check=True)
        boot.append(time.perf_counter_ns() - start)
    warm = []
    for i in range(args.repeat):
        path = folder / f"independent-{i}.bin"
        subprocess.run([infer, manifest, args.inputs / "independent.f32", path], check=True)
        rows = np.fromfile(path, dtype=DTYPE)
        if len(rows) != 2857 or not np.all(rows["status"] == 10) or not np.isfinite(rows["out"]).all():
            raise ValueError("GRU inference status or layout")
        warm.append(stats(rows["runtime_ns"][10:2851]))
    replay_stats = {}
    for seed in (11, 29):
        seed_dir = args.inputs / str(seed)
        cap = str(json.loads((seed_dir / "speed-cap.json").read_text()))
        binary = binaries / "m11_classical_replay"
        for mode in ("nominal", *FAULTS) if seed == 11 and not args.nominal_only else ("nominal",):
            model = (folder / "missing.manifest") if mode == "missing" else manifest
            path = folder / f"f04-{seed}-{mode}.jsonl"
            with (seed_dir / "release.txt").open() as stdin, path.open("x") as stdout:
                subprocess.run([binary, seed_dir / "route.txt", cap, model,
                                "nominal" if mode == "missing" else mode],
                               stdin=stdin, stdout=stdout, check=True,
                               env={**os.environ, "STRATADRIVE_REPLAY_PROFILE_FOLLOWING": "1"})
            rows = [json.loads(line) for line in path.open()]
            status = Counter(row["status"] for row in rows)
            correct = status[10] == 405 if mode == "nominal" else not status[10] and status[FAULTS[mode]] > 0
            if len(rows) != 416 or status[0] != 11 or not correct:
                raise ValueError(f"F04 {seed} {mode}: {status}")
            if mode == "nominal":
                replay_stats[seed] = dict(inference_ms=stats([r["wall_ns"] for r in rows if r.get("raw")]),
                                          decoder_ms=stats([r["following_wall_ns"] for r in rows if r.get("following")]))
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    write(folder / "timing.json", dict(load_process_ms=stats(boot), independent_warm_ms=warm,
                                      replay=replay_stats, cpu_seconds=usage.ru_utime+usage.ru_stime,
                                      peak_child_rss_kib=usage.ru_maxrss))


def paced(args):
    if args.count <= 10:
        raise ValueError("paced run requires more than ten releases")
    args.output.mkdir()
    infer = args.build / "tests/integration/carla/m7_1f/m11_learned_infer"
    packed = (args.inputs / "independent.f32").read_bytes()
    nbytes, remainder = divmod(len(packed), 2857)
    if remainder or not nbytes:
        raise ValueError("packed GRU row size")
    output = args.output / "paced.bin"
    started = time.perf_counter_ns()
    release = started + 1_000_000_000
    actual = []
    with subprocess.Popen([infer, args.manifest.resolve(), "/dev/stdin", output], stdin=subprocess.PIPE) as process:
        for i in range(args.count):
            remaining = release - time.perf_counter_ns()
            if remaining > 0:
                time.sleep(remaining / 1e9)
            actual.append(time.perf_counter_ns())
            offset = i % 2851 * nbytes
            process.stdin.write(packed[offset:offset + nbytes])
            process.stdin.flush()
            release += 50_000_000
            if release <= actual[-1]:
                release = actual[-1] + 50_000_000
        process.stdin.close()
        if process.wait() != 0:
            raise RuntimeError("paced GRU failed")
    rows = np.fromfile(output, dtype=DTYPE)
    if len(rows) != args.count or np.any(rows["status"] != 10):
        raise ValueError("paced GRU status or output shape")
    write(args.output / "timing.json",
          dict(releases_ns=actual, period_ms=50, inference_ms=stats(rows["runtime_ns"][10:])))

def max_error(a, b):
    return float(np.max(abs(np.asarray(a, dtype=float) - np.asarray(b, dtype=float))))


def replay_compare(a, b):
    keys = ("release_ns", "scheduled_ns", "admission_ns", "expires_ns", "scene_source_ns",
            "status", "gate_reason", "model_revision", "normal_stop", "capture_frame",
            "pose_source_ns", "force_source_ns")
    peak = Counter()
    changed = 0
    if len(a) != len(b) or len(a) != 416:
        raise ValueError("replay lengths")
    for left, right in zip(a, b):
        changed += any(left.get(key) != right.get(key) for key in keys)
        for key in ("raw", "adjusted", "row", "following"):
            lval, rval = left.get(key), right.get(key)
            if (lval is None) != (rval is None):
                raise ValueError(f"{key} presence mismatch")
            if lval is None:
                continue
            if isinstance(lval, dict):
                if lval.keys() != rval.keys():
                    raise ValueError(f"{key} fields mismatch")
                error = max(max_error(lval[k], rval[k]) for k in lval)
            else:
                error = max_error(lval, rval)
            peak[key] = max(peak[key], error)
    return dict(releases=len(a), changed_gate_or_identity=changed, max_abs=dict(peak))


def compare(args):
    baseline = np.fromfile(args.host / "independent-0.bin", dtype=DTYPE)
    target = sorted(args.target.glob("independent-*.bin"))
    if len(baseline) != 2857 or not target:
        raise ValueError("missing independent inference")
    runs = []
    for path in target:
        result = np.fromfile(path, dtype=DTYPE)
        if len(result) != len(baseline) or not np.array_equal(baseline["status"], result["status"]):
            raise ValueError("independent statuses differ")
        runs.append(max_error(baseline["out"], result["out"]))
    summaries = {}
    for seed in (11, 29):
        key = f"f04-{seed}-nominal.jsonl"
        nx = [json.loads(line) for line in (args.target / key).open()]
        host = [json.loads(line) for line in (args.host / key).open()]
        recorded = json.loads((args.recorded / f"recorded-f04-{seed}.json").read_text())
        host_selection = [row.get("replay_selection") for row in host]
        nx_selection = [row.get("replay_selection") for row in nx]
        if not any(value and value[0] == 2 for value in host_selection):
            raise ValueError(f"F04 {seed} did not exercise Learned selection")
        if host_selection != nx_selection:
            raise ValueError(f"F04 {seed} supervisor replay differs")
        choices = Counter(value[0] for value in nx_selection if value)
        summaries[seed] = dict(host_native=replay_compare(host, nx), recorded=replay_compare(recorded, nx),
                              replay_supervisor=dict(choices))
    checks = [seed[key] for seed in summaries.values() for key in ("host_native", "recorded")]
    passed = max(runs) <= 1e-4 and all(x["changed_gate_or_identity"] == 0 and
                                       max(x["max_abs"].values()) <= 1e-4 for x in checks)
    result = dict(independent_samples=2851, boundary_samples=6, independent_max_abs=runs,
                  replay=summaries, passed=passed)
    write(args.output, result)
    print(json.dumps(result))
    if not passed:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(required=True)
    for name, action, paths in (
        ("stage", stage, ("evaluation", "following", "output")),
        ("run", run, ("build", "manifest", "inputs", "output")),
        ("paced", paced, ("build", "manifest", "inputs", "output")),
        ("compare", compare, ("host", "target", "recorded", "output")),
    ):
        mode = modes.add_parser(name)
        for path in paths:
            mode.add_argument(path, type=Path)
        if name == "run":
            mode.add_argument("--repeat", type=int, default=3)
            mode.add_argument("--nominal-only", action="store_true")
        if name == "paced":
            mode.add_argument("--count", type=int, default=900)
        mode.set_defaults(action=action)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
