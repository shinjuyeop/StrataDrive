"""Stage the 891 M10 RGB images and score single-view predictions with M10 GT."""

import argparse
from collections import Counter
import json
from pathlib import Path

from physical_ai.perception.model_diagnostics_v1 import strict_matching


def sites():
    from m10_screen_view_schedules import prior, sites as original

    return {name: path for name, path in original().items() if name not in prior.DEV}


def read(path):
    return json.loads(path.read_text())


def stage(folder):
    folder.mkdir()
    samples = []
    for name, path in sites().items():
        frames = read(path / "images.json")["frames"]
        if len(frames) != 81:
            raise ValueError(f"bad registered denominator: {name}")
        for frame in frames:
            blob = frame["rgb_raw"]
            source = path / "dataset" / blob["path"]
            filename = f"{len(samples):04d}.bgra.z"
            if not source.is_file() or source.stat().st_size != blob["stored_bytes"]:
                raise ValueError("archived payload missing")
            (folder / filename).symlink_to(source.resolve())
            samples.append(dict(file=filename, trial=name, scene=frame["scene"], frame=frame["frame"],
                                source_ns=frame["source_ns"], sha256=blob["sha256"],
                                encoding="zlib-1", stored_sha256=blob["stored_sha256"], recorded=[]))
    if len(samples) != 891:
        raise ValueError("bad full M10 denominator")
    (folder / "samples.json").write_text(json.dumps(samples, indent=2) + "\n")


def score(host, target, output):
    from run_resolution_v2 import quality

    expected = {}
    for name, path in sites().items():
        images = read(path / "images.json")["frames"]
        truths = read(path / "evaluation-only-gt.json")["frames"]
        scenes = read(path / "benchmark.json")["scenes"]
        for image, truth, scene in zip(images, truths, scenes, strict=True):
            if not image["scene"] == truth["scene"] == scene["scene"]:
                raise ValueError("evaluation identity")
            expected[(name, image["frame"])] = (image, truth, scene)

    def evaluate(path):
        rows, matched = [], {}
        index = set()
        for prediction in read(path)["frames"]:
            identity = (prediction["trial"], prediction["frame"])
            image, gt, scene = expected[identity]
            if (identity in index or image["rgb_raw"]["sha256"] != prediction["source"]
                    or image["rgb_sha256"] != prediction["rgb"]):
                raise ValueError("prediction source integrity")
            index.add(identity)
            detections = [dict(class_id=c, score=s, box=[x / 4 for x in b])
                          for c, s, b in prediction["detections"]]
            rows.append((scene, gt, detections, True, False, None))
            _, _, match = strict_matching(detections, gt["objects"])
            matched[identity] = {i: gt["objects"][i]["class_id"] for i in match}
        if index != expected.keys():
            raise ValueError("quality comparison needs all registered frames")
        report = quality(rows)
        del report["records"], report["admitted_micro"]
        return report, matched

    baseline, original = evaluate(host)
    candidate, optimized = evaluate(target)
    lost = Counter(c for key in original for i, c in original[key].items() if i not in optimized[key])
    gained = Counter(c for key in optimized for i, c in optimized[key].items() if i not in original[key])
    report = dict(host=baseline, nx=candidate, lost_matches=dict(lost), gained_matches=dict(gained))
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: {"micro": v["micro"], "gates": v["gates"]} for k, v in
                      (("host", baseline), ("nx", candidate))}), "lost", dict(lost), "gained", dict(gained))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="action", required=True)
    p = modes.add_parser("stage")
    p.add_argument("folder", type=Path)
    p = modes.add_parser("score")
    for name in ("host", "target", "output"):
        p.add_argument(name, type=Path)
    args = cli.parse_args()
    if args.action == "stage":
        stage(args.folder)
    else:
        score(args.host, args.target, args.output)


if __name__ == "__main__":
    main()
