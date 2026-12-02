#!/usr/bin/env python3
"""M11-2 host replay and an independent CARLA geometry evaluator."""
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import itertools
import json
import math
from pathlib import Path
import subprocess

import numpy as np

from audit_m11_localization import p95, world_xy
from evidence_io import json_rows, read_json
from m11_localization import native_input
from m7_1p_bridge import DOMAIN


BINS=(2,5,12,25)
WIDTH,HEIGHT=2560,1536
FOCAL=1280.


def array(raw):
    return np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH, 4)


def read_pixels(trial, image):
    with gzip.open(trial/image['path'], 'rb') as src:
        raw=src.read()
    if len(raw)!=WIDTH*HEIGHT*4 or hashlib.sha256(raw).hexdigest()!=image['sha256']:
        raise ValueError('original image length/hash')
    return raw


def rotation(roll, pitch, yaw):
    r,p,y=map(math.radians,(roll,pitch,yaw))
    sr,sp,sy,cr,cp,cy=math.sin(r),math.sin(p),math.sin(y),math.cos(r),math.cos(p),math.cos(y)
    return np.array([[cp*cy,cy*sp*sr-sy*cr,-cy*sp*cr-sy*sr],
                     [cp*sy,sy*sp*sr+cy*cr,-sy*sp*cr+cy*sr],
                     [sp,-cp*sr,cp*cr]])


def pair_audit(trial, pairs, config):
    cameras=config['sensors']
    cols=('image_size_x','image_size_y','fov','sensor_tick','lens_k','lens_kcube','lens_x_size','lens_y_size')
    assert all(cameras['rgb']['attributes'][key]==cameras['depth']['attributes'][key] for key in cols)
    assert cameras['rgb']['id']!=cameras['depth']['id']
    states={row['frame']:row['native'] for row in json_rows(trial/'trace.jsonl')}
    assert all(b['frame']-a['frame']==10 and abs(b['source_ns']-a['source_ns']-100000000)<=4
               for a,b in zip(pairs,pairs[1:]))
    matching=0
    for row in pairs:
        assert row['frame']+4==row['barrier_frame']
        assert row['source_ns']==states[row['frame']]['now_ns']
        assert row['barrier_source_ns']==states[row['barrier_frame']]['now_ns']
        if 'missing_or_misaligned' in row:
            continue
        assert (row['epoch'],row['source_clock'],row['revision'])==(42,DOMAIN,1)
        assert (row['rgb_sensor'],row['depth_sensor'])==(cameras['rgb']['id'],cameras['depth']['id'])
        for kind in ('rgb','depth'):
            if kind in row:
                assert (row[kind]['frame'],row[kind]['source_ns'])==(row['frame'],row['source_ns'])
            assert config['wall_enable_ns']<=row[kind+'_wall_ns']<=row['completed_wall_ns']
        matching+=1
    timing=[(row['completed_wall_ns']-row['state_wall_ns'])/1e6
            for row in pairs if 'completed_wall_ns'in row]
    return dict(pairs_expected=len(pairs),pairs_matched=matching,coverage=matching/len(pairs),
                source_period_ms=[gap/1e6 for gap in minmax_diff(pairs)],
                barrier_wall_p95_ms=p95(timing))


def minmax_diff(pairs):
    gaps=[b['source_ns']-a['source_ns'] for a,b in zip(pairs,pairs[1:])]
    return min(gaps),max(gaps)


