"""Prepare, train, seal and evaluate the M11 checkpoint without opening held-out labels."""
import argparse
import json
import math
from pathlib import Path
import shutil

import numpy as np
import torch
from torch.nn import functional as F
from torch.utils.data import DataLoader, TensorDataset

from .dataset import SHAPES, arrays, normalization, overlap, pack_trial, sha256, verify_counts
from .model import Planner

ROOT = Path(__file__).resolve().parents[2]
RECEIPTS = ('trace.jsonl.gz', 'metric-config.json', 'metric-pairs.jsonl', 'classical-target-gt.jsonl',
            'localization-sensors.jsonl', 'frozen-route.json', 'route.txt')
ACQUISITION_CHECKS = {'dedicated_world', 'initial_clock', 'native_closed_loop_complete',
                      'all_receipts_settled_once', 'ego_destroyed', 'native_expected_exit',
                      'restored_settings_actors'}
THRESHOLDS = {'ade_p95_m': (.30, max), 'fde_p95_m': (.60, max),
              'target_speed_mae_mps': (.25, max), 'risk_roc_auc': (.70, min)}


def acceptance(metrics):
    return {key: metrics[key] is not None and compare(limit, metrics[key]) == limit
            for key, (limit, compare) in THRESHOLDS.items()}


def write(path, data):
    with path.open('x', encoding='utf-8') as file:
        json.dump(data, file, allow_nan=False, indent=2)
        file.write('\n')


def read(path):
    return json.loads(path.read_text())


def evaluator_files():
    return {str(p.relative_to(ROOT)): sha256(p) for p in [
        *sorted(Path(__file__).parent.glob('*.py')),
        Path(__file__).with_name('requirements.txt'),
        ROOT/'tests/integration/carla/audit_m11_classical.py',
        ROOT/'tests/integration/carla/audit_m11_localization.py',
        ROOT/'tests/integration/carla/evidence_io.py',
        ROOT/'central/safety/plan_gate.cpp',
        ROOT/'central/planning/classical_planner.cpp',
        ROOT/'central/planning/learned_planner.cpp',
        ROOT/'central/planning/learned_model.cpp',
        ROOT/'tests/integration/carla/m11_classical_replay.cpp',
    ]}


def recorded_acquisition(collection, record):
    path = collection/record['split']/record['name']/'trial'
    if not all((path/name).is_file() for name in (*RECEIPTS, 'result.json')):
        raise ValueError(f'incomplete acquisition: {path}')
    closure = read(path/'result.json')
    server = read(path.parent/'server-trial.json')
    passed = {check['name'] for check in closure['cases'] if check['status'] == 'PASS'}
    world = server['world_readiness']
    if (closure['status'] != 'PASS_FUNCTIONAL_NATIVE_SOLVER_WORK' or closure['settlements'] != record['ticks']
            or server['status'] != 'COMPLETE_ISOLATED_RUN' or not ACQUISITION_CHECKS <= passed
            or world['episode'] != read(path/'metric-config.json')['episode']):
        raise ValueError(f'original acquisition did not close cleanly: {path}')
    reused = server.get('reused_world')
    if reused and (world.get('reloaded_episode') != world['episode']
                   or world['episode'] == reused['previous_episode']):
        raise ValueError(f'CARLA did not renew the episode identity: {path}')
    if (read(path/'frozen-route.json')['seed'] != record['seed']
            or closure['route_fixture']['opendrive_sha256'] != record['xodr_sha256']):
        raise ValueError(f'seed or road differs from frozen acquisition: {path}')
    group = dict(route=record['map']+':'+record['route'], road=record['road_group'],
                 actor_script=json.dumps(record['target'], sort_keys=True) if record['target'] else
                 'empty:'+record['map'], seed=record['seed'])
    return record['name'], path, group


