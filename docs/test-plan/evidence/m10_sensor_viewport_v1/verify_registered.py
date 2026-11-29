"""Recheck the live correction and all registered per-image reference boxes."""
import argparse
import gzip, hashlib, json
from collections import Counter
from pathlib import Path
from endurance_recording_v1 import RawReader
from quality_shadow_v1 import detector, predict
from quality_latency import unpack
from m10_screen_view_schedules import sites

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "run", type=Path, help="retained runtime directory containing capture/"
)
parser.add_argument(
    "wire", type=Path, help="independently audited native receipt report"
)
parser.add_argument("output", type=Path)
parser.add_argument(
    "--archive", type=Path, help="directory of sealed raw-camera-*.tar.gz files"
)
a = parser.parse_args()
w = a.output
w.mkdir(exist_ok=True, parents=True)
run = a.run / "capture/paired/renderer"
r = json.loads((run / "result.json").read_bytes())
images = {im["frame"]: im for im in r["raw"]}
wire = json.loads(a.wire.read_bytes())
timely = {r["renderer_frame"] for r in wire["frames"] if r["timing"] == "time_eligible"}
if a.archive:
    images = {
        frame: dict(im, archive=im["archive"] + ".gz") for frame, im in images.items()
    }
reader = RawReader(a.archive or run)
counts = Counter()
changes = []
try:
    with detector([0, 1, 3, 5, 7, 9], True, True, True, True) as (model, spec):
        if {
            k: v
            for k, v in r["quality_binding"].items()
            if k
            not in ("quality_edge_consensus_sha256", "quality_edge_detector_sha256")
        } != spec:
            raise ValueError("different underlying registered detector")
        for row in r["inference"]:
            f = row["renderer_frame"]
            old = predict(model, reader.read(images[f]))["detections"]
            new = row["detections"]
            counts[f"{len(old)}->{len(new)}"] += 1
            if old != new:
                changes.append(
                    dict(frame=f, old=old, new=new, native_timely=f in timely)
                )
finally:
    reader.close()
(w / "live-changes.json").write_text(
    json.dumps(
        dict(frames=len(r["inference"]), counts=counts, changes=changes), indent=2
    )
    + "\n"
)
print("live", counts, flush=True)
quality = json.loads((Path(__file__).parent / "repeat/edge-quality.json").read_bytes())
ref = json.loads(
    gzip.decompress(
        Path(
            "docs/test-plan/evidence/m10_quality_pipeline_v4/batch-quality-frames.json.gz"
        ).read_bytes()
    )
)
verified = {}
with detector([0, 1, 3, 5, 7, 9], True, True, True, True, True) as (model, spec):
    if spec != r["quality_binding"]:
        raise ValueError("different live policy")
    for site, folder in sites().items():
        changes = {r["rgb"]: r["after"] for r in quality["sites"][site]["changed"]}
        n = 0
        for img, base in zip(
            json.loads((folder / "images.json").read_bytes())["frames"],
            ref[site],
            strict=True,
        ):
            raw = unpack(folder / "dataset", img["rgb_raw"], 2560, 1536)
            image = model.decode(raw)
            key = hashlib.sha256(image.tobytes()).hexdigest()
            ds, _ = model.predict(image)
            if (
                key != img["rgb_sha256"]
                or key != base["rgb"]
                or ds != changes.get(key, base["base"])
            ):
                raise ValueError((site, key))
            n += 1
        verified[site] = n
        print("identical", site, n, flush=True)
(w / "registered-quality.json").write_text(
    json.dumps(
        dict(exact_images=sum(verified.values()), sites=verified, binding=spec),
        indent=2,
    )
    + "\n"
)
