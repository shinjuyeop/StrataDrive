"""Compare the identical FP32 inputs in PyTorch, Python ORT and native ORT."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np
import onnx
import onnxruntime as ort
import torch

from .dataset import SHAPES, sha256
from .train import load_model, read, write

OUTPUT_SHAPES = ((1, 21, 4), (1, 1), (1, 1))
OUTPUT_NAMES = ('trajectory', 'target_speed', 'risk')
DTYPE = np.dtype([('status', '<u4'), ('runtime_ns', '<u8'), ('out', '<f4', (86,))])


def cpu_session(model):
    settings = ort.SessionOptions()
    settings.intra_op_num_threads = settings.inter_op_num_threads = 1
    settings.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
    session = ort.InferenceSession(str(model), settings, providers=['CPUExecutionProvider'])
    if session.get_providers()!=['CPUExecutionProvider']:
        raise ValueError('CPU execution provider required')
    inputs = [(x.name, x.shape, x.type) for x in session.get_inputs()]
    outputs = [(x.name, x.shape, x.type) for x in session.get_outputs()]
    if (inputs != [(key, [1, *shape], 'tensor(float)') for key, shape in SHAPES.items()] or
            outputs != [(key, list(shape), 'tensor(float)') for key, shape in zip(OUTPUT_NAMES, OUTPUT_SHAPES)]):
        raise ValueError('Python ORT tensor contract')
    return session


def vector(outputs):
    if any(value.dtype!=np.float32 or value.shape!=shape or not np.isfinite(value).all()
           for value, shape in zip(outputs, OUTPUT_SHAPES)):
        raise ValueError('invalid FP32 inference output')
    return np.concatenate([row.ravel() for row in outputs])


def fixtures(data):
    sample = {name: data[name][0:1].copy() for name in SHAPES}
    def copy():
        return {key: value.copy() for key,value in sample.items()}

    empty = copy()
    for name in ('objects', 'object_mask', 'velocity_mask'):
        empty[name].fill(0)
    max_objects = copy()
    max_objects['objects'].fill(0)
    max_objects['objects'][..., 0] = np.arange(3, 11)
    max_objects['objects'][..., 8] = 1.
    max_objects['objects'][..., 12] = 1
    max_objects['object_mask'].fill(1)
    max_objects['velocity_mask'].fill(1)
    unknown = {key: value.copy() for key,value in max_objects.items()}
    unknown['velocity_mask'].fill(0)
    padded = copy()
    for value in padded.values():
        value[:, :7] = 0
    warmup = {name: np.zeros((1,*shape), dtype=np.float32) for name,shape in SHAPES.items()}
    boundary = copy()
    boundary['ego'][..., 0] = 2.
    boundary['ego'][..., 1] = -29.
    boundary['ego'][..., 2] = 4.5
    boundary['ego'][..., 3] = .58
    return dict(padding=padded, empty_objects=empty, full_objects=max_objects, warmup=warmup,
                unknown_velocity=unknown, boundary=boundary)


def native(binary, manifest, rows, root, *, error=False):
    input_path, output_path = root/'input.f32', root/'output.bin'
    with input_path.open('wb') as file:
        for row in rows:
            for key in SHAPES:
                np.asarray(row[key], dtype='<f4').tofile(file)
    run = subprocess.run([str(binary.resolve()), str(manifest), str(input_path), str(output_path)],
                         capture_output=True, text=True, check=False)
    if error:
        if not run.returncode:
            raise ValueError('native accepted invalid model or shape')
        return run.stderr.strip()
    run.check_returncode()
    result = np.fromfile(output_path, dtype=DTYPE)
    if len(result)!=len(rows):
        raise ValueError('native output length differs')
    return result


def faults(args, examples, folder):
    row = examples['full_objects']
    bad = [{key: value.copy() for key,value in row.items()} for _ in range(3)]
    bad[0]['ego'][0, 0, 0] = np.nan
    bad[1]['ego'][0, 0, 0] = 3
    bad[2]['object_mask'][0, 0, 0] = 2
    good = args.run/'native.manifest'
    statuses = native(args.binary, good, bad, folder)['status'].tolist()
    if statuses != [7, 7, 6]:
        raise ValueError(f'wrong numeric/shape disposition: {statuses}')
    malformed = {key: value.copy() for key, value in row.items()}
    malformed['ego'] = malformed['ego'][:, :-1]
    manifest = folder/'native.manifest'
    model = folder/'planner.onnx'
    revision = read(args.run/'model.json')['model_revision']
    missing = native(args.binary, manifest, [], folder, error=True)
    valid = onnx.load(args.run/'planner.onnx')
    valid.graph.input[0].type.tensor_type.shape.dim[1].dim_value = 13
    onnx.save(valid, model)
    manifest.write_text(f'M11_LEARNED_V1\n{revision}\n{"0"*64}\nplanner.onnx\n')
    mismatch = native(args.binary, manifest, [], folder, error=True)
    manifest.write_text(f'M11_LEARNED_V1\n{revision}\n{sha256(model)}\nplanner.onnx\n')
    corrupt_model = native(args.binary, manifest, [], folder, error=True)
    model.write_bytes(b'malformed ONNX model')
    manifest.write_text(f'M11_LEARNED_V1\n{revision}\n{sha256(model)}\nplanner.onnx\n')
    exception = native(args.binary, manifest, [], folder, error=True)

    # Keep the declared tensor contract intact while exercising bad outputs
    # and a genuine Run() exception inside a session that loaded successfully.
    from onnx import TensorProto, helper
    def constant(name, shape, values, dtype=TensorProto.FLOAT):
        return helper.make_node('Constant', [], [name], value=helper.make_tensor(name, dtype, shape, values))

    def fault_model(risk_nodes):
        original = onnx.load(args.run/'planner.onnx')
        nodes = [constant('trajectory', (1,21,4), [0.]*84), constant('target_speed', (1,1), [0.])]
        graph = helper.make_graph(nodes+risk_nodes, 'fault', original.graph.input, original.graph.output)
        altered = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 17)], ir_version=9)
        onnx.save(altered, model)
        manifest.write_text(f'M11_LEARNED_V1\n{revision}\n{sha256(model)}\nplanner.onnx\n')
        return int(native(args.binary, manifest, [row], folder)['status'][0])

    outputs = [fault_model([constant('risk', (1,1), [value])]) for value in (np.nan, 4.)]
    run_exception = fault_model([
        constant('index', (), [0], TensorProto.INT64),
        constant('short', (1,1), [0.]),
        helper.make_node('Gather', ['history_mask','index'], ['active'], axis=1),
        helper.make_node('Cast', ['active'], ['dynamic_index'], to=TensorProto.INT64),
        helper.make_node('Gather', ['short','dynamic_index'], ['risk'], axis=1),
    ])
    if outputs != [7,7] or run_exception != 8:
        raise ValueError(f'native did not reject invalid output: {outputs}, exception {run_exception}')
    return dict(nan=statuses[0], out_of_range=statuses[1], malformed_mask=statuses[2],
                truncated=native(args.binary, good, [malformed], folder, error=True),
                missing=missing, wrong_sha256=mismatch, wrong_input_shape=corrupt_model, runtime_load_exception=exception,
                nan_output=outputs[0], out_of_range_output=outputs[1], runtime_run_exception=run_exception)


def run(args):
    required = 'independent-evaluation.json' if args.scope=='independent' else 'pilot-evaluation.json'
    if read(args.run/required)['scope'] != args.scope:
        raise ValueError('parity source scope differs')
    torch.set_num_threads(1)
    model = load_model(args.run/'gru.pt')
    session = cpu_session(args.run/'planner.onnx')
    manifest = read(args.run/'model.json')
    for name, digest in manifest['hashes'].items():
        if sha256(args.run/name)!=digest:
            raise ValueError('model provenance hash differs')
    evaluation = args.run/'evaluation-samples.npz'
    with np.load(evaluation) as source:
        data = {k: source[k] for k in SHAPES}
    count = len(data['ego'])
    examples = fixtures(data)
    rows = [{name: values[index:index+1] for name, values in data.items()} for index in range(count)]
    rows.extend(examples.values())
    with tempfile.TemporaryDirectory(prefix='m11-ort-') as directory:
        directory = Path(directory)
        outputs = native(args.binary, args.run/'native.manifest', rows, directory)
        if (outputs['status']!=10).any():
            raise ValueError(f"native rejected an eligible parity sample: {np.unique(outputs['status'],return_counts=True)}")
        errors = []
        with torch.inference_mode():
            for row, output in zip(rows, outputs):
                reference = vector(tuple(t.numpy() for t in model(*(torch.as_tensor(row[k]) for k in SHAPES))))
                python = vector(session.run(None, row))
                errors.append([np.max(np.abs(reference-python)), np.max(np.abs(reference-output['out'])),
                               np.max(np.abs(python-output['out']))])
        max_error = np.asarray(errors).max(axis=0)
        fault_results = faults(args, examples, directory)
    if (max_error>1e-4).any():
        raise ValueError(f'ORT parity failed: {max_error}')
    ns = outputs['runtime_ns'][:count]
    evidence = dict(scope=args.scope, samples=count, boundary_samples=list(examples),
                    max_abs_error=dict(zip(('torch_python', 'torch_native', 'python_native'), map(float,max_error))),
                    native_wall_ms=dict(zip(('median','p95','max'), [float(el)/1e6 for el in
                                         (np.median(ns),np.quantile(ns,.95),ns.max())])),
                    faults=fault_results, binary_sha256=sha256(args.binary), evaluation_sha256=sha256(evaluation))
    write(args.run/'parity.json', evidence)
    print(json.dumps(evidence))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--scope', choices=('pilot', 'independent'), required=True)
    run(parser.parse_args())


if __name__ == '__main__':
    main()