def official_records(collection, split, replacement=None):
    manifest = read(collection/'manifest.json')
    records = manifest['episodes']
    alternate = None
    if replacement is not None:
        supplement = read(replacement/'manifest.json')
        alternate, = supplement['episodes']
        original = next((item for item in records if item['name'] == alternate['name']), None)
        if (split != 'evaluation' or original is None or alternate['split'] != split
                or supplement['original_manifest_sha256'] != sha256(collection/'manifest.json')
                or supplement['replaces_unusable_episode'] != alternate['name']
                or supplement['schema'] != manifest['schema'] or supplement['baseline'] != manifest['baseline']
                or alternate['seed'] in {item['seed'] for item in records}
                or {k:v for k,v in alternate.items() if k not in ('seed','files')}
                != {k:v for k,v in original.items() if k not in ('seed','files')}):
            raise ValueError('replacement must preserve a registered independent condition and use an unused seed')
        old = collection/'registrations'/original['name']
        new = replacement/'registrations'/alternate['name']
        for file, seed_key in (('route.json', 'seed'), ('localization.json', 'seeds'), ('classical.json', None)):
            before, after = read(old/file), read(new/file)
            if seed_key:
                before.pop(seed_key)
                after.pop(seed_key)
            if before != after or sha256(new/file) != alternate['files'][file]:
                raise ValueError(f'replacement changed a frozen condition: {file}')
    for record in records:
        if record['split'] == split:
            if alternate and record['name'] == alternate['name']:
                yield recorded_acquisition(replacement, alternate)
            else:
                yield recorded_acquisition(collection, record)


def pilot_records():
    baseline = read(ROOT/'docs/test-plan/evidence/m11_classical_v1/results.json')
    for row in baseline['trials']:
        if row['metrics'].get('camera_dropout') or 'dropout' in row['raw_directory']:
            continue
        path = ROOT/row['raw_directory']
        # Only an engineering holdout. This is the historical, single-map campaign.
        yield path.parent.name, path, dict(seed=row['seed'], split='pilot-validation' if row['seed']==29
                                         else 'pilot-train')


def pack(records, output, replay, speed_caps=(), low_speed_force=None):
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    for name, path, group in records:
        item = pack_trial(path, output, name, group, replay, speed_caps, low_speed_force)
        rows.append(item)
        print(f'{name} audited {item["complete"]} windows', flush=True)
    write(output/'index.json', rows)
    return rows


def prepare(args):
    speed_caps = sorted(set(args.speed_caps))
    low_speed_force = args.low_speed_force
    if speed_caps and (not args.replay or not args.collection or
                       any(not math.isfinite(cap) or not 0 < cap <= 2 for cap in speed_caps)):
        raise ValueError('speed caps must be in (0, 2] and require the registered collection and native replay')
    if low_speed_force is not None and (not speed_caps or min(speed_caps) > .5 or
            any(not math.isfinite(force) or force <= 0 for force in low_speed_force)):
        raise ValueError('alternate force requires positive finite bounds and a low-speed cap')
    if args.collection:
        chosen = ('train', 'validation')
        output = args.output
        rows = {s: pack(official_records(args.collection, s), output/s, args.replay, speed_caps, low_speed_force)
                for s in chosen}
        overlap(rows)
        summaries = {s: verify_counts(rows[s], s) for s in chosen}
        dataset_hash = sha256(args.collection/'manifest.json')
    else:
        chosen = ('pilot-train', 'pilot-validation')
        output = args.output
        records = list(pilot_records())
        rows = {s: pack((r for r in records if r[2]['split']==s), output/s, args.replay) for s in chosen}
        summaries = {s: {'episodes': len(rows[s]), 'complete': sum(x['complete'] for x in rows[s]),
                         'nominal': sum(x['nominal'] for x in rows[s])} for s in chosen}
        dataset_hash = sha256(ROOT/'docs/test-plan/evidence/m11_classical_v1/results.json')
    manifest = dict(scope='formal' if args.collection else 'pilot', acquisition_sha256=dataset_hash,
                    split={s: dict(summaries[s], index_sha256=sha256(output/s/'index.json')) for s in chosen})
    if speed_caps:
        manifest.update(speed_caps=speed_caps, cap_teacher_sha256=sha256(args.replay))
    if low_speed_force is not None:
        manifest['low_speed_force_n'] = low_speed_force
    write(output/'dataset.json', manifest)
    print(json.dumps(manifest), flush=True)


def batches(data, batch_size, seed, shuffle=False):
    tensors = [torch.as_tensor(data[key]) for key in (*SHAPES, 'trajectory', 'target_speed', 'risk')]
    return DataLoader(TensorDataset(*tensors), batch_size=batch_size, shuffle=shuffle,
                      generator=torch.Generator().manual_seed(seed))


