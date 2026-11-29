"""Rejoin directly referenced visual packages to the installed, restored Host asset set."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests/integration/perception")]
from m10_audit_wall_visual_samples import original_visuals
from m10_compare_visual_scene import measured


def check(run, trial):
    read = lambda p: json.loads(p.read_bytes())
    server = read(run / "server.json")
    argv = server["argv"]
    owner, renderer = argv["owner"][:3], argv["renderer"][:3]
    if owner != renderer:
        raise ValueError("different engine, project or map")
    retained = read(ROOT / "docs/test-plan/evidence/m10_visual_inspect_v1/parked-comparison-02.json")["packages"]
    plan_path = ROOT / "docs/test-plan/evidence/m10_cuda_resize_v1/cache-manifest.json"
    entries = {x["path"]: x for x in read(plan_path)["entries"]}
    restored = read(trial / "asset-restoration.json")
    installed = read(trial / "cache-install.json")
    if (installed["status"] != "INSTALLED" or restored["status"] != "PASS_ORIGINALS_RESTORED"
            or installed["files"] != len(entries) or restored["restored"] != len(entries)):
        raise ValueError("incomplete physical/renderer asset restoration")
    cap = run / "capture"
    render = read(cap / "paired/renderer/result.json")
    original = original_visuals(read(cap / "events.json"), server["deferred_wall_samples"],
                                read(cap / "result.json")["native_stopped_ns"])
    def inventory(actors):
        packages = {owner[2]}
        for actor in actors:
            measured(actor, packages)
        return packages
    source = {int(event["response"]["receipt"]["frame"]): inventory(sample["actors"])
              for event, sample in original if sample is not None}
    ticks = {r["renderer_frame"]: r["physical_frame"] for r in render["ticks"]}
    matched = 0
    for sample in render["visual_samples"]:
        packages = inventory(sample["actors"])
        if packages != source[ticks[int(sample["frame"])]] or packages != retained.keys():
            raise ValueError("direct package inventories differ")
        matched += 1
    if not matched:
        raise ValueError("missing paired samples")
    for files in retained.values():
        for f in files:
            entry = entries[f["path"]]
            if (entry["bytes"] != f["bytes"] or entry["sha256"] != f["sha256"]
                    or entry["target"] in restored["modified_cache_files"]):
                raise ValueError("registered asset bytes or during-run asset identity changed")
    return dict(scope="Directly named packages and map on both shared Host mounts; sampled exposures.",
                engine=owner[0], project=owner[1], map=owner[2], paired_ticks=matched,
                verified_packages=len(retained), restored_files=restored["restored"],
                cache_manifest_sha256=hashlib.sha256(plan_path.read_bytes()).hexdigest())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("trial", type=Path)
    a = p.parse_args()
    print(json.dumps(check(a.run, a.trial), indent=2))
