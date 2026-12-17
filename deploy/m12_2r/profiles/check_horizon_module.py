"""Verify the isolated 2K CARLA build and, optionally, the observed readback path."""
import argparse
import hashlib
import json
from pathlib import Path
import re


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1 << 20), b""):
            h.update(part)
    return h.hexdigest()


# Release records are emitted in one stderr write. UE can append the newline
# of its warning after that write. Never join fragments or infer a timestamp.
UE_WARNING = re.compile(
    rb"\[\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}:\d{3}\]\[ *\d+\]"
    rb"Log[A-Za-z0-9_]+: Warning: [^\r\n]+"
)
EVENT = re.compile(rb"(rgb|depth) (\d+) (\d+(?: \d+){4})")


def capture_frames(log):
    records = {"rgb": {}, "depth": {}}
    for raw in log.split(b"\n"):
        prefix, marker, event = raw.removesuffix(b"\r").partition(b"M12_CAPTURE ")
        if not marker:
            continue
        require(not prefix or UE_WARNING.fullmatch(prefix), "unrecognized capture prefix")
        match = EVENT.fullmatch(event)
        require(match, "malformed camera record")
        role = match[1].decode()
        frame = int(match[2])
        stamps = list(map(int, match[3].split()))
        require(stamps[0] > 0 and stamps == sorted(stamps), "invalid camera clocks")
        require(frame not in records[role], f"duplicate {role} capture")
        records[role][frame] = bool(prefix)
    return records


def verify(module, run=None):
    meta = json.loads((module / "manifest.json").read_bytes())
    require(meta["schema"] == "m10-endurance-build-v1", "unexpected module manifest")
    artifact = "libUE4Editor-Carla.so"
    header = "wall_camera_readback.inc"
    sensors = {"rgb": "SceneCaptureCamera.cpp", "depth": "DepthCamera.cpp"}
    for name in (header, *sensors.values(), artifact):
        require(digest(module / name) == meta["generated"][name], f"changed module output {name}")
    require(meta["module_sha256"] == meta["generated"][artifact], "inconsistent module digest")
    body = (module / header).read_bytes()
    flag = b"#define STRATA_WALL_CAMERA_2K 1\n"
    require(body.startswith(flag) and b"Width = 2560, Height = 1536;" in body,
            "missing --wall-camera-2k in generated readback")
    inputs = [v for k, v in meta["inputs"].items() if Path(k).name == header]
    require(inputs == [hashlib.sha256(body[len(flag):]).hexdigest()], "unbound camera input")
    for role, source in sensors.items():
        code = (module / source).read_text()
        require(code.count('GetImageWidth()==WallCamera::Width && GetImageHeight()==WallCamera::Height) '
                           f'WallCamera::Send(*this,GetDataStream(*this),"{role}");') == 1,
                f"missing {role} size and capture guard")
    result = dict(module_sha256=meta["module_sha256"], readback_sha256=meta["generated"][header])
    if run is None:
        return result

    report = json.loads((run / "server-trial.json").read_bytes())
    require(report["executed_artifact_sha256"][meta["module_path"]] == meta["module_sha256"],
            "executed module does not match")
    require("-StrataM12CameraReadback" in report["argv"], "readback not enabled")
    log = (run / "runtime/server.log").read_bytes()
    pairs = (run / "trial/shadow-pairs.jsonl").read_bytes()
    frames = {json.loads(line)["frame"] for line in pairs.splitlines()}
    require(frames and len(frames) == len(pairs.splitlines()), "missing or duplicate trial frames")
    captures = {}
    for role, records in capture_frames(log).items():
        require(records, f"missing {role} captures")
        seen = set(records)
        captures[role] = dict(observed=len(seen), matched=len(frames & seen),
                              unmatched_frames=sorted(frames - seen))
        interleaved = sorted(frame for frame in seen if records[frame])
        if interleaved:
            captures[role]["interleaved_frames"] = interleaved
    # Extra pre-drive captures are expected. Report incomplete evidence even
    # when the run failed for an independent reason.
    result.update(captures=captures, pairs=len(frames), log_sha256=hashlib.sha256(log).hexdigest(),
                  pairs_sha256=hashlib.sha256(pairs).hexdigest())
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", type=Path)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    evidence = verify(args.module, args.run)
    print(json.dumps(evidence, indent=2))
    if any(row["unmatched_frames"] for row in evidence.get("captures", {}).values()):
        raise SystemExit(1)