def loss(prediction, truth, weight):
    traj, speed, score = prediction
    target, target_speed, risk = truth
    position = F.smooth_l1_loss(traj[:, 1:, :2], target[:, 1:, :2])
    velocity = F.smooth_l1_loss(traj[:, 1:, 3], target[:, 1:, 3])
    angle = (1.-(traj[:, 1:, 2]-target[:, 1:, 2]).cos()).mean()
    labeled = risk >= 0
    loss_risk = F.binary_cross_entropy(score, risk.clamp_min(0), reduction='none')
    loss_risk = (loss_risk*labeled*torch.where(risk>0, weight, 1.)).sum()/labeled.sum().clamp_min(1)
    return position+velocity+angle+F.smooth_l1_loss(speed, target_speed)+.3*loss_risk


def inference(model, data):
    model.eval()
    outputs = [[], [], []]
    with torch.inference_mode():
        for batch in batches(data, 128, 0):
            for out, value in zip(outputs, model(*batch[:len(SHAPES)])):
                out.append(value.numpy())
    return tuple(np.concatenate(out) for out in outputs)


def roc(scores, labels):
    labels = labels.astype(bool)
    if not labels.any() or labels.all():
        return None, []
    order = np.argsort(-scores, kind='stable')
    sorted_score, truth = scores[order], labels[order]
    index = np.r_[np.nonzero(np.diff(sorted_score))[0], len(order)-1]
    tpr, fpr = np.cumsum(truth)[index]/truth.sum(), np.cumsum(~truth)[index]/(~truth).sum()
    tpr, fpr = np.r_[0., tpr], np.r_[0., fpr]
    return float(np.trapz(tpr, fpr)), np.column_stack((fpr, tpr)).tolist()


def metrics(data, prediction, detailed=False):
    trajectory, speed, risk = prediction
    displacement = np.linalg.norm(trajectory[:, 1:, :2]-data['trajectory'][:, 1:, :2], axis=2)
    yaw = trajectory[:, 1:, 2]-data['trajectory'][:, 1:, 2]
    yaw = np.abs(np.arctan2(np.sin(yaw), np.cos(yaw)))*180/np.pi
    velocity = np.abs(trajectory[:, 1:, 3]-data['trajectory'][:, 1:, 3])
    target_speed = np.abs(speed-data['target_speed']).ravel()

    def subset(selected):
        marked = selected & (data['risk'].ravel()>=0)
        auc, points = roc(risk.ravel()[marked], data['risk'].ravel()[marked])
        speeds = trajectory[selected, :, 3]
        delta = np.diff(speeds, axis=1)
        ds = .05*(speeds[:, 1:]+speeds[:, :-1])
        step = np.linalg.norm(np.diff(trajectory[selected, :, :2], axis=1), axis=2)
        bad = ((delta>.06501) | (delta<-.10001) | (np.abs(step-ds)>.01201)).any(axis=1)
        anchor = np.abs(trajectory[selected, 0, :3]).max(axis=1)>1e-6
        count = int(selected.sum())
        return dict(n=count, ade_mean_m=float(displacement[selected].mean()), ade_p95_m=float(np.quantile(
            displacement[selected].mean(axis=1), .95)), fde_mean_m=float(displacement[selected, -1].mean()),
            fde_p95_m=float(np.quantile(displacement[selected, -1], .95)),
            target_speed_mae_mps=float(target_speed[selected].mean()), yaw_mae_deg=float(yaw[selected].mean()),
            velocity_mae_mps=float(velocity[selected].mean()), risk_roc_auc=auc,
            risk_labeled=int(marked.sum()), risk_positive=int((data['risk'].ravel()[marked]>0).sum()),
            raw_step_or_anchor_violation_fraction=float(np.mean(anchor | bad))), points
    full, curve = subset(np.ones(len(trajectory), dtype=bool))
    if detailed:
        full['risk_roc'] = curve
        full['scenarios'] = {name: subset(data['case']==name)[0] for name in np.unique(data['case'])}
        full['errors'] = [{
            'episode': str(data['episode'][index]), 'release_ns': int(data['release_ns'][index]),
            'ade_m': float(displacement[index].mean()), 'fde_m': float(displacement[index, -1]),
            'risk': float(risk[index, 0]), 'risk_label': float(data['risk'][index, 0])}
            for index in sorted(set(np.argsort(-displacement[:, -1])[:10]) | set(
                np.where((data['risk'].ravel()>=0) & ((risk.ravel()>=.5)!=(data['risk'].ravel()>0)))[0][:10]))]
    return full