def plane_audit(trial, pairs, gt):
    results=[]
    for row in pairs:
        geometry=gt[row['frame']]
        if not geometry['plane']:
            continue
        raw=array(read_pixels(trial,row['depth']))
        pose=geometry['depth_pose']
        origin=np.array(pose['location'])
        axes=rotation(*pose['rotation'])
        for ray in geometry['plane']:
            road=next((hit for hit in ray['ray_hits'] if hit['label'] in ('Roads','RoadLines')),None)
            independently_flat=any(abs(hit['hit'][2])<=.05 and hit['label'] in ('Roads','RoadLines')
                                   for hit in ray['ground_hits'])
            if road is None or not independently_flat:
                continue
            u,v=ray['pixel']
            b,g,r,_=map(int,raw[v,u])
            meters=(r+256*g+65536*b)*1000/16777215
            local=axes.T@(np.array(road['hit'])-origin)
            expected=np.linalg.norm(local)
            pixel=[WIDTH/2+FOCAL*local[1]/local[0],HEIGHT/2-FOCAL*local[2]/local[0]]
            bisector=np.array([1,(u+.5-WIDTH/2)/FOCAL,(HEIGHT/2-v-.5)/FOCAL])
            error=np.linalg.norm(axes@(meters*bisector-local))
            results.append(dict(frame=row['frame'],pixel=ray['pixel'],decoded_m=meters,axis_m=local[0],
                                ray_m=expected,point_error_m=error,
                                pixel_error=math.hypot(pixel[0]-u-.5,pixel[1]-v-.5)))
    assert {r['pixel'][0] for r in results}=={256,1280,2304}
    axial=p95([abs(r['decoded_m']-r['axis_m']) for r in results])
    radial=p95([abs(r['decoded_m']-r['ray_m']) for r in results])
    point_error=p95([r['point_error_m'] for r in results])
    return dict(passed=bool(axial<=.10 and axial<radial and point_error<=.10),
                geometry='axial' if axial<radial else 'ray',axis_error_p95_m=axial,
                radial_error_p95_m=radial,point_error_p95_m=point_error,samples=results)


def pair_fields(row, cfg, variant):
    owner=cfg['episode'],cfg['ego'],row['rgb_sensor'],row['depth_sensor']
    depth=row['depth']
    header=['PAIR',row['barrier_source_ns'],row['completed_wall_ns'],row['state_wall_ns']]
    rgb_stamp=[row['epoch'],row['source_clock'],row['wall_clock'],row['rgb']['frame'],
               row['rgb']['source_ns'],row['rgb_wall_ns'],row['revision']]
    depth_stamp=[row['epoch'],row['source_clock'],depth['frame']+int(variant=='misaligned'),
                 depth['source_ns'],row['depth_wall_ns'],row['revision']]
    boxes=[] if variant=='unassociated' else row['detections']
    fields=header+rgb_stamp+list(owner)+depth_stamp+list(owner)+[cfg['model_sha256'],len(boxes)]
    for box in boxes:
        fields.extend((box['class_id'],box['score'],*box['box']))
    return ' '.join(map(str,fields)).encode()+b'\n'


