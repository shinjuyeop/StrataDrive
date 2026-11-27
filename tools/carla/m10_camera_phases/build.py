"""Instrument the stock CARLA PixelReader in a private camera unity build."""

import argparse
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"expected one CARLA source anchor {before!r}")
    return source.replace(before, after)


def instrument(header, source):
    header = replace(
        header,
        '#include "CoreGlobals.h"',
        """#include "CoreGlobals.h"
#include <time.h>

namespace StrataCameraPhases {
inline uint64 Now() {
  timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return uint64(t.tv_sec) * 1000000000ULL + uint64(t.tv_nsec);
}
struct Readback {
  uint64 render, copy, flush, query, worker, ready, locked;
};
extern thread_local const Readback *Active;
}""",
    )
    header = replace(
        header,
        "  Sensor.EnqueueRenderSceneImmediate();",
        "  const uint64 CaptureNs = StrataCameraPhases::Now();\n  Sensor.EnqueueRenderSceneImmediate();",
    )
    header = replace(
        header, "[&Sensor, use16BitFormat,", "[&Sensor, CaptureNs, use16BitFormat,"
    )
    header = replace(
        header, "[&Sensor, Frame, Timestamp,", "[&Sensor, CaptureNs, Frame, Timestamp,"
    )
    header = replace(
        header,
        "                Stream.Send(Sensor, BufView);",
        """                const uint64 SendNs = StrataCameraPhases::Now();
                Stream.Send(Sensor, BufView);
                const uint64 EndNs = StrataCameraPhases::Now();
                if (const auto *P = StrataCameraPhases::Active) {
                  UE_LOG(LogCarla, Log, TEXT("M10_CAMERA_V1 %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu"),
                    (uint64)Frame, CaptureNs, P->render, P->copy, P->flush, P->query,
                    P->worker, P->ready, P->locked, SendNs, EndNs);
                }""",
    )
    source = replace(
        source,
        "void FPixelReader::WritePixelsToBuffer(",
        "thread_local const StrataCameraPhases::Readback *StrataCameraPhases::Active = nullptr;\n\nvoid FPixelReader::WritePixelsToBuffer(",
    )
    source = replace(
        source,
        "  check(IsInRenderingThread());",
        """  check(IsInRenderingThread());
  StrataCameraPhases::Readback Phase{};
  Phase.render = StrataCameraPhases::Now();""",
    )
    for line, marker, name in [
        ("  ", "// workaround", "copy"),
        ("    ", 'TRACE_CPUPROFILER_EVENT_SCOPE_STR("query result");', "flush"),
        ("  ", "AsyncTask(ENamedThreads::HighTaskPriority", "query"),
        (
            "    ",
            '{\n      TRACE_CPUPROFILER_EVENT_SCOPE_STR("Wait GPU transfer");',
            "worker",
        ),
        (
            "    ",
            '{\n      TRACE_CPUPROFILER_EVENT_SCOPE_STR("Readback data");',
            "ready",
        ),
    ]:
        source = replace(
            source,
            "\n" + line + marker,
            "\n"
            + line
            + "Phase."
            + name
            + " = StrataCameraPhases::Now();\n"
            + line
            + marker,
        )
    source = replace(
        source,
        "        FuncForSending(LockedData, Size, Offset, ExpectedRowBytes);",
        """        Phase.locked = StrataCameraPhases::Now();
        StrataCameraPhases::Active = &Phase;
        FuncForSending(LockedData, Size, Offset, ExpectedRowBytes);
        StrataCameraPhases::Active = nullptr;""",
    )
    return header, source


