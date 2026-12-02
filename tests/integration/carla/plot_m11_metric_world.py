"""Compact render of existing metric replay and evaluation records."""
from collections import defaultdict
import math

import numpy as np

from audit_m11_metric_world import array, read_pixels
from evidence_io import json_rows


def plot_scene(trial, scenes, samples, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Ellipse, Rectangle

    usable=[scene for scene in scenes if scene['accepted'] and sum(t['status']==1 for t in scene['tracks'])>=3]
    scene=usable[len(usable)//3]
    source=next(row for row in json_rows(trial/'metric-pairs.jsonl') if row['frame']==scene['frame'])
    rgb=array(read_pixels(trial, source['rgb']))[:, :, 2::-1]
    fig, axes=plt.subplots(2, 2, figsize=(12, 8), layout='constrained')
    ax=axes[0,0]
    ax.imshow(rgb)
    for track in scene['tracks']:
        if track['status']==2:
            continue
        x0,y0,x1,y1=track['box']
        color=f"C{track['id']%10}"
        rel=(f" | rel {track['relative_velocity'][0]:+.2f} m/s" if track['status']==1 else ' | position only')
        ax.add_patch(Rectangle((x0,y0),x1-x0,y1-y0,fill=False,color=color,linewidth=1.5))
        ax.text(x0,y1+18,f"#{track['id']}  {track['range_m']:.1f} m"+rel,fontsize=8,color='white',
                bbox=dict(facecolor=color, edgecolor='none', pad=2))
    ax.set_title(f"Original RGB and metric detections · frame {scene['frame']}")
    ax.axis('off')

    ax=axes[0,1]
    corridor=scene['corridor']
    width=corridor['half_width_m']
    for start,end,color,label in (
            (0,corridor['blind_to_m'],'#dedede','Near blind'),
            (corridor['blind_to_m'],corridor['clear_to_m'],'#b6dcd4','Depth-observed'),
            (corridor['clear_to_m'],corridor['far_limit_m'],'#eedfba','Beyond clear support')):
        ax.add_patch(Rectangle((start,-width),end-start,2*width,facecolor=color,edgecolor='none',label=label))
    if corridor['first_obstacle_m'] is not None:
        ax.axvline(corridor['first_obstacle_m'],color='#8a4518',linestyle='--',label='First obstruction')
    for track in scene['tracks']:
        if track['status']==2:
            continue
        color=f"C{track['id']%10}"
        x,y=track['ego_m']
        ax.scatter(x,y,color=color)
        sx,sy=track['sigma_position_m']
        ax.add_patch(Ellipse((x,y),4*sx,4*sy,color=color,alpha=.25))
        ax.annotate(f"#{track['id']}",(x,y),xytext=(4,3),textcoords='offset points')
    ax.plot(0,0,'k^')
    ax.set(title='Capture-time ego view and 2σ position margins',
           xlabel='Forward from rear axle (m)',ylabel='Left (m)',xlim=(-.5,30),ylim=(-5,5))
    ax.legend(loc='lower right',fontsize=8,ncol=2)

    ax=axes[1,0]
    position=scene['capture_state']
    c,s=math.cos(position[2]),math.sin(position[2])
    rotate=np.array([[c,s],[-s,c]])
    groups=defaultdict(list)
    for row in samples:
        if 'distance_error_m' in row:
            groups[row['name']].append(row)
    for i,(name, group) in enumerate(sorted(groups.items())):
        gt=np.array([r['world_m'] for r in group])-position[:2]
        estimate=np.array([r['estimate']['world_m'] for r in group])-position[:2]
        ax.plot(*(gt@rotate.T).T,color=f'C{i}',linestyle='--',linewidth=1.6,label=f'{name} GT')
        ax.plot(*(estimate@rotate.T).T,color=f'C{i}',marker='.',markersize=2,linewidth=1,label=f'{name} EKF + depth')
    ax.set(title='Observed surfaces and independent OBB reference',
           xlabel='Forward in selected ego axes (m)',ylabel='Left in selected ego axes (m)')
    ax.legend(fontsize=8,ncol=2)

    ax=axes[1,1]
    for i,(name, group) in enumerate(sorted(groups.items())):
        ax.scatter([r['range_m'] for r in group],[r['distance_error_m'] for r in group],
                   s=6,alpha=.55,color=f'C{i}',label=name)
    distance=np.linspace(2,25,100)
    ax.plot(distance,np.maximum(.35,.05*distance),color='#343434',linestyle='--',label='Distance gate')
    for boundary in (5,12):
        ax.axvline(boundary,color='#aaaaaa',linewidth=.7)
    ax.set(title='Absolute distance errors by reference range',
           xlabel='GT visible surface range (m)',ylabel='Absolute error (m)',xlim=(2,25))
    ax.legend(fontsize=8)
    fig.savefig(output,dpi=115)
    plt.close(fig)


def plot_errors(modes, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, (distance,speed)=plt.subplots(1,2,figsize=(10,3.7),layout='constrained')
    x=np.arange(3)
    for i,(mode,data) in enumerate(modes.items()):
        color=('C0','C1')[i]
        distance.bar(x+(i-.5)*.30,[item['distance_p95_m'] for item in data['bins'].values()],
                     width=.28,color=color,label=mode)
        velocity=data['velocity']
        speed.bar(x[:2]+(i-.5)*.30,[velocity['world_p95_mps'],velocity['relative_p95_mps']],
                  width=.28,color=color,label=mode)
    distance.set(title='Distance error by range',xticks=x,xticklabels=['2–5 m','5–12 m','12–25 m'],
                 ylabel='Absolute error p95 (m)')
    speed.axhline(.50,color='#343434',linestyle='--',label='Acceptance limit')
    speed.set(title='Velocity-vector error',xticks=x[:2],xticklabels=['World','Ego-relative'],
              ylabel='Vector error p95 (m/s)',ylim=(0,.56))
    distance.legend()
    speed.legend()
    fig.savefig(output,dpi=120)
    plt.close(fig)