def speed_cap_metrics(data, prediction):
    trajectory = prediction[0]
    teacher = data['trajectory']
    cap = data['ego'][:, -1, 5]
    stopped = data['ego'][:, -1, 0] <= .05
    result = {}
    for low, high in ((0., .30001), (.30001, .50001), (.50001, 1.00001), (1.00001, 2.00001)):
        selected = (cap > low) & (cap <= high)
        if not np.any(selected):
            continue
        stats = metrics({k: v[selected] for k, v in data.items()}, tuple(p[selected] for p in prediction))
        starting = selected & stopped & (teacher[:, -1, 0] > .1)
        holding = selected & stopped & (teacher[:, -1, 0] <= .1) & (teacher[:, -1, 3] <= .05)
        for label, mask in (('start', starting), ('hold', holding)):
            if np.any(mask):
                stats[label] = dict(n=int(mask.sum()), mean_end_progress_m=float(trajectory[mask, -1, 0].mean()),
                    teacher_mean_end_progress_m=float(teacher[mask, -1, 0].mean()),
                    mean_end_speed_mps=float(trajectory[mask, -1, 3].mean()),
                    teacher_mean_end_speed_mps=float(teacher[mask, -1, 3].mean()),
                    goal_beyond_0_1m=float((trajectory[mask, -1, 0] > .1).mean()))
        result[str(round(high, 2))] = stats
    return result


def fit(args):
    torch.manual_seed(args.seed)
    torch.set_num_threads(args.threads)
    torch.use_deterministic_algorithms(True)
    manifest = read(args.dataset/'dataset.json')
    train_name, val_name = ('train', 'validation') if manifest['scope']=='formal' else ('pilot-train', 'pilot-validation')

    def load(split):
        base = args.dataset/split
        if sha256(base/'index.json') != manifest['split'][split]['index_sha256']:
            raise ValueError(f'{split} index differs from manifest')
        return arrays(base, read(base/'index.json'))

    train, validation = load(train_name), load(val_name)
    stats = normalization(train)
    args.output.mkdir(parents=True, exist_ok=False)
    write(args.output/'normalization.json', stats)
    shutil.copyfile(args.dataset/'dataset.json', args.output/'dataset.json')
    target = train['risk']
    weight = torch.as_tensor(min(12., max(1., (target==0).sum()/max(1, (target>0).sum()))), dtype=torch.float32)
    log, best = {}, {}

    def selection_key(info):
        return (not all(acceptance(info).values()), info['validation_loss'])

    for name, temporal in (('gru', True), ('mlp', False)):
        torch.manual_seed(args.seed)
        model = Planner(stats, temporal)
        optimizer = torch.optim.AdamW(model.parameters(), lr=.002)
        loader = batches(train, 96, args.seed, True)
        log[name] = []
        for epoch in range(args.epochs):
            model.train()
            train_sum = 0.
            for batch in loader:
                optimizer.zero_grad()
                value = loss(model(*batch[:len(SHAPES)]), batch[len(SHAPES):], weight)
                value.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 5.)
                optimizer.step()
                train_sum += float(value.detach())*len(batch[0])
            pred = inference(model, validation)
            val_loss = float(loss(tuple(torch.from_numpy(x) for x in pred),
                                  tuple(torch.from_numpy(validation[k]) for k in ('trajectory','target_speed','risk')), weight))
            info = metrics(validation, pred)
            info.update(epoch=epoch+1, train_loss=train_sum/len(target), validation_loss=val_loss)
            log[name].append(info)
            if name not in best or selection_key(info) < selection_key(best[name]):
                best[name] = info
                torch.save(dict(state_dict=model.state_dict(), architecture=name, stats=stats),
                           args.output/(name+'.pt'))
            print(json.dumps(dict(model=name, **info)), flush=True)
    write(args.output/'training.json', dict(scope=manifest['scope'], seed=args.seed, epochs=args.epochs,
                                           train=len(target), validation=len(validation['risk']),
                                           selection='validation acceptance thresholds, then validation loss',
                                           risk_weight=float(weight), best=best, history=log))


def load_model(path):
    checkpoint = torch.load(path, weights_only=True, map_location='cpu')
    model = Planner(checkpoint['stats'], checkpoint['architecture']=='gru')
    model.load_state_dict(checkpoint['state_dict'])
    return model.eval()


