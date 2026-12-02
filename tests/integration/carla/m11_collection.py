#!/usr/bin/env python3
"""Freeze independently grouped routes and run the original owned CARLA probe."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import traceback

from m8_route_contract import REAR, load_route

ROOT = Path(__file__).resolve().parents[3]
PROFILE = ROOT/'profiles'
METRIC = PROFILE/'m11-metric-world-v1.json'


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else hashlib.sha256(file.read()).hexdigest()


def write(path, value):
    with path.open('x') as file:
        json.dump(value,file,indent=2)
        file.write('\n')


def freeze(specification, output, maps):
    import carla

    spec=json.loads(specification.read_text())
    base=json.loads((PROFILE/'m11-classical-v1.json').read_text())
    localization=json.loads((PROFILE/'m11-localization-v1.json').read_text())
    output.mkdir(exist_ok=True,parents=True)
    registrations=[]
    used_seeds=set()
    used_roads={}
    for split, definition in spec['splits'].items():
        town=definition['map']
        xodr=maps/(town+'.xodr')
        road_map=carla.Map(town,xodr.read_text())
        cursor=0
        # Balance conditions throughout acquisition so an interrupted campaign retains coverage.
        counts=definition['counts']
        for index in range(max(counts)):
            for case, count in zip(spec['cases'],counts):
                if index>=count:
                    continue
                name=f'{split}-{case}-{index:02}'
                seed=definition['seed_start']+cursor
                cursor+=1
                assert seed not in used_seeds
                used_seeds.add(seed)
                condition=json.loads(json.dumps(base['cases'][case]))
                family=condition['route']
                road,s=definition[family]
                group=f'{town}:{road}'
                assert used_roads.get(group,split)==split
                used_roads[group]=split
                start=s+(index%5)*.75
                point=road_map.get_waypoint_xodr(road,-1,start)
                points=[]
                for step in range(spec['route_points']):
                    transform=point.transform
                    points.append(dict(x=transform.location.x,y=transform.location.y,z=transform.location.z,
                        yaw=transform.rotation.yaw,pitch=transform.rotation.pitch,road=point.road_id,
                        lane=point.lane_id,width=point.lane_width,junction=point.is_junction))
                    if step+1<spec['route_points']:
                        following=point.next(spec['route_spacing_m'])
                        if len(following)!=1:
                            raise ValueError(f'branched collection route {name}')
                        point=following[0]
                condition.update(first=0,last=len(points)-1)
                # Disjoint parameter sets and scripts are registered by split before acquisition.
                offset={'train':0,'validation':1,'evaluation':2}[split]
                target=condition.get('target')
                if case=='f03-car':
                    target.update(x_m=14.8+.7*offset+.18*(index%4),y_m=.08*offset)
                elif case=='f03-pedestrian':
                    if index==0:
                        target.update(x_m=12.9+.5*offset,y_m=-2.3-.13*offset,
                                      cross_speed_mps=.26+.02*offset,stop_after_ticks=900+20*offset)
                    else:
                        target.update(direction='oncoming',x_m=18.8+.55*offset+.60*(index%4),
                            y_m=.16*offset+.08*(index%2),cross_speed_mps=.92+.06*offset+.04*(index%3),
                            stop_after_ticks=1010+23*offset+18*(index%4))
                elif case=='f04':
                    target.update(x_m=7.9+.6*offset+.22*(index%4),speed_mps=.92+.08*offset+.035*(index%3))
                directory=output/'registrations'/name
                directory.mkdir(parents=True)
                route=directory/'route.json'
                write(route,dict(schema='m11-collection-route-v1',map=town,xodr_sha256=digest(xodr),
                    rear_axle_actor_m=REAR,ticks=condition['ticks'],completion_m=10,seed=seed,points=points))
                load_route(route,collection=True)
                case_profile=directory/'classical.json'
                write(case_profile,dict(base,cases={case:condition},
                    near_field_basis='Owned flat non-junction lane. One registered target, initially outside the blind strip.'))
                loc=directory/'localization.json'
                write(loc,dict(localization,seeds=[seed]))
                registrations.append(dict(name=name,split=split,case=case,seed=seed,route=family,map=town,
                    road_group=group,start_s=start,target=target,ticks=condition['ticks'],
                    files={p.name:digest(p) for p in (route,case_profile,loc)},xodr_sha256=digest(xodr)))
    write(output/'manifest.json',dict(schema=spec['schema'],baseline=spec['baseline'],
        specification_sha256=digest(specification),episodes=registrations))
    return len(registrations)


def collect(root, engine, source, python, fixture, native, model, models, ports, splits, names=None,
            retry_failed=False, reuse_worlds=False, startup_seconds=600):
    episodes=json.loads((root/'manifest.json').read_text())['episodes']
    if names:
        selected=set(names)
        episodes=[episode for episode in episodes if episode['name'] in selected]
        if {episode['name'] for episode in episodes} != selected:
            raise ValueError('unknown frozen episode name')
    if len(set(ports)) != len(ports) or any(abs(a-b)<3 for i,a in enumerate(ports) for b in ports[i+1:]):
        raise ValueError('CARLA RPC, streaming and secondary ports may not overlap')
    queues=[[] for _ in ports]
    for i,episode in enumerate(e for e in episodes if e['split'] in splits):
        queues[i%len(ports)].append(episode)
    env=dict(os.environ, PYTHONPATH=os.pathsep.join((str(ROOT),str(ROOT/'tests/integration/perception'))))
    available=shutil.disk_usage(root).free
    left=sum(not (root/e['split']/e['name']/'trial/result.json').exists() for q in queues for e in q)
    if available<left*3_000_000_000+12_000_000_000:
        raise RuntimeError('insufficient disk reserve for original RGB, Depth and native proof')
    def run_queue(port, queue, server):
        failed=[]
        for episode in queue:
            name=episode['name']
            path=root/episode['split']/name
            reg=root/'registrations'/name
            if path.exists():
                report=path/'server-trial.json'
                status=json.loads(report.read_text())['status'] if report.exists() else 'IN_PROGRESS'
                if status in ('COMPLETE_ISOLATED_RUN','IN_PROGRESS') or not retry_failed:
                    continue
                attempt=root/'attempts'/name
                attempt.mkdir(parents=True,exist_ok=True)
                path.rename(attempt/f'{len(list(attempt.iterdir()))+1:03}')
            try:
                path.mkdir(parents=True)
            except FileExistsError:
                continue
            assert all(digest(reg/name)==value for name,value in episode['files'].items())
            argv=['python3',str(ROOT/'tests/integration/carla/m7_1o_run.py'),'--engine',str(engine),
                '--source',str(source),'--python',str(python),'--fixture',str(fixture),
                '--runtime',str(path/'runtime'),'--output',str(path/'trial'),'--native-actual',str(native),
                '--startup-seconds',str(startup_seconds),'--vehicle-substeps','320','--solver-work','--held-steer-sleep',
                '--simulation-continuous','--cameras','--classical-collection','--rpc-port',str(port),
                '--ticks',str(episode['ticks']),'--route-profile',str(reg/'route.json'),
                '--localization',str(reg/'localization.json'),'control',episode['route'],str(episode['seed']),
                '--classical',str(reg/'classical.json'),'--metric-camera',str(METRIC),episode['case'],str(model),str(models)]
            print('start',name,port,flush=True)
            with (path/'runner.log').open('x') as file:
                if server:
                    from m7_1o_run import main as run_owned
                    report=path/'server-trial.json'
                    try:
                        returned=run_owned(argv[2:],server)
                    except Exception:
                        error=traceback.format_exc()
                        if not report.exists():
                            write(report, dict(status='SUPERVISOR_FAIL',error=error))
                        file.write(error)
                        returned=1
                    if report.exists():
                        file.write(report.read_text())
                else:
                    returned=subprocess.run(argv,cwd=ROOT,env=env,stdout=file,stderr=subprocess.STDOUT).returncode
            print('end',name,returned,flush=True)
            if returned:
                failed.append(name)
        return failed

    def worker(port, queue):
        if not reuse_worlds:
            return run_queue(port,queue,None)
        from m7_1o_run import CollectionServer
        server=CollectionServer(root/'world-startup.lock')
        # Group only compatible server launch recipes. Each reuse still reloads the CARLA world.
        queue=sorted(queue,key=lambda e:(e['map'],e['case']=='f03-pedestrian'))
        try:
            return run_queue(port,queue,server)
        finally:
            status=server.close()
            if status not in (None,130):
                raise RuntimeError(f'owned collection server {port} exit {status}')

    if reuse_worlds:
        # The called M7 runner inherits this environment without exposing its private owner key.
        os.environ['PYTHONPATH']=env['PYTHONPATH']
    with ThreadPoolExecutor(max_workers=len(ports)) as executor:
        jobs=[executor.submit(worker,port,queue) for port,queue in zip(ports,queues)]
        failed=[name for job in jobs for name in job.result()]
    if failed:
        raise RuntimeError(f'incomplete registered episodes: {failed}')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='operation',required=True)
    freeze_args=sub.add_parser('freeze')
    for key in ('specification','output','maps'):
        freeze_args.add_argument(key,type=Path)
    collect_args=sub.add_parser('collect')
    for key in ('root','engine','source','python','fixture','native','model','models'):
        collect_args.add_argument(key,type=Path)
    collect_args.add_argument('--ports',type=int,nargs='+',default=[2200])
    collect_args.add_argument('--splits',nargs='+',default=['train','validation','evaluation'])
    collect_args.add_argument('--names',nargs='+',help='optional exact set from the frozen manifest')
    collect_args.add_argument('--retry-failed',action='store_true',help='archive a finished failed attempt before retrying')
    collect_args.add_argument('--reuse-worlds',action='store_true',help='reload worlds in the same owned CARLA process')
    collect_args.add_argument('--startup-seconds',type=int,choices=(600,1200),default=600,
                              help='wall-clock allowance for world loading before simulation begins')
    args=vars(parser.parse_args())
    mode=args.pop('operation')
    if mode=='freeze':
        print(freeze(**args))
    else:
        collect(**args)


if __name__=='__main__':
    main()
