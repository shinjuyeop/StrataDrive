"""Check the 960 camera evidence without conferring any planning or physical credit."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

from audit_camera_shadow import exposures
from nx_metric_shadow import NativeMetricShadow


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_divider(history, count):
    """Check the recorded proposal lineage. Pixel geometry needs a native replay."""
    require(len(history) == count, "incomplete divider history")
    previous = None
    for index, scene in enumerate(history, 1):
        require(scene and scene["accepted"] and not scene["detector_empty"] and
                len(scene["tracks"]) == 1 and scene["status"] == scene["corridor"]["status"] == 0,
                "missing isolated divider observation")
        track = scene["tracks"][0]
        require(track["class_id"] == 2 and track["observations"] == index and
                track["reason"] == 1 and track["status"] == 0 and track["frame"] == scene["frame"] and
                track["source_ns"] == scene["source_ns"], "inconsistent divider identity")
        if previous:
            require(track["id"] == previous["id"] and track["frame"] > previous["frame"] and
                    0 < track["source_ns"] - previous["source_ns"] <= 150_000_000,
                    "changed divider or stale input")
            a, b = previous["box"], track["box"]
            if index == 2:
                require(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3] and
                        math.dist(previous["world_m"], track["world_m"]) <= .25, "divider mismatch")
            else:
                require(b[0] < a[0] and b[1] < a[1] and b[2] > a[2] and b[3] > a[3],
                        "outer box does not enclose the verified inner box")
        previous = track


def check_strip(scene, current, prior, earlier=None, initial=None):
    require(prior and len(prior.get("tracks", [])) in (1, 2), "missing prior surface observation")
    old = prior["tracks"][0]
    count = {6: 1, 7: 2, 12: 3}.get(current["reason"])
    require(count is not None, "unknown surface reason")
    if count > 1:
        require(len(prior["tracks"]) == 1 and prior["accepted"] and prior["status"] == 0
                and prior["corridor"]["status"] == 0 and old["observations"] == count,
                "divider must follow one isolated track")
        if old["reason"] == 1:
            check_divider([initial, earlier, prior][-count:], count)
        else:
            require(prior["detector_empty"] and old == current, "changed divider after detection loss")
    if len(prior["tracks"]) == 2:
        # Both tracks must have survived the overlap as separate envelopes.
        # Pixel continuity is checked by replaying the original depth pairs.
        tail = prior["tracks"][1]
        a, b = old["box"], tail["box"]
        require(earlier and len(earlier["tracks"]) == 1 and earlier["detector_empty"]
                and earlier["tracks"][0]["reason"] == 6
                and dict(earlier["tracks"][0], reason=4) == tail
                and earlier["frame"] < prior["frame"] and earlier["source_ns"] < prior["source_ns"]
                and not prior["detector_empty"] and prior["status"] == prior["corridor"]["status"] == 0
                and old["id"] != tail["id"] and old["reason"] == 1
                and prior["source_ns"] < tail["expires_ns"] <= scene["source_ns"]
                and prior["source_ns"] - tail["source_ns"] <= 150_000_000
                and a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
                and math.dist(old["world_m"], tail["world_m"]) <= .25,
                "unproven overlap or unexpired prior track")
    require(scene["accepted"] and scene["detector_empty"] and scene["status"] == 0
            and scene["corridor"]["status"] == 0 and scene["corridor"]["first_obstacle_m"] is None
            and len(scene["tracks"]) == 1, "side surface without clear, empty detector scene")
    require(current["class_id"] == 2
            and current["observations"] == count and current["status"] == 2
            and current["latest"] is None and old["reason"] in (1, current["reason"])
            and (old["reason"] == current["reason"] or (old["status"] == 0 and old["frame"] == prior["frame"]
                                       and old["source_ns"] == prior["source_ns"]))
            and prior["frame"] < scene["frame"] and current["frame"] <= prior["frame"]
            and current["source_ns"] <= prior["source_ns"] < scene["source_ns"] < current["expires_ns"]
            and scene["source_ns"] - current["source_ns"] <= 150_000_000,
            "surface evidence changed the original observation")
    for key in ("id", "class_id", "frame", "source_ns", "expires_ns", "observations",
                "box", "confidence", "range_m", "world_m", "sigma_position_m", "extent"):
        require(old[key] == current[key], "replaced original track " + key)


def check_prefetched_plan(native):
    steps = []
    first = native.snapshot(reuse=True, trace=SimpleNamespace(mark=steps.append))
    require(first is not None and "prefetched" in steps and "plan_sent" not in steps,
            "missing prefetched PLAN")
    # No intervening LOC. Include the frozen sample index and owner as well
    # as the complete native result, before projection onto the wall clock.
    require(first == native.snapshot(), "prefetched PLAN differs from direct query")
    return first


def audit(trial, reconstruction=None, executable=None, retain_limit=None, *, check_prefetch=False,
          check_shared_depth=False):
    rows = exposures(trial)
    transport = json.loads((trial / "shadow-transport.json").read_text())
    folder = reconstruction if reconstruction else trial / "detection-pairs"
    files = set(folder.glob("*.bgra"))
    if reconstruction:
        require(executable and files, "reconstruction requires a native replay and rendered frames")
    if retain_limit is not None:
        require(not reconstruction and type(retain_limit) is int and 0 <= retain_limit <= 16,
                "retention applies only to original evidence, with a limit in 0..16")
    recorded, retained, counts, windows = {}, {}, Counter(), []
    initial = earlier = prior = None
    for index, (row, reply) in enumerate(zip(rows, transport, strict=True)):
        n = row["frame"]
        require((reply["frame"], reply["source_ns"]) == (n, row["source_ns"]) and
                row["run"] == rows[0]["run"] and (row["width"], row["height"]) == (960, 576),
                "unmatched camera evidence")
        for kind in ("rgb", "depth"):
            require(row[kind + "_sha256"] == reply[kind + "_sha256"], "camera digest mismatch")
        scene = reply["nx_metric"]
        if scene.get("accepted"):
            require((scene["frame"], scene["source_ns"]) == (n, row["source_ns"]), "stale scene")
            for track in scene["tracks"]:
                counts[track["reason"]] += 1
                if track["reason"] in (6, 7, 12):
                    require(not reply["detections"], "detected object in side-only scene")
                    check_strip(scene, track, prior, earlier, initial)
        initial, earlier, prior = earlier, prior, scene if scene.get("accepted") else None
        recorded[n] = reply
        if (folder / f"{n}-depth.bgra") not in files:
            continue
        if not index or rows[index - 1]["frame"] not in retained:
            windows.append([])
        windows[-1].append(n)
        digests = {}
        for kind in ("rgb", "depth"):
            path = folder / f"{n}-{kind}.bgra"
            require(path in files and path.stat().st_size == 960 * 576 * 4, "missing or partial image")
            files.remove(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if not reconstruction:
                require(digest == row[kind + "_sha256"], "retained image digest mismatch")
            digests[kind] = digest
        retained[n] = digests
    if reconstruction:
        files -= {folder / f"{n}-semantic_segmentation.bgra" for n in retained}
    require(not files, "orphan camera data")
    if retain_limit is not None:
        # Reconstruct the union of windows independently of the capture queue.
        expected = {row["frame"] for i, reply in enumerate(transport) if reply["detections"]
                    for row in rows[max(0, i - 1):i + 3]}
        require(list(retained) == (sorted(expected)[-retain_limit:] if retain_limit else []),
                "incomplete or unexpected detection window")
    result = dict(source="reconstruction" if reconstruction else "original", frames=len(rows),
                  detection_frames=sum(bool(r["detections"]) for r in transport),
                  recorded_track_reasons=dict(counts), pairs=retained)
    if check_prefetch:
        require(executable and retained and not reconstruction, "PLAN comparison requires original pairs and native replay")
    if check_shared_depth:
        require(check_prefetch, "shared depth comparison requires PLAN comparison")
    if not executable or not retained:
        return result

    # Keep the original localization stream. Never bridge a gap in saved
    # exposures with an invented empty image or a previous depth buffer.
    replayed = {}
    for window in windows:
        inputs = trial, folder, rows[0]["run"], recorded, window, executable
        expected = replay_window(*inputs, check_prefetch=check_prefetch)
        if check_shared_depth:
            mapped = replay_window(*inputs, check_prefetch=True, shared_depth=True)
            require(expected == mapped, "shared depth changed native verdict or PLAN")
        replayed.update(expected)
    require(list(replayed) == list(retained), "incomplete replay")
    result["offline_replay"] = {n: dict(corridor=scene["corridor"]["status"], tracks=scene["tracks"])
                                for n, (scene, _) in replayed.items()}
    if check_shared_depth:
        result["shared_depth_matched"] = len(replayed)
    if check_prefetch:
        result["prefetched_plans_matched"] = len(replayed)
    return result


def replay_window(trial, folder, run, recorded, window, executable, *, check_prefetch=False, shared_depth=False):
    native = NativeMetricShadow(executable, prefetch_plan=check_prefetch, shared_depth=shared_depth)
    replayed = {}
    initial = earlier = prior = None
    try:
        with (trial / "localization-sensors.jsonl").open() as stream:
            for line in stream:
                meta = json.loads(line)
                n = meta["frame"]
                if n > window[-1]:
                    break
                require(meta["run"] == run and n not in replayed, "wrong replay owner or duplicate")
                if n < window[0]:
                    native.push(meta, overlapping=True)
                    continue
                require(n in window, "unexpected replay frame")
                depth = (folder / f"{n}-depth.bgra").read_bytes()
                scene = native.ingest(meta, recorded[n], depth, overlapping=True)
                require(scene["accepted"] and scene["frame"] == n, "native replay did not accept pair")
                plan = check_prefetched_plan(native) if check_prefetch else None
                for track in scene["tracks"]:
                    if track["reason"] in (6, 7, 12):
                        check_strip(scene, track, prior, earlier, initial)
                replayed[n] = scene, plan
                initial, earlier, prior = earlier, prior, scene
    finally:
        native.close()
    return replayed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--reconstruction", type=Path, help="separate re-rendered data, never counted as original")
    parser.add_argument("--metric-executable", type=Path)
    parser.add_argument("--check-prefetch", action="store_true",
                        help="compare each prefetched PLAN to a fresh query on the same original inputs")
    parser.add_argument("--check-shared-depth", action="store_true",
                        help="also replay through the shared slot and compare full native replies")
    parser.add_argument("--retain-detection-pairs", type=int, help="verify the configured window limit")
    args = parser.parse_args()
    print(json.dumps(audit(args.trial, args.reconstruction, args.metric_executable,
                           args.retain_detection_pairs, check_prefetch=args.check_prefetch,
                           check_shared_depth=args.check_shared_depth), indent=2, allow_nan=False))