def export(args):
    import onnx
    import onnxruntime as ort

    versions = dict(torch=torch.__version__.split('+')[0], onnx=onnx.__version__, onnxruntime=ort.__version__,
                    numpy=np.__version__)
    if versions != dict(torch='2.5.1', onnx='1.17.0', onnxruntime='1.23.2', numpy='1.23.5'):
        raise ValueError(f'export environment differs: {versions}')
    if not 0 < args.revision < 2**32:
        raise ValueError('model revision must be a nonzero uint32')
    model = load_model(args.run/'gru.pt')
    destination = args.run/'planner.onnx'
    if destination.exists():
        raise ValueError('export already exists')
    dummy = tuple(torch.zeros((1, *shape), dtype=torch.float32) for shape in SHAPES.values())
    torch.onnx.export(model, dummy, destination, input_names=list(SHAPES),
                      output_names=['trajectory', 'target_speed', 'risk'], opset_version=17,
                      do_constant_folding=True, dynamo=False)
    onnx.checker.check_model(str(destination), full_check=True)
    manifest = dict(schema='m11-learned-planner-v1', model_revision=args.revision, opset=17, dtype='float32',
                    input={key: [1, *shape] for key, shape in SHAPES.items()},
                    output=dict(trajectory=[1,21,4], target_speed=[1,1], risk=[1,1]), versions=versions,
                    parameters=sum(p.numel() for p in model.parameters()), bytes=destination.stat().st_size,
                    hashes={name: sha256(args.run/name) for name in (
                        'dataset.json','normalization.json','training.json','gru.pt','mlp.pt','planner.onnx')})
    write(args.run/'model.json', manifest)
    native_version = 'M11_LEARNED_V3' if args.following_decoder else 'M11_LEARNED_V1'
    (args.run/'native.manifest').write_text(
        f'{native_version}\n{args.revision}\n{manifest["hashes"]["planner.onnx"]}\nplanner.onnx\n')
    print(json.dumps(manifest), flush=True)


def seal(args):
    model = read(args.run/'model.json')
    split = read(args.run/'dataset.json')
    if split['scope'] != 'formal' or sha256(args.collection/'manifest.json') != split['acquisition_sha256']:
        raise ValueError('this checkpoint is ineligible for independent evaluation')
    if split.get('speed_caps') and sha256(args.replay) != split['cap_teacher_sha256']:
        raise ValueError('speed cap Teacher changed since preparation')
    # Read only acquisition identity, then hash opaque originals without extracting held-out labels.
    heldout = {name: {receipt: sha256(path/receipt) for receipt in RECEIPTS}
               for name, path, _ in official_records(args.collection, 'evaluation', args.evaluation_replacement)}
    if len(heldout) < 12:
        raise ValueError('independent campaign incomplete')
    artifacts = {name: sha256(args.run/name) for name in ('model.json','native.manifest', *model['hashes'])}
    if any(artifacts[name]!=digest for name,digest in model['hashes'].items()):
        raise ValueError('model artifact changed')
    replacement_sha256 = sha256(args.evaluation_replacement/'manifest.json') if args.evaluation_replacement else None
    write(args.run/'independent-seal.json', dict(files=artifacts, evaluator=evaluator_files(),
          acquisition_sha256=split['acquisition_sha256'], raw_heldout=heldout,
          evaluation_replacement_sha256=replacement_sha256,
          teacher_replay_sha256=sha256(args.replay)))


