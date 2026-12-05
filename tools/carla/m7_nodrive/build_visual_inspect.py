"""Build an isolated read-only visual inspection module from verified parent objects.

No install, external source edits, physics hooks, or authority changes. Existing
build_endurance.py performs guarded baseline install/restoration after compilation.
"""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess

from build_endurance import sha


def patched_port(source, header, parent_folder, generated):
    # The other four sources in this unity use the parent's private headers.
    # Use the same physical files so pragma-once and native ABI stay identical.
    for name, digest in generated.items():
        include = f'#include "{name}"'
        if name.endswith(('.hpp', '.h')) and include in source:
            original = parent_folder/name
            if sha(original) != digest:
                raise ValueError(f'Parent header changed: {original}')
            source = source.replace(include, f'#include "{original}"')
    marker = '#include "Carla.h"'
    assert source.count(marker) == 1
    source = source.replace(marker, marker + '\n#include "' + str(header) + '"')
    before = ('std::string Request(UCarlaEpisode& Episode, const std::string& Input, bool& Tick) {\n'
              '  return RequestImpl(Episode,&Input,Json(),Tick);\n}')
    after = ('std::string Request(UCarlaEpisode& Episode, const std::string& Input, bool& Tick) {\n'
             '  std::string Inspected;\n'
             '  if(StrataM10VisualInspect::Request(Episode,Input,S.Locked,Inspected)) {Tick=false;return Inspected;}\n'
             '  return RequestImpl(Episode,&Input,Json(),Tick);\n}')
    assert source.count(before) == 1
    return source.replace(before, after)


def completed_frame_reader(source, header):
    marker = '  if (Op == TEXT("wall_start")) {'
    if source.count(marker) != 1:
        raise ValueError('expected authenticated session dispatch')
    dispatch = """  if (Op == TEXT("visual_completed")) {
    uint64 Frame=0, Ticket=0;
    if (!FParse::Param(FCommandLine::Get(),TEXT("StrataM10CompletedVisual")) ||
        !S.Native || S.Wall || !S.Work || S.Latched || S.InFlight || S.Staged || S.Queued ||
        !S.Receipt.IsValid() || !S.Receipt->GetBoolField(TEXT("interval_work_valid")) ||
        !Number(J,TEXT("frame"),Frame) || !Number(J,TEXT("ticket"),Ticket) ||
        FCarlaEngine::GetFrameCounter()!=Frame || S.Receipt->GetStringField(TEXT("frame"))!=Dec(Frame) ||
        S.Receipt->GetStringField(TEXT("ticket"))!=Dec(Ticket) ||
        S.Receipt->GetNumberField(TEXT("simulation_end_seconds"))!=Episode.GetElapsedGameTime())
      return Encode(Response(false,TEXT("completed_visual_context")));
    const auto Reading=StrataM10VisualInspect::CompletedActors(Episode,J,S.ActorId);
    if (!Reading.IsValid()) return Encode(Response(false,TEXT("completed_visual_inventory")));
    auto Reply=Response(true,TEXT("completed_visual_read"));
    Reply->SetObjectField(TEXT("visual"),Reading);
    Reply->SetObjectField(TEXT("original_receipt"),S.Receipt);
    Reply->SetBoolField(TEXT("complete_scene_proof"),false);
    return Encode(Reply);
  }
"""
    return source.replace(marker, dispatch + marker).replace(
        '#include "' + str(header.with_name('visual_inspect.hpp')) + '"',
        '#include "' + str(header.with_name('visual_inspect.hpp')) + '"\n#include "' + str(header) + '"')


