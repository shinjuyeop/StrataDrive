#!/usr/bin/env python3
"""Plot original RGB, approved trajectory and independent physical response."""
import argparse
import gzip
import math
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np

from evidence_io import json_rows


def rgb_image(trial, row):
    with gzip.open(trial/row['rgb']['path'],'rb') as archive:
        return np.frombuffer(archive.read(),dtype=np.uint8).reshape(1536,2560,4)


def clip(trial, audit, output):
    from PIL import Image, ImageDraw

    physical = list(json_rows(audit/'evaluation-only.jsonl'))
    origin=physical[0]['ns']
    marker=next((row['stop_trigger_ns'] for row in physical if row['stop_trigger_ns']),origin+18_000_000_000)
    pairs=[row for row in json_rows(trial/'metric-pairs.jsonl') if row.get('rgb') and
           marker-1_500_000_000<=row['source_ns']<=marker+2_500_000_000]
    pictures=[]
    for row in pairs[::3]:
        rgb=rgb_image(trial,row)
        frame=Image.fromarray(rgb[::6,::6,2::-1]).convert('RGB')
        canvas=ImageDraw.Draw(frame)
        for detection in row['detections']:
            canvas.rectangle(tuple(pixel/6 for pixel in detection['box']),outline='#ffac43',width=2)
        canvas.rectangle((8,8,204,29),fill='#182528')
        elapsed=(row['source_ns']-origin)*1e-9
        canvas.text((14,13),f'{elapsed:05.2f} s   RGB frame {row["frame"]}',fill='white')
        pictures.append(frame.quantize(colors=80))
    if not pictures:
        raise ValueError('no image samples in the recorded window')
    pictures[0].save(output,save_all=True,append_images=pictures[1:],duration=300,loop=0,optimize=True)