def evaluate(args):
    manifest = read(args.run/'dataset.json')
    if args.collection:
        sealed = read(args.run/'independent-seal.json')
        replacement_sha256 = sha256(args.evaluation_replacement/'manifest.json') if args.evaluation_replacement else None
        if (not args.replay or sealed['teacher_replay_sha256']!=sha256(args.replay) or
            sealed['evaluator']!=evaluator_files() or
            sealed.get('evaluation_replacement_sha256') != replacement_sha256 or
            sealed['acquisition_sha256'] != sha256(args.collection/'manifest.json') or
            any(sha256(args.run/name)!=digest for name,digest in sealed['files'].items())):
            raise ValueError('independent seal changed')
        records = list(official_records(args.collection, 'evaluation', args.evaluation_replacement))
        for name, path, _ in records:
            for file, digest in sealed['raw_heldout'][name].items():
                if sha256(path/file)!=digest:
                    raise ValueError(f'held-out original changed: {name}/{file}')
        stage = args.run/'independent'
        rows = pack(records, stage, args.replay, manifest.get('speed_caps', ()), manifest.get('low_speed_force_n'))
        earlier = {s: read(args.dataset/s/'index.json') for s in ('train','validation')}
        for split in earlier:
            if sha256(args.dataset/split/'index.json') != manifest['split'][split]['index_sha256']:
                raise ValueError(f'{split} index differs from sealed dataset')
        overlap(dict(earlier, evaluation=rows))
        counts = verify_counts(rows, 'evaluation')
    else:
        stage = args.dataset/'pilot-validation'
        rows = read(stage/'index.json')
        counts = dict(episodes=len(rows))
    torch.set_num_threads(2)
    data = arrays(stage, rows)
    outputs = {model: inference(load_model(args.run/(model+'.pt')), data) for model in ('gru','mlp')}
    stats = {key: metrics(data, pred, detailed=True) for key,pred in outputs.items()}
    baseline = None
    if manifest.get('speed_caps'):
        for key, prediction in outputs.items():
            stats[key]['speed_caps'] = speed_cap_metrics(data, prediction)
    if args.baseline_onnx:
        from onnxruntime import InferenceSession, SessionOptions

        options = SessionOptions()
        options.intra_op_num_threads = 2
        session = InferenceSession(str(args.baseline_onnx), options, providers=['CPUExecutionProvider'])
        chunks = [session.run(None, {key: data[key][index:index+1] for key in SHAPES})
                  for index in range(len(data['ego']))]
        prediction = tuple(np.concatenate(values) for values in zip(*chunks))
        baseline = dict(sha256=sha256(args.baseline_onnx), metrics=metrics(data, prediction),
                        speed_caps=speed_cap_metrics(data, prediction))
    result = dict(scope='independent' if args.collection else 'pilot', counts=counts, models=stats,
                  acceptance=acceptance(stats['gru']) if args.collection else {})
    if baseline:
        result['baseline_onnx_raw'] = baseline
    write(args.run/('independent-evaluation.json' if args.collection else 'pilot-evaluation.json'), result)
    np.savez_compressed(args.run/'evaluation-samples.npz', **data,
                        learned=outputs['gru'][0], learned_speed=outputs['gru'][1], learned_risk=outputs['gru'][2])
    print(json.dumps({model:{k:v for k,v in item.items() if k not in ('risk_roc','errors','scenarios')}
                      for model,item in stats.items()}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    cmd = sub.add_parser('prepare')
    cmd.add_argument('output', type=Path)
    cmd.add_argument('--collection', type=Path)
    cmd.add_argument('--replay', type=Path)
    cmd.add_argument('--speed-caps', nargs='+', type=float, default=())
    cmd.add_argument('--low-speed-force', nargs=2, type=float, metavar=('DRIVE_N', 'BRAKE_N'))
    cmd.set_defaults(operation=prepare)
    cmd = sub.add_parser('fit')
    cmd.add_argument('dataset', type=Path)
    cmd.add_argument('output', type=Path)
    cmd.add_argument('--epochs', type=int, default=24)
    cmd.add_argument('--threads', type=int, default=2)
    cmd.add_argument('--seed', type=int, default=4211)
    cmd.set_defaults(operation=fit)
    cmd = sub.add_parser('export')
    cmd.add_argument('run', type=Path)
    cmd.add_argument('--revision', type=int, required=True)
    cmd.add_argument('--following-decoder', action='store_true')
    cmd.set_defaults(operation=export)
    cmd = sub.add_parser('seal')
    cmd.add_argument('run', type=Path)
    cmd.add_argument('collection', type=Path)
    cmd.add_argument('--replay', type=Path, required=True)
    cmd.add_argument('--evaluation-replacement', type=Path)
    cmd.set_defaults(operation=seal)
    cmd = sub.add_parser('evaluate')
    cmd.add_argument('run', type=Path)
    cmd.add_argument('dataset', type=Path)
    cmd.add_argument('--collection', type=Path)
    cmd.add_argument('--replay', type=Path)
    cmd.add_argument('--evaluation-replacement', type=Path)
    cmd.add_argument('--baseline-onnx', type=Path)
    cmd.set_defaults(operation=evaluate)
    args = parser.parse_args()
    args.operation(args)


if __name__ == '__main__':
    main()
