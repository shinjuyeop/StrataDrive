"""Isolated bounded-evidence CARLA module build; atomic install/exact restore."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess


def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def stopped():
    if subprocess.run(['pgrep','-x','UE4Editor'],stdout=subprocess.DEVNULL).returncode==0:
        raise RuntimeError('cannot replace a live engine module')


def stage_interframe_engine(plugin, out):
    source = plugin/'Source/Carla/Game/CarlaEngine.cpp'
    text = source.read_text()
    header = '#include "Carla/M7NoDrive/M7NoDrivePort.h"'
    pre = '      // process RPC commands\n'
    snapshot = '    WorldObserver.BroadcastTick(*CurrentEpisode, DeltaSeconds, bMapChanged, LightUpdatePending);\n'
    sensors = '    CurrentEpisode->GetSensorManager().PostPhysTick(World, TickType, DeltaSeconds);\n'
    post = '    ResetSimulationState();\n  }\n}\n'
    replacements = {
        header: f'#include "{out / "M7NoDrivePort.h"}"',
        pre: '      if (CurrentEpisode && CurrentEpisode->GetWorld() == World)\n'
             '        M7NoDrive::MarkInterFrame(M7NoDrive::InterFramePhase::CarlaPreTick);\n' + pre,
        snapshot: snapshot + '    M7NoDrive::MarkInterFrame(M7NoDrive::InterFramePhase::SnapshotComplete);\n',
        sensors: sensors + '    M7NoDrive::MarkInterFrame(M7NoDrive::InterFramePhase::SensorsComplete);\n',
        post: '    ResetSimulationState();\n'
              '    M7NoDrive::MarkInterFrame(M7NoDrive::InterFramePhase::CarlaPostTickComplete);\n  }\n}\n',
    }
    for anchor, replacement in replacements.items():
        if text.count(anchor) != 1:
            raise ValueError(f"unexpected CARLA interframe source at {anchor.strip()}")
        text = text.replace(anchor, replacement)
    (out/source.name).write_text(text)
    return source


def stage_road_depth(source, out):
    """Render the same generated triangles with a non-colliding static mesh."""
    text = source.read_text()
    anchor = '    ActorMeshList.Add(TempActor);'
    if text.count(anchor) != 1 or text.count('#include "OpenDriveGenerator.h"') != 1:
        raise ValueError('unexpected CARLA road generator')
    text = text.replace('#include "OpenDriveGenerator.h"', '#include "Carla/OpenDrive/OpenDriveGenerator.h"')
    text = '#include "ProceduralMeshConversion.h"\n#include "Engine/StaticMesh.h"\n#include "Components/StaticMeshComponent.h"\n' + text
    text = text.replace(anchor, """    if (FParse::Param(FCommandLine::Get(), TEXT("StrataM14RoadDepth")))
    {
      const FMeshDescription Description = BuildMeshDescription(TempPMC);
      UStaticMesh* Surface = NewObject<UStaticMesh>(TempActor);
      Surface->StaticMaterials.Add(FStaticMaterial(UMaterial::GetDefaultMaterial(MD_Surface)));
      UStaticMesh::FBuildMeshDescriptionsParams Options;
      Options.bMarkPackageDirty = false;
      Options.bCommitMeshDescription = false;
      if (!Surface->BuildFromMeshDescriptions({&Description}, Options))
      {
        UE_LOG(LogCarla, Fatal, TEXT("Cannot build the road surface"));
      }
      UStaticMeshComponent* VisibleRoad = NewObject<UStaticMeshComponent>(TempActor);
      VisibleRoad->SetStaticMesh(Surface);
      VisibleRoad->SetCollisionEnabled(ECollisionEnabled::NoCollision);
      VisibleRoad->SetCanEverAffectNavigation(false);
      VisibleRoad->SetupAttachment(TempPMC);
      VisibleRoad->RegisterComponent();
      TempPMC->SetVisibility(false, false);
      UE_LOG(LogCarla, Warning, TEXT("M14road triangles=%d rendered=%d center=%s collision=%d"),
        MeshData.Triangles.Num()/3, Description.Triangles().Num(), *VisibleRoad->Bounds.Origin.ToString(),
        int(VisibleRoad->GetCollisionEnabled()));
    }
