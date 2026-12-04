"""Opt-in fixed 2K D-FINE preprocessing and TensorRT execution for Orin NX."""

from contextlib import ExitStack
import ctypes

import numpy as np

from .camera_resolution_v1 import NativeFrame, prepare
from .contract import sha256_file


TENSORS = {
    "images": ((1, 3, 960, 960), np.float32),
    "orig_target_sizes": ((1, 2), np.int64),
    "labels": ((1, 300), np.int64),
    "boxes": ((1, 300, 4), np.float32),
    "scores": ((1, 300), np.float32),
}
INPUTS = ("images", "orig_target_sizes")
OUTPUTS = ("labels", "boxes", "scores")


def pillow_feed(packet):
    packet.validate()
    rgb = np.frombuffer(packet.bgra, np.uint8).reshape(1536, 2560, 4)
    return prepare(NativeFrame(packet.identity, 2560, 1536, rgb[:, :, 2::-1].copy().tobytes()))


class ResizeFeed:
    """One owner, with the existing Pillow-exact resize and NCHW buffer."""

    def __init__(self, kind, path, digest):
        import cv2
        from .tensor_2k_v1 import TensorWorkspace

        if kind == "native":
            from .native_kernel_2k_v1 import NativeResize
            self.resize = NativeResize(path, digest)
        elif kind == "cuda":
            from .cuda_resize_2k_v1 import CudaResize
            self.resize = CudaResize(path, digest)
        else:
            raise ValueError("unknown resize backend")
        cv2.setNumThreads(4)
        self.workspace = TensorWorkspace()

    def __call__(self, packet):
        feed, _, _ = self.workspace.prepare(self.resize, packet, {})
        return feed

    def close(self):
        if hasattr(self.resize, "close"):
            self.resize.close()


class TensorRtDfine(ExitStack):
    """Run a verified engine with pinned host I/O and one private CUDA stream."""

    def __init__(self, path, digest, *, image_size=960):
        import tensorrt as trt
        from cuda.bindings import runtime as cu

        super().__init__()
        if sha256_file(path) != digest:
            raise ValueError("TensorRT engine hash mismatch")
        self.cu = cu
        self.version = trt.__version__
        self.logger = trt.Logger(trt.Logger.WARNING)
        self.runtime = trt.Runtime(self.logger)
        self.engine = self.runtime.deserialize_cuda_engine(path.read_bytes())
        if self.engine is None:
            raise ValueError("incompatible TensorRT engine")
        self.context = self.engine.create_execution_context()
        if self.context is None:
            raise RuntimeError("TensorRT execution context")
        self.tensors = dict(TENSORS, images=((1, 3, image_size, image_size), np.float32))
        names = {self.engine.get_tensor_name(i) for i in range(self.engine.num_io_tensors)}
        if names != self.tensors.keys():
            raise ValueError(f"unexpected TensorRT I/O names: {names}")
        self.host = {}
        self.device = {}
        try:
            self.stream = self.checked(cu.cudaStreamCreate())
            self.callback(lambda: self.checked(cu.cudaStreamDestroy(self.stream)))
            for key, (shape, dtype) in self.tensors.items():
                mode = trt.TensorIOMode.INPUT if key in INPUTS else trt.TensorIOMode.OUTPUT
                if (tuple(self.engine.get_tensor_shape(key)) != shape
                        or trt.nptype(self.engine.get_tensor_dtype(key)) != dtype
                        or self.engine.get_tensor_mode(key) != mode
                        or self.engine.get_tensor_location(key) != trt.TensorLocation.DEVICE):
                    raise ValueError(f"unexpected TensorRT I/O contract: {key}")
                nbytes = int(np.prod(shape)) * np.dtype(dtype).itemsize
                host = self.checked(cu.cudaMallocHost(nbytes))
                self.callback(lambda ptr=host: self.checked(cu.cudaFreeHost(ptr)))
                self.host[key] = np.ctypeslib.as_array(
                    (ctypes.c_ubyte * nbytes).from_address(host),
                ).view(dtype).reshape(shape)
                device = self.checked(cu.cudaMalloc(nbytes))
                self.callback(lambda ptr=device: self.checked(cu.cudaFree(ptr)))
                self.device[key] = device
                if not self.context.set_tensor_address(key, device):
                    raise RuntimeError(f"TensorRT binding failed: {key}")
        except Exception:
            self.close()
            raise

    def checked(self, result):
        error, *values = result
        if error != self.cu.cudaError_t.cudaSuccess:
            raise RuntimeError(str(error))
        return values[0] if values else None

    def raw(self, feed):
        cu = self.cu
        try:
            for key in INPUTS:
                shape, dtype = self.tensors[key]
                if feed[key].shape != shape or feed[key].dtype != dtype:
                    raise ValueError(f"unexpected input tensor: {key}")
                a = self.host[key]
                np.copyto(a, feed[key])
                self.checked(cu.cudaMemcpyAsync(self.device[key], a.ctypes.data, a.nbytes,
                                                cu.cudaMemcpyKind.cudaMemcpyHostToDevice, self.stream))
            if not self.context.execute_async_v3(self.stream):
                raise RuntimeError("TensorRT execution failed")
            for key in OUTPUTS:
                a = self.host[key]
                self.checked(cu.cudaMemcpyAsync(a.ctypes.data, self.device[key], a.nbytes,
                                                cu.cudaMemcpyKind.cudaMemcpyDeviceToHost, self.stream))
        finally:
            self.checked(cu.cudaStreamSynchronize(self.stream))
        return {key: self.host[key] for key in OUTPUTS}
