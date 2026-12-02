#!/usr/bin/env python3
"""Apply the frozen M11-2 gates and retain artifact hashes across episodes."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from audit_m11_metric_world import native_replay, read_pixels, summarize
from evidence_io import json_rows, read_json
from plot_m11_metric_world import plot_errors, plot_scene


OBJECT_EPISODES=('static-11','static-29','moving-11','moving-29')


def manifest(run):
    result={}
    paths=('trial/metric-config.json','trial/metric-pairs.jsonl','trial/metric-gt.jsonl',
           'trial/localization-sensors.jsonl','trial/trace.jsonl.gz','trial/result.json','server-trial.json')
    for name in paths:
        with (run/name).open('rb') as stream:
            digest=hashlib.sha256()
            for block in iter(lambda:stream.read(1024*1024),b''):
                digest.update(block)
        result[name]=dict(bytes=(run/name).stat().st_size,sha256=digest.hexdigest())
    return result


def exercise(root, native):
    trial=root/'static-11'/'trial'
    cfg=read_json(trial/'metric-config.json')
    pairs=list(json_rows(trial/'metric-pairs.jsonl'))
    cache=root/'replay-checks'
    cache.mkdir(exist_ok=True)
    results={}
    for scenario in ('misaligned','unassociated','missing'):
        output=cache/f'{scenario}.jsonl'
        native_replay(trial,pairs[22:25],cfg,native,output,scenario)
        values=list(json_rows(output))
        if scenario=='unassociated':
            assert all(s['accepted'] and s['status']==1 and s['corridor']['status']==2 and s['detector_empty']
                       for s in values)
        else:
            reason=4 if scenario=='misaligned' else 8
            assert all(not s['accepted'] and s['status']==2 and s['reason']==reason for s in values)
        results[scenario]=len(values)
    plane=root/'plane-02'/'trial'
    cfg=read_json(plane/'metric-config.json')
    originals=[pair for pair in json_rows(plane/'metric-pairs.jsonl') if 'depth' in pair]
    output=cache/'observed-empty.jsonl'
    native_replay(plane,originals,cfg,native,output)
    blank=list(json_rows(output))
    assert all(s['accepted'] and s['status']==0 and s['corridor']['status']==0 and s['detector_empty']
               for s in blank)
    results['observed_empty']=len(blank)
    baseline=cache/'repeated.jsonl'
    cfg=read_json(trial/'metric-config.json')
    native_replay(trial,pairs,cfg,native,baseline)
    original=root/'static-11'/'scenes.jsonl'
    assert baseline.read_bytes()==original.read_bytes()
    results['deterministic_rows']=len(pairs)
    return results


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('--native',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    root=args.root
    output=args.output
    output.mkdir(exist_ok=True,parents=True)

    plane_report=read_json(root/'plane-02'/'audit.json')
    assert plane_report['plane']['passed']
    by_mode={'static':[],'moving':[]}
    episodes={}
    models=set()
    for name in ('plane-02',*OBJECT_EPISODES):
        run=root/name
        driver=read_json(run/'server-trial.json')
        cfg=read_json(run/'trial'/'metric-config.json')
        report=read_json(run/'audit.json')
        models.add(cfg['model_sha256'])
        pairs=list(json_rows(run/'trial'/'metric-pairs.jsonl'))
        assert report['pair']['coverage']>=.95 and not cfg['errors']
        assert driver['status']=='COMPLETE_ISOLATED_RUN', (name,driver['status'])
        asset_count=0
        for pair in pairs:
            if 'rgb' in pair:
                read_pixels(run/'trial',pair['rgb'])
                asset_count+=1
        if cfg['case']!='plane':
            items=list(json_rows(run/'samples.jsonl'))
            by_mode[cfg['case']].extend(items)
            states=Counter(track['reason'] for s in json_rows(run/'scenes.jsonl')
                           for track in s['tracks'] if track['status']==2)
            report['unavailable_track_reasons']={str(k):v for k,v in states.items()}
            work=read_json(run/'work.json')
            assert work['independently_verified_settlements']==1100
            report['native_actual_ev']=dict(status=work['status'],intervals=work['intervals'],
                                          settlements=work['independently_verified_settlements'])
        episodes[name]=dict(raw_path=str(run),wall_elapsed_s=driver['elapsed_wall_seconds'],
                            episode=cfg['episode'],source_assets=manifest(run),
                            rgb_hashes_verified=asset_count,**report)
    assert len({e['episode'] for e in episodes.values()})==5 and len(models)==1
    modes={mode:summarize(rows) for mode,rows in by_mode.items()}
    combined=summarize(by_mode['static']+by_mode['moving'])
    for data in (*modes.values(), combined):
        for interval in data['bins'].values():
            assert interval['gt']>=30 and interval['coverage']>=.95 and interval['normalized_p95']<=1, interval
        velocity=data['velocity']
        assert velocity['coverage']>=.90 and velocity['world_p95_mps']<=.50 and velocity['relative_p95_mps']<=.50,velocity
    faults=exercise(root,args.native)
    chosen=root/'moving-29'
    plot_scene(chosen/'trial',list(json_rows(chosen/'scenes.jsonl')),
               list(json_rows(chosen/'samples.jsonl')),output/'metric-scene.png')
    plot_errors(modes,output/'metric-errors.png')
    results=dict(status='M11-2 CLOSED — Metric World Model Functional Integration',
                 pooled=combined,modes=modes,episodes=episodes,replay_checks=faults,model_sha256=models.pop())
    first_plane=root/'plane-01'
    if first_plane.is_dir():
        results['earlier_plane_attempt']=dict(raw_path=str(first_plane),
            scope='First-hit raycast only. Incomplete independent road-surface evidence.',
            source_assets=manifest(first_plane))
    (output/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(pooled=combined, modes=modes, replay_checks=faults)))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
