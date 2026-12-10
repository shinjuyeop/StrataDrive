#!/usr/bin/env python3
"""Build a VulkanRHI timing overlay from the pinned Linux editor inputs."""
import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from build_endurance import sha, stopped

BASELINE = "b7d2a16dfb2349829be4d1d48beb48cbaffff8a640be4114e1e3c75451d26f7c"
POINTS = {
    "VulkanMemory.cpp": (
        "0c59c0e9153be4baab522b3ffc6a7fab9e7a9fde207e485e9ad4ae6725eda6c9",
        {"bool FFenceManager::WaitForFence(FFence* Fence, uint64 TimeInNanoseconds)": "gpu_fence"},
    ),
    "VulkanViewport.cpp": (
        "fe6b088611dcfe6ca16ae8df7ee5d32380ee068e3ea8c595441701eb5e90fcad",
        {
            "void FVulkanViewport::WaitForFrameEventCompletion()": "viewport_fence",
            "bool FVulkanViewport::Present(FVulkanCommandListContext* Context, FVulkanCmdBuffer* CmdBuffer, FVulkanQueue* Queue, FVulkanQueue* PresentQueue, bool bLockToVsync)": "viewport_present",
        },
    ),
    "VulkanQueue.cpp": (
        "e222d6f904218dd497c674ee74a03e38fa3b03793426d786f974aa0386fbf37e",
        {"void FVulkanQueue::Submit(FVulkanCmdBuffer* CmdBuffer, uint32 NumSignalSemaphores, VkSemaphore* SignalSemaphores)": "queue_submit"},
    ),
    "VulkanCommands.cpp": (
        "b30ade1ab9f5fb40fdefc0524101d9e85f57d58bcac1392e71d3b2ed3834c61f",
        {"void FVulkanCommandListContext::RHISubmitCommandsHint()": "submit_hint"},
    ),
}


def replace(text, anchor, replacement):
    if text.count(anchor) != 1:
        raise ValueError(f"unexpected number of matches for {anchor}")
    return text.replace(anchor, replacement)


def patch(text, points):
    for signature, phase in points.items():
        match = re.search(re.escape(signature) + r"\n\s*\{", text)
        if match is None:
            raise ValueError(f"missing Vulkan scope {signature}")
        anchor = match.group()
        text = replace(text, anchor, anchor + f'\n\tStrataVulkanScope StrataScope("{phase}");')
    return text


def build(engine, installed, out):
    if sha(installed) != BASELINE:
        raise ValueError("unexpected installed VulkanRHI hash")
    out.mkdir()
    source = engine / "Source"
    private = source / "Runtime/VulkanRHI/Private"
    development = engine / "Intermediate/Build/Linux/B4D820EA/UE4Editor/Development"
    intermediate = development / "VulkanRHI"
    link_recipe = development / "Link-libUE4Editor-VulkanRHI.so.link.sh"
    link_source = next(line for line in link_recipe.read_text().splitlines() if "/clang++" in line)
    link = shlex.split(link_source)
    compiler = link[0]
    header = Path(__file__).with_name("m12_vulkan_timing.hpp")
    generated_header = out / header.name
    shutil.copy2(header, generated_header)
    inputs = [Path(__file__), header, Path(compiler), link_recipe, installed]
    for name, (expected, points) in POINTS.items():
        original = private / name
        if sha(original) != expected:
            raise ValueError(f"unexpected Vulkan source {name}")
        (out / name).write_text(patch(original.read_text(), points))
        inputs.append(original)

    commands = {}
    for unity in sorted(intermediate.glob("Module.VulkanRHI.*.cpp")):
        response = Path(str(unity) + ".o.rsp")
        inputs.extend((unity, response))
        text = unity.read_text()
        inputs.extend(Path(name) for name in re.findall(r'#include "([^"]+)"', text))
        local_unity = out / unity.name
        for name in POINTS:
            text = text.replace(str(private / name), str(out / name))
        local_unity.write_text(f'#include "{generated_header}"\n' + text)
        args = shlex.split(response.read_text())
        shared_pch = next(i for i, arg in enumerate(args) if "/SharedPCH.Engine." in arg)
        if args[shared_pch - 1] != "-include":
            raise ValueError("unexpected VulkanRHI PCH argument")
        del args[shared_pch - 1:shared_pch + 1]
        args[args.index("-o") + 1] = str(local_unity) + ".o"
        args[args.index(str(unity))] = str(local_unity)
        args = ["-g0" if arg == "-gdwarf-4" else arg for arg in args]
        args = [f"-MF{local_unity}.d" if arg.startswith("-MF") else arg for arg in args]
        shared_header = source / "Runtime/Engine/Public/EngineSharedPCH.h"
        args.extend(("-include", str(shared_header)))
        inputs.append(shared_header)
        commands[unity.stem] = [compiler, *args]

    reference = next(arg for arg in link if arg.startswith("-Wl,@"))
    response = Path(reference[5:])
    inputs.append(response)
    link_objects = response.read_text()
    for unity in sorted(intermediate.glob("Module.VulkanRHI.*.cpp")):
        link_objects = replace(link_objects, str(unity) + ".o", str(out / unity.name) + ".o")
    local_response = out / response.name
    local_response.write_text(link_objects)
    link[link.index(reference)] = "-Wl,@" + str(local_response)
    link[link.index("-o") + 1] = str(out / installed.name)

    def run(job):
        name, command = job
        with (out / (name + ".log")).open("w") as log:
            subprocess.run(command, cwd=source, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)

    with ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(run, commands.items()))
    run(("link", link))
    shutil.copy2(installed, out / "original.so")
    manifest = {
        "original_sha256": BASELINE,
        "module_sha256": sha(out / installed.name),
        "inputs": {str(path): sha(path) for path in sorted(set(inputs))},
        "commands": commands | {"link": link},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true")
    mode.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    engine = args.engine.resolve() / "Engine"
    installed = engine / "Binaries/Linux/libUE4Editor-VulkanRHI.so"
    out = args.output.resolve()
    if not (args.install or args.restore):
        build(engine, installed, out)
        return
    stopped()
    manifest = json.loads((out / "manifest.json").read_text())
    instrumented = manifest["module_sha256"]
    before, after = (instrumented, BASELINE) if args.restore else (BASELINE, instrumented)
    replacement = out / ("original.so" if args.restore else installed.name)
    if sha(installed) != before or sha(replacement) != after:
        raise ValueError("installed or staged VulkanRHI hash mismatch")
    temporary = installed.with_suffix(".m12-vulkan-new")
    shutil.copy2(replacement, temporary)
    stopped()
    temporary.replace(installed)
    print(json.dumps({"installed_sha256": sha(installed), "restored": args.restore}))


if __name__ == "__main__":
    main()
