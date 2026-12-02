"""Render compact M11 evaluation and shadow figures from recorded metrics."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from evidence_io import read_json as read


def format_axes(axis):
    axis.spines[['top', 'right']].set_visible(False)
    axis.grid(alpha=.17)
    axis.set_axisbelow(True)


def render(model, shadow_file, output):
    training = read(model/'training.json')
    evaluation_path = model/('independent-evaluation.json' if training['scope']=='formal' else 'pilot-evaluation.json')
    evaluation = read(evaluation_path)
    shadow = read(shadow_file)
    parity = read(model/'parity.json')
    gru = evaluation['models']['gru']
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.titlesize': 12})
    fig, axes = plt.subplots(3, 2, figsize=(11.6, 10.5), layout='constrained')
    caption = 'Independent metrics and validation replay' if training['scope']=='formal' else 'Pilot evaluation'
    fig.suptitle(f'StrataDrive M11-4 · {caption}', fontsize=19, fontweight='bold')
    blue, rust, gray = '#176a86', '#b04729', '#526170'
    for axis in axes.flat:
        format_axes(axis)

    ax=axes[0,0]
    trials = shadow['runs']
    best = next((t['head_examples'][0] for t in trials if t['head_examples']), None)
    worst = max((r for t in trials for r in t['failures']),key=lambda x:x['fde_m'],default=None)
    for sample,name,style in [(best,'nominal', '-'),(worst,'largest FDE','--')]:
        if sample is None:
            continue
        for key,label,color in [('teacher','Classical',blue),('learned','Learned',rust)]:
            xy=np.asarray(sample[key])
            ax.plot(xy[:,0],xy[:,1],style,color=color,label=f'{label} · {name}')
    ax.scatter([0],[0],color=gray,s=12,zorder=4)
    ax.set(xlabel='Forward [m]',ylabel='Left [m]',title='Plan overlay in the anchor frame')
    if best:
        ax.legend(fontsize=8)
    ax=axes[0,1]
    if worst:
        horizon=np.arange(21)*.1
        teacher, learned = np.asarray(worst['teacher']), np.asarray(worst['learned'])
        ax.plot(horizon,teacher[:,3],color=blue,label=f"Classical · risk {worst['classical_risk']:.3f}")
        ax.plot(horizon,learned[:,3],color=rust,label=f"Learned · risk {worst['learned_risk']:.3f}")
        ax.legend(fontsize=8)
    ax.set(xlabel='Horizon [s]',ylabel='Speed [m/s]',title='Speed for largest observed endpoint error')

    ax=axes[1,0]
    cases = list(gru['scenarios'])
    index = np.arange(len(cases))
    for i,(key,label,color) in enumerate([('ade_p95_m','ADE p95 [m]',blue),
                                           ('fde_p95_m','FDE p95 [m]',rust),
                                           ('target_speed_mae_mps','Target MAE [m/s]',gray)]):
        ax.bar(index+.24*(i-1),[gru['scenarios'][case][key] for case in cases],.23,label=label,color=color)
    ax.set_xticks(index,cases)
    ax.set_title('GRU errors by scenario')
    ax.legend(fontsize=8)
    ax=axes[1,1]
    for name,color in [('gru',blue),('mlp',rust)]:
        history=training['history'][name]
        ax.plot([r['epoch'] for r in history],[r['train_loss'] for r in history],'--',color=color,label=f'{name.upper()} train')
        ax.plot([r['epoch'] for r in history],[r['validation_loss'] for r in history],color=color,label=f'{name.upper()} validation')
    ax.set(xlabel='Epoch',ylabel='Loss',title='Train and validation loss',yscale='log')
    ax.legend(fontsize=8,ncol=2)

    ax=axes[2,0]
    if gru['risk_roc']:
        for name,color in [('gru',blue),('mlp',rust)]:
            result = evaluation['models'][name]
            points=np.asarray(result['risk_roc'])
            ax.plot(points[:,0],points[:,1],color=color,label=f"{name.upper()} AUC {result['risk_roc_auc']:.3f}")
        ax.plot([0,1],[0,1],':',color=gray)
        ax.legend(fontsize=8)
        ax.set(xlabel='False positive rate',ylabel='True positive rate',xlim=(0,1),ylim=(0,1))
    else:
        ax.text(.5,.55,f"{gru['risk_positive']} positives in {gru['risk_labeled']} labeled releases",
                ha='center',va='center',transform=ax.transAxes,color=gray)
        ax.set(xticks=[],yticks=[])
    ax.set_title('Risk ROC')
    ax=axes[2,1]
    from collections import Counter
    states=Counter()
    for trial in trials:
        states.update({k:v for k,v in trial['dispositions'].items() if k!='gate_rejected'})
        states.update({'gate · '+k:v for k,v in trial['gate_reasons'].items()})
    order=sorted(states,key=states.get)
    ax.barh(order,[states[k] for k in order],color=[blue if k=='accepted' else rust for k in order])
    ax.set(xlabel='Releases',title='Native shadow dispositions')
    ax.text(1,.05,f"Native ORT p95 {parity['native_wall_ms']['p95']:.3f} ms\n"
                  f"Maximum three-way difference {max(parity['max_abs_error'].values()):.2g}",
            ha='right',va='bottom',transform=ax.transAxes,color=gray,fontsize=8)
    fig.savefig(output,dpi=144)
    plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model',type=Path)
    parser.add_argument('shadow',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    render(args.model,args.shadow,args.output)


if __name__=='__main__':
    main()
