"""Check the paired Orin CPU experiment and summarize original monotonic timestamps."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from m14_obstacle_replay import require


def orders(mode):
    if mode in ("paired", "process"):
        test = "split" if mode == "paired" else "process"
        for i in range(12):
            case = ["car40-c", "rapid-h"][i % 2]
            for layout in (
                ["shared", test] if (i // 2 + i) % 2 == 0 else [test, "shared"]
            ):
                yield case, layout, [250000, -2500000, 2500000][(i // 2) % 3]
    else:
        # Williams design balances order and first-order carryover per case.
        levels = ["shared", "camera", "native", "io"]
        for i in range(4):
            for case in ("car40-c", "rapid-h"):
                for j in (0, 1, 3, 2):
                    yield case, levels[(i + j) % 4], 250000


def distribution(values):
    data = sorted(values)
    return dict(
        samples=len(data),
        p50_ms=data[math.ceil(0.50 * len(data)) - 1] / 1e6,
        p95_ms=data[math.ceil(0.95 * len(data)) - 1] / 1e6,
        p99_ms=data[math.ceil(0.99 * len(data)) - 1] / 1e6,
        max_ms=data[-1] / 1e6,
    )


def summarize(path, mode, frames):
    records = [json.loads(row) for row in path.read_text().splitlines()]
    expected = list(orders(mode))
    require(len(records) == len(expected), "incomplete comparison")
    for row, key in zip(records, expected, strict=True):
        # The first paired capture encoded the same two layouts as a flag.
        if "layout" not in row:
            require(
                mode == "paired" and type(row.get("split")) is bool, "missing layout"
            )
            row["layout"] = "split" if row["split"] else "shared"
        require(
            (row["case"], row["layout"], row["offset"]) == key,
            "unexpected run order or phase",
        )
    levels = sorted(set(row["layout"] for row in records))
    stamps = {}
    results = {}
    maxima = {}
    for layout in levels:
        maxima[layout] = []
        releases = []
        images = []
        mismatch = 0
        cpus = list(range(8))
        for r in records:
            if r["layout"] != layout:
                continue
            if "pids" in r or mode == "process":
                planner, camera = r["pids"]
                require(
                    planner > 0
                    and camera > 0
                    and (planner != camera) == (layout == "process"),
                    "wrong process placement",
                )
            masks = r["masks"]
            require(
                masks
                == dict(
                    camera=[
                        v for v in cpus if layout not in ("camera", "split") or v != 3
                    ],
                    io=[3] if layout in ("io", "split") else cpus,
                    planner=[2, 7] if layout in ("native", "split") else cpus,
                    cuda_graph=True,
                    provider="CUDAExecutionProvider",
                ),
                "unexpected CPU mask or provider",
            )
            sequence = r["releases"]
            require(len(sequence) == 60 and len(r["images"]) == 43, "incomplete run")
            origin = sequence[0][0]
            for i, (t, w, s, a, d, end, sup, drive, stop) in enumerate(sequence):
                require(
                    t == origin + 50_000_000 * i and t <= w <= s <= a <= d <= end,
                    "release or native clock",
                )
                if drive or stop:
                    require(
                        not (drive and stop) and sup[0] == 1 and d <= t + 10_000_000,
                        "late authority",
                    )
                mismatch += int((drive, stop) != (i < 59, i == 59))
            for i, (t, f, b, feed, inferred, done, decode, stages, boxes) in enumerate(
                r["images"]
            ):
                require(
                    f == frames[i % 6]
                    and t == origin + r["offset"] + 70_000_000 * i
                    and t <= b <= feed <= inferred <= done
                    and 0 < decode <= done - b
                    and 0 < stages[-1] <= inferred - feed,
                    "camera timing",
                )
                require(stamps.setdefault(f, boxes) == boxes, "different detections")
            maxima[layout].append(max(a[4] - a[0] for a in sequence) / 1e6)
            releases.extend(sequence)
            images.extend(r["images"])
        times = [r[4] - r[0] for r in releases]
        results[layout] = dict(
            late=sum(t > 10_000_000 for t in times),
            unexpected_selections=mismatch,
            wake=distribution([r[1] - r[0] for r in releases]),
            serialization=distribution([r[2] - r[1] for r in releases]),
            submit_to_input=distribution([r[3] - r[2] for r in releases]),
            decision=distribution(times),
            reply=distribution([r[5] - r[0] for r in releases]),
            image=distribution([r[5] - r[0] for r in images]),
            late_images=sum(r[5] - r[0] > 70_000_000 for r in images),
        )
    require(len(stamps) == 6, "missing RGB samples")
    # Each block contains all layouts once. Compare only the same block.
    higher = {
        k: sum(x < y for x, y in zip(maxima["shared"], series, strict=True))
        for k, series in maxima.items()
        if k != "shared"
    }
    return dict(
        raw_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        runs=len(records),
        slower_max_vs_shared=higher,
        decision_max_ms=maxima,
        layouts=results,
    )


def live_windows(root, images):
    """Bound the start of detector.feed from the two surrounding NX stamps."""
    index = Path(__file__).resolve().parents[1] / "m14-2-horizon.json"
    result = {}
    for name, expected in json.loads(index.read_bytes()).items():

        def checked(file):
            raw = (root / name / file).read_bytes()
            require(
                hashlib.sha256(raw).hexdigest() == expected["sha256"][file],
                "changed live trace",
            )
            return raw

        frames = json.loads(checked("trial/shadow-transport.json"))
        if name == "w14oh":
            by_frame = {f["frame"]: f for f in frames}
            for item in images:
                require(
                    all(
                        by_frame[item["frame"]][k + "_sha256"] == item[k]
                        for k in ("rgb", "depth")
                    ),
                    "unmatched live image",
                )
        bounds = []
        for row in frames:
            prep, model, decode, total = row["inference_stages_ns"]
            first = row["nx_begin_ns"] + row["rx_to_rgb_ready_ns"]
            last = row["nx_inference_end_ns"] - total
            require(
                0 < first <= last
                and 0 < min(prep, model, decode)
                and prep + model + decode == total,
                "invalid inference bounds",
            )
            bounds.append((first, last, prep, row["frame"]))
        groups = dict(overlap=[], uncertain=[], separate=[])
        missed = []
        for plan in map(json.loads, checked("nx/live-plan.jsonl").splitlines()):
            t, s, d = (plan[k] for k in ("slot", "native_submit_ns", "native_decision"))
            require(t < s <= d, "invalid live decision order")
            # Intersection with [t,s) for every possible start, some, or none.
            possible = [(a, b, f, k) for a, b, f, k in bounds if a < s and t < b + f]
            certain = [(a, b, f, k) for a, b, f, k in possible if b < s and t < a + f]
            key = "overlap" if certain else "uncertain" if possible else "separate"
            groups[key].append(s - t)
            if d - t > 10_000_000:
                missed.append(
                    dict(
                        submit_ms=(s - t) / 1e6,
                        decision_ms=(d - t) / 1e6,
                        possible_feed=[
                            dict(
                                frame=k,
                                earliest_ms=(a - t) / 1e6,
                                latest_ms=(b - t) / 1e6,
                                duration_ms=f / 1e6,
                            )
                            for a, b, f, k in possible
                        ],
                    )
                )
        result[name] = dict(
            submit={k: distribution(v) if v else None for k, v in groups.items()},
            late=missed,
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--live", type=Path, help="root containing the six original runs"
    )
    args = parser.parse_args()
    images = json.loads((args.folder / "images.json").read_text())
    frames = [i["frame"] for i in images]
    require(len(set(frames)) == len(frames) == 6, "different frame count")
    for item in images:
        for key in ("rgb", "depth"):
            file = args.folder / (str(item["frame"]) + "-" + key + ".bgra")
            require(
                hashlib.sha256(file.read_bytes()).hexdigest() == item[key],
                "changed exposure",
            )
    summary = {
        mode: summarize(args.folder / (mode + ".jsonl"), mode, frames)
        for mode in ("paired", "individual", "process")
    }
    if args.live:
        summary["live"] = live_windows(args.live, images)
    print(json.dumps(dict(images=images, **summary), indent=2, allow_nan=False))
