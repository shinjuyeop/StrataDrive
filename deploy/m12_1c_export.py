"""Export the official D-FINE N or S COCO checkpoint with fixed batch-one I/O."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys


REVISION = '956d1709314c2c6a4df6f34de232054578a7449f'
CHECKPOINTS = {
    'n': '41973938d2784d38a9836990d805b8392855ebf611aba55f0f7add90e110744c',
    's': '48a6c8cc43eb57186843f752e2e8461ddd3326e0d3c575e71e6e960844683e89',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('variant', choices=CHECKPOINTS)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    if subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() != REVISION:
        raise ValueError('upstream D-FINE revision mismatch')
    subprocess.run(['git', '-C', str(source), 'diff', '--quiet', 'HEAD', '--', 'configs', 'src'],
                   check=True)
    if hashlib.sha256(args.checkpoint.read_bytes()).hexdigest() != CHECKPOINTS[args.variant]:
        raise ValueError('official checkpoint hash mismatch')
    if args.output.exists():
        raise FileExistsError(args.output)
    sys.path.insert(0, str(source))
    import onnx
    import torch
    from src.core import YAMLConfig

    cfg = YAMLConfig(str(source / f'configs/dfine/dfine_hgnetv2_{args.variant}_coco.yml'))
    cfg.yaml_cfg['HGNetv2']['pretrained'] = False
    checkpoint = torch.load(args.checkpoint, map_location='cpu', weights_only=True)
    state = checkpoint['ema']['module'] if 'ema' in checkpoint else checkpoint['model']
    cfg.model.load_state_dict(state, strict=True)
    model = cfg.model.deploy().eval()
    postprocess = cfg.postprocessor.deploy().eval()

    class Inference(torch.nn.Module):
        def forward(self, images, orig_target_sizes):
            return self.postprocess(self.model(images), orig_target_sizes)

    inference = Inference()
    inference.model, inference.postprocess = model, postprocess
    size = tuple(cfg.yaml_cfg['eval_spatial_size'])
    torch.set_num_threads(2)
    with torch.inference_mode():
        torch.onnx.export(inference, (torch.zeros(1, 3, *size), torch.tensor([[1280, 768]])), args.output,
                          opset_version=16, input_names=['images', 'orig_target_sizes'],
                          output_names=['labels', 'boxes', 'scores'])
    onnx.checker.check_model(str(args.output))
    print(hashlib.sha256(args.output.read_bytes()).hexdigest(), args.output.name)


if __name__ == '__main__':
    main()