def plot(trial, audit, output, reference_audit=None):
    physical = list(json_rows(audit/'evaluation-only.jsonl'))
    releases, learned = [], {}
    for row in json_rows(trial/'trace.jsonl'):
        native=row['native']
        if r:=native.get('classical'):
            releases.append(r)
        if r:=native.get('learned_shadow'):
            learned[r['release_ns']]=r
    released = [r for r in releases if r['reason']==0]
    if not released:
        raise ValueError('no accepted plan to visualize')
    candidates = [r for r in released if r['candidate']['normal_stop']] or [
        r for r in released if r['limits'][9] and r['pose']['state'][3]>.60]
    representative = candidates[0] if candidates else released[len(released)*2//3]
    first_protection = next((r for r in physical if r['protection_detection_ns']), None)
    fallback = next((row['ns'] for old,row in zip(physical,physical[1:])
                     if old.get('authority')==2 and row.get('authority')==1), None)
    transition = first_protection['protection_detection_ns'] if first_protection else fallback
    if transition and learned:
        before = [r for r in released if r['release_ns'] < transition and learned.get(r['release_ns'], {}).get('raw')]
        if before:
            representative = before[-1]
    pair = next(r for r in json_rows(trial/'metric-pairs.jsonl') if r['frame']==representative['scene']['stamp'][2])
    pixels = rgb_image(trial,pair)
    figure, axes = plt.subplots(2,3,figsize=(15,8),layout='constrained')
    image, bird, speed, margin, coverage, selection = axes.flatten()
    image.imshow(pixels[::2,::2,2::-1])
    image.axis('off')
    image.set_title(f"Original 2K RGB · scene {pair['frame']}")
    for d in pair['detections']:
        x,y,x2,y2=d['box']
        image.add_patch(Rectangle((x/2,y/2),(x2-x)/2,(y2-y)/2,fill=False,ec='#ffab47',lw=2))
    c = representative['scene']['corridor']
    bird.axhspan(-c[4],c[4],xmin=0,xmax=1,color='#eef3f4')
    capture = representative['capture_pose']['state']
    start = representative['pose']['state']
    displacement = (math.cos(capture[2])*(start[0]-capture[0])+math.sin(capture[2])*(start[1]-capture[1]))
    bird.axvspan(c[1]-displacement,c[2]-displacement,color='#b0d9cf',alpha=.55,label='Depth support')
    traj = representative['candidate']['trajectory']
    bird.plot([p[0] for p in traj],[p[1] for p in traj],'.-',color='#004c77',label='Classical plan')
    learned_plan=learned.get(representative['release_ns'],{})
    comparison=learned_plan.get('raw')
    if comparison:
        bird.plot(comparison[:84:4],comparison[1:84:4],'.--',color='#bf551d',label='Learned candidate')
    if adjusted:=learned_plan.get('adjusted'):
        bird.plot([p[0] for p in adjusted],[p[1] for p in adjusted],'.:',color='#7a459b',label='Adjusted candidate')
    bird.add_patch(Rectangle((-1.2,-.94),5.06,1.88,fill=False,color='#335267',label='Ego footprint'))
    stop = representative['limits'][7]
    bird.axvline(stop,color='#995225',ls=':',label='Conservative stop travel')
    for track in representative['scene']['tracks']:
        if r:=track['relative']:
            bird.errorbar(r[0],r[1],yerr=2*r[3],xerr=2*r[2],fmt='o',color='#a92b33',capsize=2)
    bird.set(xlim=(-1.5,min(26,max(7,c[2]-displacement+4))),ylim=(-3,3),xlabel='Ego forward (m)',ylabel='Ego left (m)')
    bird.legend(loc='upper right',fontsize=7)
    start_ns=physical[0]['ns']
    t=[r['t'] for r in physical]
    plan_t=[(r['release_ns']-start_ns)*1e-9 for r in released]
    marked=((transition or representative['release_ns'])-start_ns)*1e-9
    speed.plot(t,[r['speed'] for r in physical],label='CARLA physical')
    reference=list(json_rows(reference_audit/'evaluation-only.jsonl')) if reference_audit else []
    if reference:
        speed.plot([r['t'] for r in reference],[r['speed'] for r in reference],':',label='Classical physical')
    speed.plot(plan_t,[r['candidate']['target_mps'] for r in released],'--',label='Classical at 0.2 s')
    if learned:
        raw=[r for r in learned.values() if 'raw' in r]
        speed.plot([(r['release_ns']-start_ns)*1e-9 for r in raw],
                   [r['raw'][84] for r in raw],':',color='#bf551d',label='Learned at 0.2 s')
    speed.plot(t,[r['selected_speed'] for r in physical],alpha=.65,label='50 Hz force-governed')
    speed.set(ylabel='Speed (m/s)',xlabel='Simulation time (s)')
    speed.legend(fontsize=8)
    margin.plot(plan_t,[r['limits'][7]+1 for r in released],label='Brake distance + 1 m')
    if any(r['gap'] is not None for r in physical):
        margin.plot(t,[r['gap'] for r in physical],label='Independent GT OBB gap')
        margin.plot(plan_t,[r['limits'][5] for r in released],label='Conservative object gap')
        margin.plot(plan_t,[r['limits'][4] for r in released],'--',label='Clear forward extent')
        if reference:
            margin.plot([r['t'] for r in reference],[r['gap'] for r in reference],':',label='Classical GT gap')
    margin.set(ylabel='Distance (m)',xlabel='Simulation time (s)')
    margin.legend(fontsize=8)
    if reference and learned:
        x0,y0,yaw0=physical[0]['ego_gt']
        c,s=math.cos(yaw0),math.sin(yaw0)
        for rows,label in ((reference,'Classical physical'),(physical,'Supervised physical')):
            points=[(c*(x-x0)+s*(y-y0),-s*(x-x0)+c*(y-y0)) for x,y,_ in (r['ego_gt'] for r in rows)]
            coverage.plot(*zip(*points),label=label)
        coverage.set(ylabel='Left from spawn (m)',xlabel='Forward from spawn (m)')
        coverage.grid(alpha=.2)
    else:
        coverage.plot(plan_t,[r['limits'][4] for r in released],label='Clear forward extent')
        coverage.plot(plan_t,[r['limits'][6] for r in released],label='Position uncertainty')
        coverage.set(ylabel='Distance (m)',xlabel='Simulation time (s)')
    coverage.legend(fontsize=8)
    selection.plot(t,[r['pressure_pa']/1000 if r['pressure_pa'] is not None else None for r in physical],label='Original Brake Actual')
    reasons=[((r['release_ns']-start_ns)*1e-9,r['reason']) for r in releases if r['reason']]
    for instant,reason in reasons:
        selection.axvline(instant,color='#ac2939',label=f'Gate rejection {reason}')
    protection=next((r['t'] for r in physical if r['protection']),None)
    if any(r.get('authority') for r in physical):
        modes={1:('Classical authority','#2d76a5'),2:('Learned authority','#2d8758'),3:('Protection','#ac2939'),
               4:('NormalStop braking','#a97923'),5:('StopLease hold','#6c5286')}
        start,active=0,0
        shown=set()
        for end,row in enumerate(physical):
            state=3 if row['protection'] else row['authority']
            if state!=3 and (row['normal_stop'] or row['handoff_ns']):
                state=5
            elif row['stop_trigger_ns'] and state!=3:
                state=4
            if state==active and end<len(physical)-1:
                continue
            if active in modes:
                label,color=modes[active]
                selection.axvspan(t[start],t[end],color=color,alpha=.14,label=label if active not in shown else None)
                shown.add(active)
            start,active=end,state
    elif protection is not None:
        selection.axvspan(protection,t[-1],color='#ac2939',alpha=.15,label='Protection')
    if protection is not None:
        selection.axhline(1000,color='#995225',ls=':',lw=1,label='Protection threshold (1 MPa)')
    elif any(r['stop_trigger_ns'] for r in physical):
        selection.axhline(45,color='#995225',ls=':',lw=1,label='Normal brake threshold (45 kPa)')
    selection.set(ylabel='Pressure (kPa)',xlabel='Simulation time (s)')
    selection.legend(fontsize=8)
    for panel in (speed,margin,selection) if reference and learned else (speed,margin,coverage,selection):
        panel.grid(alpha=.2)
        panel.set_xlim(t[0],t[-1])
        panel.axvline(marked,color='#777',ls=':',lw=1)
    figure.savefig(output,dpi=145)
    plt.close(figure)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('trial',type=Path)
    p.add_argument('audit',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--replay-gif',type=Path)
    p.add_argument('--reference-audit',type=Path)
    a=p.parse_args()
    plot(a.trial,a.audit,a.output,a.reference_audit)
    if a.replay_gif:
        clip(a.trial,a.audit,a.replay_gif)