def native_replay(trial, pairs, config, executable, result_path, variant=None):
    loc_cfg=read_json(trial/'localization-config.json')
    sensor_rows=json_rows(trial/'localization-sensors.jsonl')
    first=next(sensor_rows)
    init=['INIT',42,DOMAIN,first['source_ns'],1,config['wall_enable_ns'],config['episode'],
          config['ego'],config['sensors']['rgb']['id'],config['sensors']['depth']['id'],
          loc_cfg['initial_yaw_rad'],loc_cfg['profile']['gnss']['rear_lever_x_m']]
    pending={row['barrier_frame']:row for row in pairs}
    timing_path=result_path.with_suffix('.timing')
    with timing_path.open('w') as timing, subprocess.Popen(
            [str(executable),'--timing'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=timing) as process:
        with result_path.open('w') as out:
            process.stdin.write(' '.join(map(str,init)).encode()+b'\n')
            for sensor in itertools.chain([first],sensor_rows):
                process.stdin.write(native_input(sensor,42,DOMAIN,replay=True).encode()+b'\n')
                row=pending.get(sensor['frame'])
                if row is None:
                    continue
                if 'missing_or_misaligned' in row or variant=='missing':
                    fields=['MISS',row['barrier_source_ns'],row['state_wall_ns'],row['state_wall_ns']]
                    process.stdin.write(' '.join(map(str,fields)).encode()+b'\n')
                else:
                    process.stdin.write(pair_fields(row,config,variant))
                    process.stdin.write(read_pixels(trial,row['depth'])+b'\n')
                process.stdin.flush()
                event=process.stdout.readline()
                if not event:
                    raise RuntimeError(f'metric replay returned no scene. See {timing_path}')
                out.write(event.decode())
        process.stdin.close()
        if process.wait(timeout=30)!=0:
            raise RuntimeError(f'metric replay exit. See {timing_path}')


def bbox_geometry(target, actor, camera):
    extent=np.array(target['extent'])
    actor_axes=rotation(*actor['pose']['rotation'])
    axes=actor_axes@rotation(*target['rotation'])
    center=np.array(actor['pose']['location'])+actor_axes@np.array(target['center'])
    relative=center-camera[0]
    camera_in_box=axes.T@(-relative)
    fraction=1-min(extent/np.maximum(abs(camera_in_box),1e-10))
    surface=camera[0]+relative*fraction
    corners=np.array([center+axes@(extent*np.array(signs)) for signs in itertools.product((-1,1),repeat=3)])
    optical=(corners-camera[0])@camera[1]
    if fraction<=0 or min(optical[:,0])<=0:
        return None
    projected=np.column_stack((WIDTH/2+FOCAL*optical[:,1]/optical[:,0],
                               HEIGHT/2-FOCAL*optical[:,2]/optical[:,0]))
    box=np.concatenate((projected.min(axis=0),projected.max(axis=0)))
    area=(box[2]-box[0])*(box[3]-box[1])
    distance=np.linalg.norm((surface-camera[0])[:2])
    if box[0]<0 or box[1]<0 or box[2]>WIDTH or box[3]>HEIGHT or area<64 or not 2<=distance<=25:
        return None
    return dict(box=list(box),range_m=distance,world_m=[surface[0],-surface[1]],world_velocity=list(
        np.array(actor['velocity_ue'][:2])*[1,-1]))


def intersection(a,b):
    return max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))


def area(box):
    return (box[2]-box[0])*(box[3]-box[1])


def iou(a,b):
    common=intersection(a,b)
    return common/(area(a)+area(b)-common)


def targets_for(config, geometry):
    pose=geometry['rgb_pose']
    camera=np.array(pose['location']),rotation(*pose['rotation'])
    visible={name:bbox_geometry(config['targets'][name],actor,camera) for name,actor in geometry['targets'].items()}
    ordered=sorted(((name,value) for name,value in visible.items() if value),key=lambda item:item[1]['range_m'])
    prior=[]
    for name,value in ordered:
        box=value['box']
        if all(intersection(box,p)<.5*area(box) for p in prior):
            yield name,value
        prior.append(box)


def ego_motion(states, frame, rear):
    sides=states[frame-1],states[frame+1]
    x0,x1=(np.array(world_xy(row['vehicle_state'],rear)) for row in sides)
    interval=(sides[1]['native']['now_ns']-sides[0]['native']['now_ns'])*1e-9
    yaw=-math.radians(states[frame]['vehicle_state']['rotation_ue_deg'][2])
    c,s=math.cos(yaw),math.sin(yaw)
    return (x1-x0)/interval,np.array([[c,s],[-s,c]])


