"""Measure an isolated D-FINE profile without changing Reference admission."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import resource
import time

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image

from m12_1b_perception import pace
from m12_image_probe import cuda_profile, cuda_resources, digest, distribution, read_sample
from physical_ai.perception.contract import sha256_file
from physical_ai.perception.cuda_resize_2k_v1 import CudaResize
from physical_ai.perception.native_preprocess_v1 import health_gray
from physical_ai.perception.nx_dfine import OUTPUTS, TENSORS, TensorRtDfine
from physical_ai.perception.resolution_car_v1 import decode


SOURCE = (2560, 1536)


def resize_archived(raw, dimensions):
    if dimensions == SOURCE:
        return raw
    return Image.frombytes('RGBX', SOURCE, raw).resize(dimensions, Image.Resampling.BILINEAR).tobytes()


class ProfileDetector:
    def __init__(self, args, stack):
        if sha256_file(args.model) != args.sha256:
            raise ValueError('model hash mismatch')
        self.width, self.height, self.size = args.width, args.height, args.size
        self.sizes = np.array([[self.width, self.height]], np.int64)
        self.scale = np.array([self.width / 640, self.height / 384] * 2, np.float32)
        self.image_shape = (1, 3, self.size, self.size)
        self.image = np.empty(self.image_shape, np.float32)
        self.mode = args.mode
        self.cuda_graph = getattr(args, 'cuda_graph', False)
        if self.cuda_graph and (args.mode != 'binding' or args.engine or args.profile):
            raise ValueError('CUDA graph requires the fixed CUDA ORT binding profile')
        self.image_health = args.image_health
        cv2.setNumThreads(4)
        if args.mode != 'pillow':
            if args.library is None or args.library_sha256 is None:
                raise ValueError('CUDA library and pinned SHA-256 are required')
            self.resize = CudaResize(args.library, args.library_sha256,
                                     dimensions=(self.width, self.height, self.size))
            stack.callback(self.resize.close)
        if args.engine:
            if args.mode == 'binding' or not args.engine_sha256 or args.profile:
                raise ValueError('TensorRT engine requires a hash and host input')
            self.engine = stack.enter_context(TensorRtDfine(args.engine, args.engine_sha256, image_size=self.size))
            self.version = self.engine.version
            return
        self.engine = None
        self.version = ort.__version__
        if args.preload:
            ort.preload_dlls(directory='')
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.add_session_config_entry('session.disable_cpu_ep_fallback', '1')
        options.enable_profiling = args.profile
        if args.profile:
            options.profile_file_prefix = str(args.output.with_suffix(''))
        provider = dict(device_id=0, use_tf32=0, cudnn_conv_algo_search='HEURISTIC')
        if self.cuda_graph:
            provider['enable_cuda_graph'] = 1
        self.session = ort.InferenceSession(str(args.model), sess_options=options,
                                           providers=[('CUDAExecutionProvider', provider)])
        self.session.disable_fallback()
        if self.session.get_providers()[0] != 'CUDAExecutionProvider':
            raise RuntimeError('CUDA session required')
        settings = self.session.get_provider_options()['CUDAExecutionProvider']
        if settings.get('use_tf32') != '0':
            raise RuntimeError('FP32 execution requires TF32 disabled')
        shapes = dict(TENSORS, images=(self.image_shape, np.float32))
        dtypes = {np.float32: 'tensor(float)', np.int64: 'tensor(int64)'}
        actual = {m.name: (tuple(m.shape), m.type)
                  for m in self.session.get_inputs() + self.session.get_outputs()}
        declared = {k: (shape, dtypes[dtype]) for k, (shape, dtype) in shapes.items()}
        if actual != declared:
            raise ValueError(f'ONNX tensor contract differs: {actual}')
        if args.mode == 'binding':
            self.binding = self.session.io_binding()
            if self.cuda_graph:
                if settings.get('enable_cuda_graph') != '1':
                    raise RuntimeError('CUDA graph was not enabled')
                # Graph replay requires stable device addresses for all tensors.
                self.image_ptr = None
                self.device_sizes = ort.OrtValue.ortvalue_from_numpy(self.sizes, 'cuda', 0)
                self.binding.bind_ortvalue_input('orig_target_sizes', self.device_sizes)
                self.device_outputs = {
                    key: ort.OrtValue.ortvalue_from_shape_and_type(shapes[key][0], shapes[key][1], 'cuda', 0)
                    for key in OUTPUTS
                }
                for key, value in self.device_outputs.items():
                    self.binding.bind_ortvalue_output(key, value)
                return
            self.binding.bind_cpu_input('orig_target_sizes', self.sizes)
            self.bound = {key: np.empty(shapes[key][0], shapes[key][1]) for key in OUTPUTS}
            for key, value in self.bound.items():
                self.binding.bind_output(key, 'cpu', 0, value.dtype.type, value.shape, value.ctypes.data)

    def _health(self, raw):
        pixels = np.frombuffer(raw, np.uint8).reshape(self.height, self.width, 4)
        health_gray(cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY))

    def feed(self, raw, *, measure=None, health_pool=None):
        if len(raw) != self.width * self.height * 4:
            raise ValueError('native BGRA size mismatch')
        if health_pool is not None:
            if not self.image_health or self.mode != 'binding' or type(raw) is not bytes:
                raise ValueError('concurrent health requires immutable BGRA and CUDA binding')
            # The two RGB restores have already joined and SHA-256 was
            # verified. CUDA stays on its owner. Join even on resize errors.
            check = (health_pool.submit(measure, 'health', self._health, raw) if measure
                     else health_pool.submit(self._health, raw))
            try:
                return measure('prepare', self._prepare, raw) if measure else self._prepare(raw)
            finally:
                check.result()
        if self.image_health:
            if measure:
                measure('health', self._health, raw)
            else:
                self._health(raw)
        return measure('prepare', self._prepare, raw) if measure else self._prepare(raw)

    def _prepare(self, raw):
        if self.mode == 'binding':
            pointer = self.resize.device_tensor(raw)
            if self.cuda_graph:
                if self.image_ptr is not None:
                    if pointer != self.image_ptr:
                        raise RuntimeError('CUDA graph input buffer changed')
                    return None
                self.image_ptr = pointer
            self.binding.bind_input('images', 'cuda', 0, np.float32, self.image_shape, pointer)
            return None
        if self.mode == 'pillow':
            pixels = np.frombuffer(raw, np.uint8).reshape(self.height, self.width, 4)
            resized = np.asarray(Image.fromarray(pixels[:, :, 2::-1]).resize(
                (self.size, self.size), Image.Resampling.BILINEAR))
        else:
            resized = self.resize.resize(raw)
        np.divide(resized.transpose(2, 0, 1)[None], np.float32(255), out=self.image, dtype=np.float32)
        return dict(images=self.image, orig_target_sizes=self.sizes)

    def raw(self, feed):
        if self.engine is not None:
            return self.engine.raw(feed)
        if self.mode == 'binding':
            self.session.run_with_iobinding(self.binding)
            if self.cuda_graph:
                return {key: value.numpy() for key, value in self.device_outputs.items()}
            return self.bound
        return dict(zip(OUTPUTS, self.session.run(list(OUTPUTS), feed), strict=True))

    def _decode(self, results):
        canonical = dict(results, boxes=results['boxes'] / self.scale)
        return [(d.class_id, d.score, (np.asarray(d.box) * self.scale).tolist())
                for d in decode(canonical)]

    def infer(self, raw, *, measure=None, health_pool=None):
        start = time.monotonic_ns()
        feed = self.feed(raw, measure=measure, health_pool=health_pool)
        prepared = time.monotonic_ns()
        results = measure('model', self.raw, feed) if measure else self.raw(feed)
        inferred = time.monotonic_ns()
        detections = measure('decode', self._decode, results) if measure else self._decode(results)
        done = time.monotonic_ns()
        return detections, (prepared - start, inferred - prepared, done - inferred, done - start)


def run(args):
    dimensions = (args.width, args.height)
    samples = json.loads((args.samples / 'samples.json').read_text())[:args.limit]
    if not samples or min(args.repeat, args.paced, args.warmup) < 0:
        raise ValueError('sample set or iteration counts')
    with ExitStack() as stack:
        start = time.monotonic_ns()
        detector = ProfileDetector(args, stack)
        runtime = dict(version=detector.version, mode=args.mode, model_sha256=args.sha256,
                       engine_sha256=args.engine_sha256, image_health=args.image_health, init_ms=(time.monotonic_ns() - start) / 1e6,
                       dimensions=[*dimensions, args.size])
        if args.quality_zoom:
            from m12_1b_transport import zoom_detections
            runtime['center_zoom'] = True
        report = dict(runtime=runtime, frames=[])
        fixed = []
        for index, sample in enumerate(samples):
            original = read_sample(args.samples, sample)
            camera = resize_archived(original, dimensions)
            detection, timing = detector.infer(camera)
            if args.quality_zoom:
                zoom_start = time.monotonic_ns()
                detection = zoom_detections(detector, camera, *dimensions, detection)
                elapsed = timing[-1] + time.monotonic_ns() - zoom_start
            if index == 0:
                runtime['cold_ms'] = [ns / 1e6 for ns in timing]
            if index < 3:
                fixed.append(camera)
            if args.quality:
                rgb = np.frombuffer(original, np.uint8).reshape(1536, 2560, 4)[:, :, 2::-1]
                report['frames'].append(dict(trial=sample['trial'], frame=sample['frame'],
                                             source=sample['sha256'], rgb=digest(rgb.tobytes()),
                                             candidate_source=digest(camera), detections=detection))
                if args.quality_zoom:
                    report['frames'][-1]['two_pass_ns'] = elapsed
        if args.profile:
            runtime['node_providers'] = cuda_profile(detector)
        for idx in range(args.warmup if args.repeat or args.paced else 0):
            detector.infer(fixed[idx % len(fixed)])
        if args.repeat:
            timings = [detector.infer(fixed[i % len(fixed)])[1] for i in range(args.repeat)]
            runtime['timing_ms'] = {name: distribution(values) for name, values in zip(
                ('preprocess', 'inference', 'postprocess', 'total'), zip(*timings), strict=True)}
            runtime['throughput_hz'] = len(timings) * 1e9 / sum(t[-1] for t in timings)
        if args.paced:
            def infer_payload(_idx, _capture, _acquired, raw):
                return detector.infer(raw)[1]

            report['paced'] = pace(infer_payload, fixed, args.paced)
        runtime['cuda'] = cuda_resources()
        runtime['rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    args.output.write_text(json.dumps(report, allow_nan=False) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', type=Path)
    parser.add_argument('sha256')
    parser.add_argument('samples', type=Path)
    parser.add_argument('output', type=Path)
    for key in ('width', 'height', 'size'):
        parser.add_argument(f'--{key}', required=True, type=int)
    parser.add_argument('--mode', choices=('pillow', 'cuda', 'binding'), default='binding')
    parser.add_argument('--engine', type=Path)
    parser.add_argument('--engine-sha256')
    parser.add_argument('--library', type=Path)
    parser.add_argument('--library-sha256')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--repeat', type=int, default=0)
    parser.add_argument('--warmup', type=int, default=12)
    parser.add_argument('--paced', type=int, default=0)
    parser.add_argument('--image-health', action='store_true')
    parser.add_argument('--preload', action='store_true')
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--quality', action='store_true')
    parser.add_argument('--quality-zoom', action='store_true')
    args = parser.parse_args()
    if args.quality_zoom and (not args.quality or args.repeat or args.paced):
        parser.error('--quality-zoom requires a quality-only run')
    run(args)


if __name__ == '__main__':
    main()
