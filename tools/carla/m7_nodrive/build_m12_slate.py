#!/usr/bin/env python3
"""Size UE Slate's draw-buffer ring for the M12 frame lead."""
import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess

from build_endurance import sha, stopped
from build_m12_vulkan_timing import replace

BASELINE = "cffe7fc05565e95cb9c5dfdc666fe3d506faa41485ed503e0e4ea94d08e0ca4e"
HEADER = "6be82ce2a677dbc1b366da5f5dafa53cf966be5bc34bb5c848e78eb564b8be49"
MODULE = "libUE4Editor-SlateRHIRenderer.so"


def build(engine, installed, output):
    source = engine / "Source"
    original_header = source / "Runtime/SlateRHIRenderer/Private/SlateRHIRenderer.h"
    if sha(installed) != BASELINE or sha(original_header) != HEADER:
        raise ValueError("unexpected Slate renderer binary or source")
    dev = engine / "Intermediate/Build/Linux/B4D820EA/UE4Editor/Development"
    unity = dev / "SlateRHIRenderer/Module.SlateRHIRenderer.cpp"
    response = Path(str(unity) + ".o.rsp")
    link_script = dev / f"Link-{MODULE}.link.sh"
    link = shlex.split(next(line for line in link_script.read_text().splitlines() if "-Wl,@" in line))
    link_ref = next(arg for arg in link if arg.startswith("-Wl,@"))
    link_response = Path(link_ref[5:])
    output.mkdir()
    changed_header = output / original_header.name
    # Four outstanding frame fences plus the next draw and the current Slate draw.
    changed_header.write_text(replace(original_header.read_text(), "const uint32 NumDrawBuffers = 3;",
                                      "const uint32 NumDrawBuffers = 6;"))
    unity_text = unity.read_text()
    inputs = [Path(__file__), installed, original_header, unity, response, link_script, link_response, Path(link[0])]
    includes = re.findall(r'#include "([^"]+)"', unity_text)
    updated = 0
    for name in includes:
        path = Path(name)
        inputs.append(path)
        text = path.read_text()
        anchor = '#include "SlateRHIRenderer.h"'
        if anchor in text:
            staged = output / path.name
            staged.write_text(replace(text, anchor, f'#include "{changed_header}"'))
            unity_text = replace(unity_text, name, str(staged))
            updated += 1
    if updated != 4:
        raise ValueError("Slate renderer header usage changed")
    local = output / unity.name
    local.write_text(unity_text)
    obj = str(local) + ".o"
    args = shlex.split(response.read_text())
    pch = next(i for i, arg in enumerate(args) if "/SharedPCH.Engine." in arg)
    if args[pch - 1] != "-include":
        raise ValueError("unexpected Slate shared PCH option")
    del args[pch - 1:pch + 1]
    shared_header = source / "Runtime/Engine/Public/EngineSharedPCH.h"
    args.extend(("-include", str(shared_header)))
    inputs.append(shared_header)
    args[args.index("-o") + 1] = obj
    args[args.index(str(unity))] = str(local)
    args = [f"-MF{local}.d" if arg.startswith("-MF") else "-g0" if arg == "-gdwarf-4" else arg for arg in args]
    compile_command = [link[0], *args]
    link_copy = output / link_response.name
    link_copy.write_text(replace(link_response.read_text(), str(unity) + ".o", obj))
    link[link.index(link_ref)] = "-Wl,@" + str(link_copy)
    link[link.index("-o") + 1] = str(output / MODULE)
    for name, command in (("compile", compile_command), ("link", link)):
        with (output / f"{name}.log").open("w") as log:
            subprocess.run(command, cwd=source, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
    shutil.copy2(installed, output / "original")
    manifest = dict(original_sha256=BASELINE, module_sha256=sha(output / MODULE), buffer_count=6,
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
    installed = engine / "Binaries/Linux" / MODULE
    output = args.output.resolve()
    if not (args.install or args.restore):
        build(engine, installed, output)
        return
    stopped()
    candidate = json.loads((output / "manifest.json").read_text())["module_sha256"]
    before, after = (candidate, BASELINE) if args.restore else (BASELINE, candidate)
    replacement = output / ("original" if args.restore else MODULE)
    if sha(installed) != before or sha(replacement) != after:
        raise ValueError("installed or staged Slate renderer hash mismatch")
    temporary = installed.with_suffix(".m12-slate-new")
    shutil.copy2(replacement, temporary)
    stopped()
    temporary.replace(installed)
    print(json.dumps(dict(module_sha256=sha(installed), restored=args.restore)))


if __name__ == "__main__":
    main()