""" + anchor)
    (out/source.name).write_text(text)


def main(a):
    root=Path(__file__).resolve().parents[3];own=Path(__file__).resolve().parent
    engine=a.engine.resolve()/'Engine';plugin=a.source.resolve()/'Unreal/CarlaUE4/Plugins/Carla'
    installed=plugin/'Binaries/Linux/libUE4Editor-Carla.so';out=a.output.resolve()
    baseline=json.loads((root/'profiles/perception-source-compare-server-v2.json').read_text())['baseline_module_sha256']
    if a.install or a.restore:
        stopped();m=json.loads((out/'manifest.json').read_text())
        assert sha(installed)==(m['module_sha256'] if a.restore else baseline)
        replacement=out/('original.so' if a.restore else 'libUE4Editor-Carla.so')
        assert sha(replacement)==(baseline if a.restore else m['module_sha256'])
        temp=Path(str(installed)+'.endurance-new');shutil.copy2(replacement,temp);stopped();temp.replace(installed)
        print(json.dumps(dict(installed=not a.restore,restored=a.restore,sha256=sha(installed))));return
    original_module=a.baseline_copy or installed
    if sha(original_module)!=baseline:raise ValueError('baseline module hash')
    if a.wall_render_lead and not (a.wall_camera and a.wall_engine_timing):
        raise ValueError("wall render lead requires the camera and engine timing build")
    out.mkdir(parents=True,exist_ok=False);shutil.copy2(original_module,out/'original.so')
    external=plugin/'Source/Carla/M7NoDrive'
    # Stage every member of the movement's unity with one canonical class header.
    # The new methods are nonvirtual, with no layout/reflection/property change;
    # existing exported FString entry points remain available to other objects.
    staged_sources=('M7NoDriveEffort.cpp','M7NoDriveGeometry.cpp','M7NoDriveMovement.cpp',
                    'M7NoDrivePort.cpp','M7NoDriveWork.cpp')
    for source in staged_sources:
        text=(own/source).read_text()
        constants='M7NoDriveModelConstants.h'
        text=text.replace('"'+constants+'"','"'+str(external/constants)+'"')
        if a.wall_render_lead and source == "M7NoDrivePort.cpp":
            header = '#include "M7NoDrivePort.h"'
            # Both publication paths have completed here. The terminal hold
            # can shorten WallLimit after the early publication.
            publication = '    if(!S.OperatingCommandHandover)Publish();'
            if text.count(header) != 1 or text.count(publication) != 1:
                raise ValueError("unexpected wall physics publication point")
            text = text.replace(header, header + '\n#include "wall_render_lead.hpp"')
            text = text.replace(publication, publication +
                                '\n    if (S.RemoteBridge && S.WallFrames < S.WallLimit) {\n'
                                '      M12WallRenderLead::PhysicsComplete();\n    }')
        (out/source).write_text(text)
    def stage_camera(name,kind):
        camera=plugin/'Source/Carla/Sensor'/(name+'.cpp')
        call=f'FPixelReader::SendPixelsInRenderThread<A{name}, FColor>(*this);'
        original=camera.read_text()
        if original.count(call)!=1:raise ValueError(f'unexpected {name} capture path')
        include=original.index('FActorDefinition ')
        source=original[:include]+'#include "wall_camera_readback.inc"\n'+original[include:]
        (out/camera.name).write_text(source.replace(call,
            f'if(WallCamera::Enabled() && GetImageWidth()==960 && GetImageHeight()==576) '
            f'WallCamera::Send(*this,GetDataStream(*this),"{kind}");\n  else '+call))
        return camera
    if a.wall_camera:
        shutil.copy2(own/'wall_camera_readback.inc',out)
        depth=stage_camera('DepthCamera','depth')
        rgb=stage_camera('SceneCaptureCamera','rgb')
    staged_headers=('M7NoDrivePort.h','M7NoDriveMovement.h','ordered_spool.hpp','solver_journal.hpp','native_admission.hpp',
                    'wall_bridge.hpp','bounded_clock.hpp','state_path_profile.hpp','owner_wait_profile.hpp','gc_profile.hpp','structured_json.hpp')
    if '#include "ordered_feedback.hpp"' in (out / "M7NoDrivePort.cpp").read_text():
        staged_headers += ("ordered_feedback.hpp",)
    if a.wall_render_lead:
        staged_headers += ("wall_render_lead.hpp",)
    # Stage the paired admission/bridge headers together so pragma-once binds
    # one identity; never accidentally link the installed older diagnostic.
    for name in staged_headers:(out/name).write_text((own/name).read_text())
    intermediate=plugin/'Intermediate/Build/Linux/B4D820EA/UE4Editor/Development/Carla'
    unity=intermediate/'Module.Carla.2_of_4.cpp';original=external/'M7NoDrivePort.cpp'
    membership=own/'endurance_unity_v1.json'
    text=''.join('#include "'+str(plugin/'Source'/name)+'"\n' for name in json.loads(membership.read_text())['sources'])
    assert text.count(str(original))==1
    for source in staged_sources:
        assert text.count(str(external/source))==1
        text=text.replace(str(external/source),str(out/source))
    if a.wall_camera:
        assert text.count(str(depth))==1
        text=text.replace(str(depth),str(out/depth.name))
    if a.m14_road_depth:
        generator=plugin/'Source/Carla/OpenDrive/OpenDriveGenerator.cpp'
        if text.count(str(generator))!=1:
            raise ValueError('road generator missing from module')
        stage_road_depth(generator,out)
        text=text.replace(str(generator),str(out/generator.name))
    local=out/unity.name;local.write_text(text)
    rsp=Path(str(unity)+'.o.rsp');args=shlex.split(rsp.read_text());obj=out/(unity.name+'.o')
    args[args.index('-o')+1]=str(obj);args[args.index(str(unity))]=str(local)
    args=[('-MF'+str(out/'module.d')) if x.startswith('-MF') else x for x in args]
    args+=['-I'+str(external)]
    pch=next(i for i,x in enumerate(args) if x.endswith('/SharedPCH.UnrealEd.Cpp17.h'))
    assert args[pch-1]=='-include'
    del args[pch-1:pch+1]
    # Cleanup removed generated PCH files. Compile the pinned public header after
    # the complete retained module definitions; no guessed generated definitions.
    shared_header=engine/'Source/Editor/UnrealEd/Public/UnrealEdSharedPCH.h'
    args+=['-include',str(shared_header)]
    compiler=engine/'Extras/ThirdPartyNotUE/SDKs/HostLinux/Linux_x64/v17_clang-10.0.1-centos7/x86_64-unknown-linux-gnu/bin/clang++'
    commands=[[str(compiler),*args]]
    recipe_path=root/'docs/test-plan/evidence/m10_readback_v1/build/manifest.json'
    recipe=json.loads(recipe_path.read_text());link=list(recipe['link_command'])
    response=recipe_path.parent/'module.response'
    assert sha(response)==recipe['generated']['module.response']
    reference=next(x for x in link if x.startswith('-Wl,@'));text=response.read_text()
    camera_object=next(x for x in shlex.split(text) if 'Module.Carla.3_of_4.cpp.o' in x)
    baseline_camera=intermediate/'Module.Carla.3_of_4.cpp.o'
    text=text.replace(camera_object,str(baseline_camera))
    for path in shlex.split(text):
        if path.endswith('.o'):assert sha(path)==recipe['inputs'][path], 'baseline object changed: '+path
    assert text.count(str(unity)+'.o')==1
    local_response=out/'module.response';local_response.write_text(text.replace(str(unity)+'.o',str(obj)))
    link[link.index(reference)]='-Wl,@'+str(local_response);link[link.index('-o')+1]=str(out/installed.name)
    additional_inputs=[]
    if a.wall_camera:
        camera_unity=intermediate/'Module.Carla.3_of_4.cpp'
        expected=recipe['inputs'][str(camera_unity)]
        pinned=next(p for p in (camera_unity,Path(str(camera_unity)+'.old')) if p.is_file() and sha(p)==expected)
        camera_sources=pinned.read_text()
        assert camera_sources.count(str(rgb))==1
        generated=out/camera_unity.name
        generated.write_text(camera_sources.replace(str(rgb),str(out/rgb.name)))
        # Same Carla module definitions and shared engine header as the movement unity.
        camera_args=[str(generated) if x==str(local) else str(generated)+'.o' if x==str(obj)
                     else '-MF'+str(out/'camera.d') if x.startswith('-MF') else x for x in args]
        commands.append([str(compiler),*camera_args])
        local_response.write_text(local_response.read_text().replace(str(baseline_camera),str(generated)+'.o'))
        additional_inputs=[pinned,rgb,depth,own/'wall_camera_readback.inc']
    if a.wall_engine_timing:
        carla_engine = stage_interframe_engine(plugin, out)
        engine_unity = intermediate/'Module.Carla.1_of_4.cpp'
        engine_sources = engine_unity.read_text()
        if engine_sources.count(str(carla_engine)) != 1:
            raise ValueError("unexpected CARLA engine unity membership")
        generated = out/engine_unity.name
        generated.write_text(engine_sources.replace(str(carla_engine), str(out/carla_engine.name)))
        engine_args = [str(generated) if x==str(local) else str(generated)+'.o' if x==str(obj)
                       else '-MF'+str(out/'engine.d') if x.startswith('-MF') else x for x in args]
        commands.append([str(compiler), *engine_args])
        link_objects = local_response.read_text()
        if link_objects.count(str(engine_unity)+'.o') != 1:
            raise ValueError("unexpected CARLA engine link object")
        local_response.write_text(link_objects.replace(str(engine_unity)+'.o', str(generated)+'.o'))
        additional_inputs.extend((carla_engine, engine_unity))
    commands += [link,['strip','--strip-debug',str(out/installed.name)]]
    if a.wall_engine_timing:
        frame_sync_source=own/'frame_sync_timing.cpp'
        commands.append(['c++','-std=c++17','-O2','-fPIC','-shared',str(frame_sync_source),
                         '-o',str(out/'frame-sync.so'),'-ldl'])
        additional_inputs.append(frame_sync_source)
    for i,command in enumerate(commands):
        with (out/f'build-{i}.log').open('w') as log:
            subprocess.run(command,cwd=engine/'Source',stdout=log,stderr=subprocess.STDOUT,check=True,timeout=300)
    inputs={own/'build_endurance.py',own/'M7NoDrivePort.cpp',own/'solver_journal.hpp',membership,rsp,recipe_path,response,compiler,baseline_camera,shared_header,intermediate/'Definitions.Carla.h'}
    inputs.update(additional_inputs)
    inputs.update(own/name for name in staged_headers)
    inputs.update(own/name for name in staged_sources)
    inputs.update(engine/'Source/Runtime/Json/Public/Serialization'/name for name in ('JsonWriter.h','JsonReader.h'))
    inputs.update(plugin/'Source'/name for name in json.loads(membership.read_text())['sources'])
    inputs.update(p for p in external.iterdir() if p.is_file())
    inputs.update(Path(x) for x in shlex.split(response.read_text()) if Path(x).is_file())
    manifest=dict(schema='m10-endurance-build-v1',module_path=str(installed),original_sha256=baseline,
        module_sha256=sha(out/installed.name),commands=commands,
        inputs={str(p):sha(p) for p in sorted(inputs)},
        generated={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file() and p.suffix not in ('.log','.d')})
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');print(json.dumps({'module_sha256':manifest['module_sha256']}))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('engine','source','output'):p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--m14-road-depth',action='store_true',help='stage optional -StrataM14RoadDepth for OpenDriveMap')
    p.add_argument('--wall-camera',action='store_true',help='include the optional RGB/depth wall readback comparison')
    p.add_argument('--wall-engine-timing',action='store_true',help='include optional interframe CARLA timing points')
    p.add_argument('--wall-render-lead',action='store_true',help='enable the isolated bounded frame-fence lead candidate')
    p.add_argument('--baseline-copy',type=Path,help='verified original for isolated compilation during another trial')
    g=p.add_mutually_exclusive_group();g.add_argument('--install',action='store_true');g.add_argument('--restore',action='store_true')
    main(p.parse_args())
