"""Replay the joined camera measurements from both sealed Host runs."""

from bisect import bisect_left
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "tools"))
from m10_camera_phase_report import summarize
from m10_summarize_latency import distribution


def read(path):
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == ".gz" else data)


def verify_case(folder, small):
    retained = read(folder / "retention.json")
    archive = ROOT / retained["local_archive"] / "run.tar.gz"
    with archive.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(2**20), b""):
            digest.update(block)
    assert digest.hexdigest() == next(
        a["sha256"] for a in retained["archives"] if a["archive"] == archive.name
    )
    with tarfile.open(archive, "r|gz") as bundle:
        data = {
            entry.name: bundle.extractfile(entry).read()
            for entry in bundle
            if entry.name
            in (
                "capture/paired/renderer/result.json",
                "renderer.log",
                "server.json",
                "capture/native.json",
                "capture/native-wall.csv",
                "capture/native-drive-fault.json",
            )
        }
    result = json.loads(data["capture/paired/renderer/result.json"])
    server = json.loads(data["server.json"])
    log = data["renderer.log"].decode(errors="replace")
    rows, summary = summarize(result, io.StringIO(log))
    assert rows == read(folder / "camera-phases.json.gz")
    assert summary == read(folder / "camera-summary.json")
    allocations = re.findall(
        r"Reallocating scene render targets to support (\d+x\d+)", log
    )
    assert allocations and allocations[-1] == "2560x1536"
    assert ("-ResX=320" in server["argv"]["renderer"]) == small
    assert ("-ResY=180" in server["argv"]["renderer"]) == small
    assert all("-ResX=" not in arg for arg in server["argv"]["owner"])
    assert {(r["width"], r["height"]) for r in result["raw"]} == {(2560, 1536)}
    assert not result["perception_publications"]
    freeze = gzip.decompress((folder / "freeze.json.gz").read_bytes())
    assert (
        hashlib.sha256(freeze).hexdigest()
        == read(folder / "case.json")["freeze_sha256"]
        == server["freeze_sha256"]
    )
    assert result["quality_binding"] == json.loads(freeze)["candidate"]
    audit = read(folder / "paired-audit.json")
    replay = read(folder / "physical-replay.json")
    assert replay["receipts"] == 6000
    if small:
        assert audit == {
            "status": "FAIL",
            "error": "original native physical acceptance",
        }
        assert replay["exact"] is False
        native = json.loads(data["capture/native.json"])
        fault = json.loads(data["capture/native-drive-fault.json"])
        assert native["first_fault"] == "wall execution deadline"
        assert (
            int(replay["first_difference"][0]["original"]["now"])
            == fault["observed_ns"]
        )
        wall = csv.DictReader(io.StringIO(data["capture/native-wall.csv"].decode()))
        boundary = [r for r in wall if r["slot"] in ("3614", "3615")]
        slot = {int(r["owner"]): r for r in boundary if r["slot"] == "3614"}
        assert slot[6]["start_ns"] == slot[7]["start_ns"] == "0"
        assert (
            int(slot[6]["deadline_ns"])
            <= int(slot[6]["detected_ns"])
            < fault["observed_ns"]
        )
        assert slot[6]["detected_ns"] == slot[7]["detected_ns"]
        assert int(slot[5]["end_ns"]) > int(slot[5]["release_ns"]) + 2_000_000
        calls = sorted(
            (int(r["start_ns"]), r)
            for r in boundary
            if int(r["owner"]) in (5, 6, 7) and int(r["start_ns"])
        )
        inputs = [f"{slot[5]['release_ns']} {slot[6]['detected_ns']}"]
        inputs += [
            f"{r['owner']} {int(r['slot']) - 3614} {start} {r['end_ns']}"
            for start, r in calls
        ]
        with TemporaryDirectory() as tmp:
            binary = Path(tmp) / "watch-replay"
            subprocess.run(
                [
                    "c++",
                    "-std=c++17",
                    "-Isimulation/runtime",
                    "-Ivecu/common",
                    HERE / "watch_replay.cpp",
                    "simulation/runtime/m4_execution_watch.cpp",
                    "vecu/common/periodic_task.cpp",
                    "-o",
                    binary,
                ],
                cwd=ROOT,
                check=True,
            )
            subprocess.run(
                [binary], text=True, input="\n".join(inputs) + "\n", check=True
            )
    else:
        assert (
            audit["status"] == "PASS_DIAGNOSTIC_CASE_ONLY"
            and audit["accepted_perception_results"] == 0
        )
        assert replay["exact"] and audit["physical"]["receipts"] == 6000
    assert (
        retained["readback"]["cap"] == "100"
        and retained["readback"]["restored"] == 13947
    )
    return (
        result["session"]["calibration_sha256"],
        result["quality_binding"],
        allocations[0],
    )


def instant_stream(folder):
    phases = {row["frame"]: row for row in read(folder / "camera-phases.json.gz")}
    polls = [row["observed_wall_ns"] for row in read(folder / "native-reads.json.gz")]
    boxes, first_poll = [], []
    for frame in read(folder / "frames.json.gz"):
        clocks = phases[frame["renderer_frame"]]
        saved = clocks["callback"] - clocks["send"]
        finished = frame["end_ns"] - saved
        boxes.append(finished - frame["original_acquisition_ns"])
        index = bisect_left(polls, finished)
        if index < len(polls):
            first_poll.append(polls[index] - frame["original_acquisition_ns"])
    return dict(
        boxes=distribution(boxes),
        first_poll=distribution(first_poll),
        polls_within_100ms=sum(age < 100_000_000 for age in first_poll),
        frames_without_later_poll=len(boxes) - len(first_poll),
    )


if __name__ == "__main__":
    initial = verify_case(HERE / "standard", False)
    changed = verify_case(HERE / "small-window", True)
    assert initial[:2] == changed[:2]
    assert initial[2] != changed[2], "renderer viewport change was not observed"
    print(
        f"Validated two sealed runs. Initial render targets {initial[2]} and {changed[2]}."
    )

    failed = HERE / "small-window"
    first_fault = int(
        read(failed / "physical-replay.json")["first_difference"][0]["original"]["now"]
    )
    duration = first_fault - read(failed / "timing.json")["native"]["start_wall_ns"]
    for name in ("standard", "small-window"):
        folder = HERE / name
        initial = read(folder / "timing.json")["native"]["start_wall_ns"]
        rows = read(folder / "camera-phases.json.gz")
        before = distribution(
            r["callback"] - r["reply"]
            for r in rows
            if initial <= r["reply"] <= r["callback"] < initial + duration
        )
        print(name, "before protection", before)
        print(name, json.dumps(instant_stream(HERE / name)))