def main(args):
    own = Path(__file__).resolve().parent
    parent_path = args.parent.resolve()
    parent = json.loads(parent_path.read_text())
    installed = Path(parent['module_path'])
    # This isolated compile reads the verified original backup. Installation
    # and restoration still require exclusive ownership of the shared runtime.
    original = parent_path.parent/'original.so'
    assert sha(original) == parent['original_sha256'], 'verified original module'
    response_path = parent_path.parent / 'module.response'
    assert sha(response_path) == parent['generated']['module.response']
    response = response_path.read_text()
    objects = [Path(x) for x in shlex.split(response) if x.endswith('.o')]
    for path in objects:
        expected = parent['inputs'].get(str(path)) or parent['generated'].get(path.name)
        assert expected and sha(path) == expected, 'parent object changed: ' + str(path)
    old_object, = [p for p in objects if p.name == 'Module.Carla.2_of_4.cpp.o']
    old_folder = old_object.parent
    prior_path = old_folder / 'manifest.json'
    prior = json.loads(prior_path.read_text())
    for name in ('Module.Carla.2_of_4.cpp', 'M7NoDrivePort.cpp'):
        assert sha(old_folder/name) == prior['generated'][name]
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    shutil.copy2(original, out/'original.so')
    shutil.copy2(own/'visual_inspect.hpp', out/'visual_inspect.hpp')
    port = out/'M7NoDrivePort.cpp'
    port.write_text(patched_port((old_folder/port.name).read_text(), out/'visual_inspect.hpp',
                                 old_folder, prior['generated']))
    if args.completed_frames:
        completed = out/'visual_completed.hpp'
        shutil.copy2(own/completed.name, completed)
        port.write_text(completed_frame_reader(port.read_text(), completed))
    if args.wheel_replay:
        if not args.completed_frames:
            raise ValueError('wheel replay requires authenticated completed frames')
        helper = out/'visual_wheels.hpp'
        shutil.copy2(own/helper.name, helper)
        anchor = '#include "' + str(out/'visual_inspect.hpp') + '"'
        dispatch = '  if(StrataM10VisualInspect::Request(Episode,Input,S.Locked,Inspected))'
        export = '    Reply->SetObjectField(TEXT("visual"),Reading);'
        body = port.read_text()
        if any(body.count(v)!=1 for v in (anchor,dispatch,export)):
            raise ValueError('expected completed source and renderer dispatch')
        port.write_text(body.replace(anchor, anchor + '\n#include "' + str(helper) + '"').replace(
            export, '    Reading->SetArrayField(TEXT("wheel_animation"),StrataM10VisualInspect::OriginalWheels(Episode,S.ActorId));\n'
            '    Reading->SetStringField(TEXT("end_ns"),StrataM10VisualInspect::Decimal(StrataM10VisualInspect::Clock()));\n' + export).replace(
            dispatch, '  if(StrataM10VisualInspect::ApplyWheels(Episode,Input,S.Locked,Inspected)) {Tick=false;return Inspected;}\n'+dispatch))
    if args.wall_wheel_observation:
        for name in ('visual_wheels.hpp', 'visual_wall_wheels.hpp'):
            shutil.copy2(own/name, out/name)
        anchor = '#include "' + str(out/'visual_inspect.hpp') + '"'
        dispatch = '  if (Op == TEXT("receipt")) {'
        body = port.read_text()
        if body.count(anchor) != 1 or body.count(dispatch) != 1:
            raise ValueError('expected authenticated receipt reader')
        reader = """  if (Op == TEXT("receipt_wheels")) {
    auto R = Response(true,TEXT("query_only"));
    if (S.Receipt.IsValid()) R->SetObjectField(TEXT("receipt"), S.Receipt);
    if (S.Native && S.Wall && S.Work && S.Bridge && !S.Latched && !S.InFlight) {
      auto W = StrataM10VisualInspect::WallWheelObservation(Episode,S.ActorId,S.Receipt);
      if (W.IsValid()) R->SetObjectField(TEXT("wall_wheels"), W);
    }
    return Encode(R);
  }
"""
        hook = '  if(StrataM10VisualInspect::Request(Episode,Input,S.Locked,Inspected))'
        if body.count(hook) != 1 or args.wheel_replay:
            raise ValueError('single renderer wheel dispatcher')
        body = body.replace(hook, '  if(StrataM10VisualInspect::ApplyWheels(Episode,Input,S.Locked,Inspected) || '
                            'StrataM10VisualInspect::ReadRendererWheels(Episode,Input,S.Locked,Inspected)) '
                            '{Tick=false;return Inspected;}\n'+hook)
        port.write_text(body.replace(anchor, anchor + '\n#include "' + str(out/'visual_wall_wheels.hpp') + '"')
                        .replace(dispatch, reader + dispatch))
    if args.wall_scene_samples:
        if not args.wall_wheel_observation:
            raise ValueError('wall scene samples require receipt-bound wheel capture')
        header = out/'visual_completed.hpp'
        shutil.copy2(own/header.name, header)
        hook = 'if (W.IsValid()) R->SetObjectField(TEXT("wall_wheels"), W);'
        body = port.read_text()
        if body.count(hook) != 1:
            raise ValueError('authenticated wheel observation dispatcher')
        body = body.replace(hook, hook + """
      if (W.IsValid() && FCarlaEngine::GetFrameCounter() % 400 < 24) {
        auto Actors = StrataM10VisualInspect::CompletedActors(Episode,J,S.ActorId);
        if (Actors.IsValid() && S.Receipt->GetStringField(TEXT("frame"))==Dec(FCarlaEngine::GetFrameCounter()))
          R->SetObjectField(TEXT("visual_sample"),Actors);
      }""")
        port.write_text(body.replace(anchor, '#define STRATA_M10_VISUAL_LAMPS 1\n' + anchor + '\n#include "' + str(header) + '"'))
    if args.deferred_wall_samples:
        if not args.wall_scene_samples:
            raise ValueError('deferred samples require wall scene inspection')
        body = port.read_text()
        changes = {
            '  Json Receipt, Pending;': '  Json Receipt, Pending;\n  TArray<Json> VisualRecords;',
            '    ++S.Session;': '    S.VisualRecords.Empty();\n    ++S.Session;',
            '    S.Actor.Reset(); S.Movement.Reset();': '    S.VisualRecords.Empty();\n    S.Actor.Reset(); S.Movement.Reset();',
            '          R->SetObjectField(TEXT("visual_sample"),Actors);': """
        {
          if (S.VisualRecords.Num() >= 512)
            return Encode(Response(false,TEXT("visual_record_capacity")));
          auto Ref=MakeShared<FJsonObject>();
          Ref->SetStringField(TEXT("index"),Dec(S.VisualRecords.Num()));
          for (const TCHAR* Key : {TEXT("frame"),TEXT("ticket")})
            Ref->SetStringField(Key,S.Receipt->GetStringField(Key));
          for (const TCHAR* Key : {TEXT("begin_ns"),TEXT("end_ns")})
            Ref->SetStringField(Key,Actors->GetStringField(Key));
          auto Record=MakeShared<FJsonObject>();
          Record->SetObjectField(TEXT("reference"),Ref);
          Record->SetObjectField(TEXT("visual"),Actors);
          S.VisualRecords.Add(Record);
          R->SetObjectField(TEXT("visual_reference"),Ref);
        }""",
            '  if (Op == TEXT("receipt_wheels")) {': """  if (Op == TEXT("wall_visual_record")) {
    uint64 Index=0;
    if (!Number(J,TEXT("index"),Index) || Index>=uint64(S.VisualRecords.Num()))
      return Encode(Response(false,TEXT("visual_record_index")));
    auto R=Response(true,TEXT("immutable_wall_visual"));
    R->SetObjectField(TEXT("record"),S.VisualRecords[Index]);
    return Encode(R);
  }
  if (Op == TEXT("receipt_wheels")) {""",
        }
        for marker, replacement in changes.items():
            if body.count(marker) != 1:
                raise ValueError('unexpected wall sample source: ' + marker)
            body = body.replace(marker, replacement)
        port.write_text(body)
    if args.continuous_witness and not args.wall_rejoin:
        raise ValueError("continuous witness requires the recovery module")
    if args.wall_rejoin:
        width = 100 if args.continuous_witness else 64
        if not args.deferred_wall_samples:
            raise ValueError('rejoin requires both independent visual witnesses')
        changes = {
            '#include "held_steer_sleep.hpp"': '#include "wall_rejoin.hpp"\n#include "held_steer_sleep.hpp"',
            '  uint32 Application = 0;': '  stratadrive::m7_native::WallRejoinBridge* Rejoin=nullptr;\n  uint32 Application = 0;',
            'munmap(const_cast<stratadrive::m7_native::WallSignal*>(Signal),Bridge?sizeof(*Bridge):sizeof(*Signal));':
                'munmap(Bridge,Rejoin?sizeof(*Rejoin):sizeof(*Bridge));Rejoin=nullptr;',
            '    struct stat Info{};': '    const bool Rejoining=FParse::Param(FCommandLine::Get(),TEXT("StrataM10WallRejoin"));\n'
                '    const auto Bytes=Rejoining?sizeof(stratadrive::m7_native::WallRejoinBridge):sizeof(stratadrive::m7_native::WallBridge);\n'
                '    struct stat Info{};',
            'Info.st_size!=sizeof(stratadrive::m7_native::WallBridge)': 'Info.st_size!=static_cast<off_t>(Bytes)',
            'mmap(nullptr,sizeof(stratadrive::m7_native::WallBridge),':'mmap(nullptr,Bytes,',
            '    S.Bridge=static_cast<stratadrive::m7_native::WallBridge*>(M);':
                '    if(Rejoining) S.Rejoin=static_cast<stratadrive::m7_native::WallRejoinBridge*>(M);\n'
                '    S.Bridge=static_cast<stratadrive::m7_native::WallBridge*>(M);',
            'static bool PumpWallReady(UCarlaEpisode& Episode) {':
                '#include "wall_rejoin_server.inl"\nstatic bool PumpWallReady(UCarlaEpisode& Episode) {',
            '  Input Native;Output Actual;std::string Why;':
                '  if(WaitForWallRejoin(Shared)) return PumpWaiting(PumpReason::Settlement);\n'
                '  Input Native;Output Actual;std::string Why;',
            'FCarlaEngine::GetFrameCounter() % 400 < 24':
                f'FCarlaEngine::GetFrameCounter() % (S.Rejoin ? 100 : 400) < (S.Rejoin ? {width} : 24)',
        }
        body=port.read_text()
        if args.continuous_witness:
            changes["S.VisualRecords.Num() >= 512"] = "S.VisualRecords.Num() >= 1024"
        for marker, replacement in changes.items():
            if body.count(marker)!=1:
                raise ValueError('unexpected recovery module source: '+marker)
            body=body.replace(marker,replacement)
        port.write_text(body)
        for name in ('wall_rejoin.hpp','wall_rejoin_server.inl'):
            shutil.copy2(own/name,out/name)
    if args.continuous_witness:
        body=port.read_text()
        shutil.copy2(own/"bounded_clock.hpp",out/"bounded_clock.hpp")
        # Only the wall stop trial selects this versioned mapping and clock policy.
        for name in ("native_admission.hpp","wall_bridge.hpp"):
            existing, = [line for line in body.splitlines() if line.startswith('#include "') and line.endswith('/'+name+'"')]
            shutil.copy2(own/name,out/name)
            body=body.replace(existing,'#include "'+str(out/name)+'"')
        changes = {
            'WallRejoinBridge* Rejoin=nullptr;':
                'WallRejoinBridge* Rejoin=nullptr; stratadrive::m7_native::WallStopBridge* StopBridge=nullptr;'
                ' stratadrive::m7_native::SharedReader<stratadrive::m7_native::SharedStopProof> StopReader;',
            'Rejoin?sizeof(*Rejoin):sizeof(*Bridge));Rejoin=nullptr;':
                'StopBridge?sizeof(*StopBridge):Rejoin?sizeof(*Rejoin):sizeof(*Bridge));StopBridge=nullptr;Rejoin=nullptr;',
            'const auto Bytes=Rejoining?':
                'const bool StopMode=Rejoining && FParse::Param(FCommandLine::Get(),TEXT("StrataM10StopSelection"));'
                ' const auto Bytes=StopMode?sizeof(stratadrive::m7_native::WallStopBridge):Rejoining?',
            'if(Rejoining) S.Rejoin=':
                'if(StopMode) S.StopBridge=static_cast<stratadrive::m7_native::WallStopBridge*>(M);'
                ' if(Rejoining) S.Rejoin=',
            'Admission(S.Application,Initial,stratadrive::m7_native::ClockPolicy::HostMonotonic,StepNs())':
                'Admission(S.Application,Initial,S.StopBridge?stratadrive::m7_native::ClockPolicy::HostMonotonicStop:'
                'stratadrive::m7_native::ClockPolicy::HostMonotonic,StepNs())',
            'SharedProof Shared;if(!S.ProofReader.read(S.Bridge->proof,Shared))':
                'SharedProof Shared;SharedStopProof Selection;'
                ' if(S.StopBridge){if(!S.StopReader.read(S.StopBridge->proof,Selection))'
                'return PumpWaiting(PumpReason::ProofUnreadable);Shared=Selection.motion;}'
                'else if(!S.ProofReader.read(S.Bridge->proof,Shared))',
            '  if(S.NativeGate->started()) {':
                '  if(S.StopBridge)for(unsigned I=0;I<3;++I) {'
                'if(!restore(Selection.requests[I],Native.stop_requests[I]) || !restore(Selection.results[I],Native.stop_results[I]))'
                '{Latch(TEXT("shared_stop_selection_format"));return PumpWaiting(PumpReason::Invalid);}}'
                '\n  if(S.NativeGate->started()) {',
            '  Proof->SetField(TEXT("permission"),PacketJson(Native.permission));':
                '  if(S.StopBridge && Native.stop_requests[0]) {Proof->SetArrayField(TEXT("stop_requests"),Packets(Native.stop_requests));'
                'Proof->SetArrayField(TEXT("stop_results"),Packets(Native.stop_results));}\n'
                '  Proof->SetField(TEXT("permission"),PacketJson(Native.permission));',
            '  Add(Native.permission);':
                '  if(S.StopBridge && Native.stop_requests[0]) {for(const auto& P:Native.stop_requests)Add(P);'
                'for(const auto& P:Native.stop_results)Add(P);}\n  Add(Native.permission);',
        }
        for old,new in changes.items():
            if body.count(old)!=1:raise ValueError("unexpected stationary stop module source: "+old)
            body=body.replace(old,new)
        port.write_text(body)
        barrier=out/"wall_rejoin_server.inl"
        barrier.write_text(barrier.read_text().replace("Admission(43,now,ClockPolicy::HostMonotonic,StepNs())",
            "Admission(43,now,S.StopBridge?ClockPolicy::HostMonotonicStop:ClockPolicy::HostMonotonic,StepNs())"))
    if args.quality_barrier:
        helper = out/'quality_asset_barrier.hpp'
        shutil.copy2(own/helper.name, helper)
        anchor = '#include "' + str(out/'visual_inspect.hpp') + '"'
        dispatch = '  if(StrataM10VisualInspect::Request(Episode,Input,S.Locked,Inspected))'
        body = port.read_text()
        if body.count(anchor) != 1 or body.count(dispatch) != 1:
            raise ValueError('expected private inspection dispatcher')
        port.write_text(body.replace(anchor, anchor + '\n#include "' + str(helper) + '"').replace(
            dispatch, '  if(StrataM10VisualInspect::QualityBarrier(Episode,Input,S.Locked,Inspected)) {Tick=false;return Inspected;}\n' + dispatch))
    unity = out/'Module.Carla.2_of_4.cpp'
    original_unity = (old_folder/unity.name).read_text()
    assert original_unity.count(str(old_folder/port.name)) == 1
    unity.write_text(original_unity.replace(str(old_folder/port.name), str(port)))
    command = list(prior['commands'][0])
    command[command.index(str(old_folder/unity.name))] = str(unity)
    command[command.index('-o')+1] = str(out/old_object.name)
    command = [('-MF'+str(out/'module.d')) if x.startswith('-MF') else x for x in command]
    command += ['-I'+str(old_folder)]
    local_response = out/'module.response'
    assert response.count(str(old_object)) == 1
    local_response.write_text(response.replace(str(old_object), str(out/old_object.name)))
    link = list(parent['commands'][1])
    reference = next(i for i,x in enumerate(link) if x.startswith('-Wl,@'))
    link[reference] = '-Wl,@'+str(local_response)
    link[link.index('-o')+1] = str(out/installed.name)
    commands = [command, link, ['strip', '--strip-debug', str(out/installed.name)]]
    engine = args.engine.resolve()/'Engine'
    for i, cmd in enumerate(commands):
        with (out/f'build-{i}.log').open('w') as log:
            subprocess.run(cmd, cwd=engine/'Source', stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=900)
    inputs = {own/'build_visual_inspect.py', own/'visual_inspect.hpp', parent_path,
              response_path, prior_path, original, old_folder/port.name, old_folder/unity.name,
              Path(command[0]), *objects}
    if args.continuous_witness:
        inputs.update(own/name for name in ("native_admission.hpp","wall_bridge.hpp","bounded_clock.hpp","wall_rejoin.hpp","wall_rejoin_server.inl"))
    if args.completed_frames or args.wall_scene_samples:
        inputs.add(own/'visual_completed.hpp')
    if args.wheel_replay:
        inputs.add(own/'visual_wheels.hpp')
    if args.wall_wheel_observation:
        inputs.update((own/'visual_wheels.hpp', own/'visual_wall_wheels.hpp'))
    if args.quality_barrier:
        inputs.add(own/'quality_asset_barrier.hpp')
    inputs.update(Path(line.split('"')[1]) for line in original_unity.splitlines()
                  if line.startswith('#include "'))
    inputs.update(Path(p) for p in prior['inputs'] if Path(p).is_file())
    result = dict(schema='m10-endurance-build-v1', module_path=str(installed),
        original_sha256=parent['original_sha256'], module_sha256=sha(out/installed.name),
        parent_module_sha256=parent['module_sha256'], scope=__doc__, commands=commands,
        inputs={str(p):sha(p) for p in sorted(inputs)},
        generated={p.name:sha(p) for p in sorted(out.iterdir())
                   if p.is_file() and p.suffix not in ('.log','.d')})
    if args.wall_rejoin:
        result['wall_rejoin']=True
        result['wall_rejoin_sample_width']=100 if args.continuous_witness else 64
        if args.continuous_witness:result['wall_stop_selection']=True
    if args.wall_wheel_observation:
        result['wall_wheel_observation'] = True
    if args.wall_scene_samples:
        result['wall_scene_samples'] = True
    if args.deferred_wall_samples:
        result['deferred_wall_samples'] = True
    (out/'manifest.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(dict(module_sha256=result['module_sha256'], installed=False)), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'parent', 'output'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--completed-frames', action='store_true')
    p.add_argument('--continuous-witness', action='store_true')
    p.add_argument('--wall-rejoin', action='store_true')
    p.add_argument('--quality-barrier', action='store_true')
    p.add_argument('--deferred-wall-samples', action='store_true')
    p.add_argument('--wall-scene-samples', action='store_true')
    p.add_argument('--wall-wheel-observation', action='store_true')
    p.add_argument('--wheel-replay', action='store_true')
    main(p.parse_args())