def build(parent_file, engine, out):
    parent_file, engine, out = (p.resolve() for p in (parent_file, engine, out))
    parent = json.loads(parent_file.read_text())
    module = Path(parent["module_path"])
    plugin = module.parents[2]
    sensor = plugin / "Source/Carla/Sensor"
    unity = (
        plugin
        / "Intermediate/Build/Linux/B4D820EA/UE4Editor/Development/Carla/Module.Carla.3_of_4.cpp"
    )
    response = parent_file.parent / "module.response"
    original = parent_file.parent / "original.so"
    if (
        sha(response) != parent["generated"][response.name]
        or sha(original) != parent["original_sha256"]
    ):
        raise ValueError("parent build identity")
    out.mkdir(parents=True, exist_ok=False)
    files = [sensor / "PixelReader.h", sensor / "PixelReader.cpp"]
    overlays = []
    for path, text in zip(files, instrument(*(p.read_text() for p in files))):
        (out / path.name).write_text(text)
        overlays.append(
            {
                "type": "file",
                "name": str(path),
                "external-contents": str(out / path.name),
            }
        )
    # The installed baseline predates regenerated UBT unity partitioning.
    recipe = (
        Path(__file__).resolve().parents[3]
        / "docs/test-plan/evidence/m10_readback_v1/build"
    )
    membership = recipe / unity.name
    if (
        sha(membership)
        != json.loads((recipe / "manifest.json").read_text())["generated"][unity.name]
    ):
        raise ValueError("camera unity membership")
    body = membership.read_text()
    members = [
        Path(line.split('"')[1])
        for line in body.splitlines()
        if line.startswith('#include "')
    ]
    (original_camera,) = [
        path for path in members if path.name == "SceneCaptureCamera.cpp"
    ]
    body = replace(body, str(original_camera), str(sensor / "SceneCaptureCamera.cpp"))
    private_unity = out / unity.name
    private_unity.write_text(body)
    overlay = out / "overlay.json"
    overlay.write_text(json.dumps({"version": 0, "roots": overlays}))
    rsp = Path(str(unity) + ".o.rsp")
    args = shlex.split(rsp.read_text())
    args[args.index(str(unity))] = str(private_unity)
    old_obj = args[args.index("-o") + 1]
    obj = out / Path(old_obj).name
    args[args.index("-o") + 1] = str(obj)
    args = [
        ("-MF" + str(out / "module.d")) if arg.startswith("-MF") else arg
        for arg in args
    ]
    index = next(
        i for i, arg in enumerate(args) if arg.endswith("/SharedPCH.UnrealEd.Cpp17.h")
    )
    if args[index - 1] != "-include":
        raise ValueError("unexpected precompiled header recipe")
    shared = engine / "Engine/Source/Editor/UnrealEd/Public/UnrealEdSharedPCH.h"
    del args[index - 1 : index + 1]
    args += ["-include", str(shared)]
    compiler = parent["commands"][0][0]
    compile_cmd = [compiler, *args, "-ivfsoverlay", str(overlay)]
    contents = response.read_text()
    objects = [x for x in shlex.split(contents) if x.endswith(".o")]
    for path in objects:
        expected = parent["inputs"].get(path) or parent["generated"].get(
            Path(path).name
        )
        if sha(path) != expected:
            raise ValueError(f"changed parent object {path}")
    member = next(x for x in objects if Path(x).name == obj.name)
    (out / response.name).write_text(replace(contents, member, str(obj)))
    link = list(parent["commands"][1])
    link[next(i for i, x in enumerate(link) if x.startswith("-Wl,@"))] = "-Wl,@" + str(
        out / response.name
    )
    link[link.index("-o") + 1] = str(out / module.name)
    commands = [compile_cmd, link, ["strip", "--strip-debug", str(out / module.name)]]
    for i, command in enumerate(commands):
        with (out / f"build-{i}.log").open("w") as log:
            subprocess.run(
                command,
                cwd=engine / "Engine/Source",
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=600,
            )
    shutil.copy2(original, out / "original.so")
    inputs = {
        *files,
        parent_file,
        response,
        membership,
        recipe / "manifest.json",
        rsp,
        shared,
        Path(__file__).resolve(),
        Path(compiler),
    }
    inputs.update(Path(p) for p in objects)
    inputs.update(
        Path(line.split('"')[1])
        for line in body.splitlines()
        if line.startswith('#include "')
    )
    manifest = dict(
        schema=parent["schema"],
        original_sha256=sha(original),
        module_path=str(module),
        module_sha256=sha(out / module.name),
        parent_module_sha256=parent["module_sha256"],
        inputs={str(p): sha(p) for p in sorted(inputs)},
        commands=commands,
        generated={
            p.name: sha(p)
            for p in sorted(out.iterdir())
            if p.suffix not in (".d", ".log")
        },
    )
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("parent", "engine", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    build(args.parent, args.engine, args.output)
