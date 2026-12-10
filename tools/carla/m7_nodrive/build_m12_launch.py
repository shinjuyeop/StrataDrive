#!/usr/bin/env python3
"""Build the pinned UE Launch overlay that pairs frame lead with cleanup ownership."""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess

from build_endurance import sha, stopped
from build_m12_vulkan_timing import replace

BASELINE = "dacb6a821b92768a4ce38e3f2188e11b16e2e6f41d39ab7988f0c2ea831054f8"
LAUNCH_SOURCE = "c1867a5dff23194ad3fb3009d2441ca2953392e070bdce39597392a7938afd05"
CLEANUP = """
#include <dlfcn.h>
namespace {
void StrataDestroyFrameCleanup(void* Cleanup) {
    delete static_cast<FPendingCleanupObjects*>(Cleanup);
}
FPendingCleanupObjects* StrataDelayFrameCleanup(FPendingCleanupObjects* Cleanup) {
    using Delay = void* (*)(void*, void (*)(void*));
    static const auto Route = reinterpret_cast<Delay>(dlsym(RTLD_DEFAULT, "StrataM12DelayFrameCleanup"));
    return Route ? static_cast<FPendingCleanupObjects*>(Route(Cleanup, &StrataDestroyFrameCleanup)) : Cleanup;
}
}
"""


def build(engine, installed, output):
    source = engine / "Source"
    launch = source / "Runtime/Launch/Private/LaunchEngineLoop.cpp"
    if sha(installed) != BASELINE or sha(launch) != LAUNCH_SOURCE:
        raise ValueError("unexpected UE Launch source or executable")
    dev = engine / "Intermediate/Build/Linux/B4D820EA/UE4Editor/Development"
    unity = dev / "Launch/Module.Launch.cpp"
    response = Path(str(unity) + ".o.rsp")
    link_script = dev / "Link-UE4Editor.link.sh"
    link = shlex.split(next(line for line in link_script.read_text().splitlines() if "-Wl,@" in line))
    link_ref = next(arg for arg in link if arg.startswith("-Wl,@"))
    link_response = Path(link_ref[5:])
    output.mkdir()
    patched = output / launch.name
    anchor = "void FEngineLoop::Tick()\n{"
    text = replace(launch.read_text(), anchor, CLEANUP + "\n" + anchor)
    anchor = "PendingCleanupObjects = GetPendingCleanupObjects();"
    patched.write_text(replace(text, anchor, "PendingCleanupObjects = StrataDelayFrameCleanup(GetPendingCleanupObjects());"))
    local = output / unity.name
    local.write_text(replace(unity.read_text(), str(launch), str(patched)))
    obj = str(local) + ".o"
    args = shlex.split(response.read_text())
    args[args.index("-o") + 1] = obj
    args[args.index(str(unity))] = str(local)
    args = [f"-MF{local}.d" if arg.startswith("-MF") else "-g0" if arg == "-gdwarf-4" else arg for arg in args]
    compile_command = [link[0], *args]
    local_response = output / link_response.name
    local_response.write_text(replace(link_response.read_text(), str(unity) + ".o", obj))
    link[link.index(link_ref)] = "-Wl,@" + str(local_response)
    link[link.index("-o") + 1] = str(output / installed.name)
    for name, command in (("compile", compile_command), ("link", link)):
        with (output / f"{name}.log").open("w") as log:
            subprocess.run(command, cwd=source, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
    shutil.copy2(installed, output / "original")
    inputs = (Path(__file__), installed, launch, unity, response, link_script, link_response, Path(link[0]))
    manifest = dict(original_sha256=BASELINE, executable_sha256=sha(output / installed.name),
                    inputs={str(path): sha(path) for path in inputs}, compile=compile_command, link=link)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true")
    mode.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    engine = args.engine.resolve() / "Engine"
    installed = engine / "Binaries/Linux/UE4Editor"
    output = args.output.resolve()
    if not (args.install or args.restore):
        build(engine, installed, output)
        return
    stopped()
    candidate = json.loads((output / "manifest.json").read_text())["executable_sha256"]
    before, after = (candidate, BASELINE) if args.restore else (BASELINE, candidate)
    replacement = output / ("original" if args.restore else installed.name)
    if sha(installed) != before or sha(replacement) != after:
        raise ValueError("installed or staged UE executable hash mismatch")
    temporary = installed.with_suffix(".m12-launch-new")
    shutil.copy2(replacement, temporary)
    stopped()
    temporary.replace(installed)
    print(json.dumps(dict(executable_sha256=sha(installed), restored=args.restore)))


if __name__ == "__main__":
    main()