def metrics(trial, pairs, config, gt, estimates):
    from m8_route_contract import REAR
    states={row['frame']:row for row in json_rows(trial/'trace.jsonl')}
    assert len(estimates)==len(pairs)
    result=[]
    streak={}
    scene_states=Counter()
    corridor_states=Counter()
    fused=0
    for source,scene in zip(pairs,estimates):
        frame=source['frame']
        truth=gt.get(frame)
        origin=states[frame]['native']['localization']
        if truth:
            assert truth['rgb_pose']==truth['depth_pose']
        if origin['status']!=1:
            assert not scene['accepted']
            continue
        if scene['accepted']:
            assert scene['capture_state']==origin['state'] and scene['source_ns']==source['source_ns']
            assert scene['expires_ns']==scene['source_ns']+200000000
            for track in scene['tracks']:
                if track['latest']:
                    assert track['latest']['source_ns']==track['source_ns'] and track['latest']['expires_ns']==track['expires_ns']
            fused+=1
        scene_states[str(scene['status'])]+=1
        corridor_states[str(scene['corridor']['status'])]+=1
        if truth is None:
            continue
        target_list=dict(targets_for(config,truth))
        current_tracks=[t for t in scene['tracks'] if t['class_id']==2 and t['frame']==frame]
        choices=sorted((iou(gt_target['box'],track['box']),name,i) for name,gt_target in target_list.items()
                       for i,track in enumerate(current_tracks))
        matched={}
        used=set()
        for overlap,name,i in reversed(choices):
            if overlap>=.30 and name not in matched and i not in used:
                matched[name]=current_tracks[i]
                used.add(i)
        ego_v,to_ego=ego_motion(states,frame,REAR)
        next_streak={}
        for name,value in target_list.items():
            next_streak[name]=streak.get(name,0)+1
            relative=to_ego@(np.array(value['world_velocity'])-ego_v)
            track=matched.get(name)
            item=dict(frame=frame,sample_ns=source['source_ns'],name=name,
                      **value,relative_velocity=list(relative),speed_eligible=next_streak[name]>=3,estimate=track)
            if track and track['status']!=2:
                item['distance_error_m']=abs(track['range_m']-value['range_m'])
            if track and track['status']==1:
                item['velocity_error_mps']=math.dist(track['world_velocity'],value['world_velocity'])
                item['relative_error_mps']=math.dist(track['relative_velocity'],relative)
            result.append(item)
        streak=next_streak
    return dict(fused=fused,scene_status=dict(scene_states),corridor_status=dict(corridor_states),
                **summarize(result)),result


def summarize(rows):
    bins={}
    for left,right in zip(BINS,BINS[1:]):
        group=[row for row in rows if left<=row['range_m']<(right if right!=25 else 25.000001)]
        errors=[row for row in group if 'distance_error_m'in row]
        ratios=[r['distance_error_m']/max(.35,.05*r['range_m']) for r in errors]
        bins[f'{left}-{right}']=dict(gt=len(group),metric=len(errors),coverage=len(errors)/len(group) if group else None,
            distance_p95_m=p95([row['distance_error_m'] for row in errors]) if errors else None,
            normalized_p95=p95(ratios) if ratios else None)
    eligible=[row for row in rows if row['speed_eligible']]
    velocity=[row for row in eligible if 'velocity_error_mps'in row]
    return dict(bins=bins,velocity=dict(eligible=len(eligible),metric=len(velocity),
            coverage=len(velocity)/len(eligible) if eligible else None,
            world_p95_mps=p95([row['velocity_error_mps'] for row in velocity]) if velocity else None,
            relative_p95_mps=p95([row['relative_error_mps'] for row in velocity]) if velocity else None))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--native',type=Path)
    parser.add_argument('--scene',type=Path)
    parser.add_argument('--samples',type=Path)
    parser.add_argument('--reuse-scenes',action='store_true')
    args=parser.parse_args()
    pairs=list(json_rows(args.trial/'metric-pairs.jsonl'))
    config=read_json(args.trial/'metric-config.json')
    gt={row['frame']:row for row in json_rows(args.trial/'metric-gt.jsonl')}
    report=dict(pair=pair_audit(args.trial,pairs,config),mode=config['case'])
    if config['case']=='plane':
        report['plane']=plane_audit(args.trial,pairs,gt)
    else:
        if not args.scene or (not args.native and not args.reuse_scenes):
            parser.error('metric replay requires --scene and --native or --reuse-scenes')
        if not args.reuse_scenes:
            native_replay(args.trial,pairs,config,args.native,args.scene)
        wall=args.scene.with_suffix('.timing')
        if wall.exists():
            report['ingest_wall_ms_p95']=p95([int(line)/1e6 for line in wall.read_text().splitlines()])
        report['metric'],samples=metrics(args.trial,pairs,config,gt,list(json_rows(args.scene)))
        if args.samples:
            args.samples.write_text(''.join(json.dumps(row,separators=(',',':'))+'\n' for row in samples))
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='plane'}))
    if 'plane' in report and not report['plane']['passed']:
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
