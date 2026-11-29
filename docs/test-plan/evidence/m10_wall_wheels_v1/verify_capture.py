"""Verify one sealed Host run, all native camera bytes, and its exclusion chain."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests/integration/perception"))
from check_endurance_archive_v1 import checked_members
from raw_archive_stream_v1 import inspect
from seal_paired_v1 import sha
import tarfile


def verify(archive):
    archive = archive.resolve()
    read = lambda name: json.loads((archive / name).read_bytes())
    meta = read("run-manifest.json")
    checked_members(archive / meta["archive"], meta)
    result_name = "capture/paired/renderer/result.json"
    with tarfile.open(archive / meta["archive"]) as tar:
        raw = json.load(tar.extractfile(result_name))["raw"]
    shards = read("raw-manifest.json")["archives"]
    expected_names = {r["archive"] for r in raw}
    archived_names = [Path(s["original"]).name for s in shards]
    if len(set(archived_names)) != len(shards) or set(archived_names) != expected_names:
        raise ValueError("incomplete or duplicate camera shards")
    for shard, name in zip(shards, archived_names):
        frames = [r for r in raw if r["archive"] == name]
        inspect(archive / shard["archive"], shard, frames=frames)
    exclusion = read("future-exclusion.json")
    previous = archive / exclusion["prior"]
    hashes = set(json.loads(previous.read_bytes())["rgb_sha256"])
    hashes.update(r["rgb_sha256"] for r in raw)
    if (sha(previous) != exclusion["prior_sha256"] or sorted(hashes) != exclusion["rgb_sha256"]
            or exclusion["count"] != len(hashes) or exclusion["new_raw_packets"] != len(raw)
            or exclusion["holdout_access"] is not False):
        raise ValueError("exclusion chain differs from the original images")
    return dict(archive=str(archive.relative_to(ROOT) if archive.is_relative_to(ROOT) else archive), run_members=len(meta["members"]), raw_shards=len(shards),
                verified_bgra_and_rgb=len(raw), excluded_unique_rgb=len(hashes),
                expanded_tar_bytes=sum(s["expanded"]["bytes"] for s in shards),
                run_sha256=meta["sha256"], raw_manifest_sha256=sha(archive / "raw-manifest.json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(verify(parser.parse_args().archive), indent=2))
