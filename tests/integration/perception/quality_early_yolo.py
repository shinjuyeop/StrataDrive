"""Overlap the full-frame YOLOX call with CPU work on the same uploaded image."""
from types import SimpleNamespace

from quality_batch_views import BatchViews
from quality_views import yolo_raw


class EarlyYoloViews(BatchViews):
    def __init__(self, detector, indices, batch, spare, executor):
        super().__init__(detector, indices, batch)
        # The frame is immutable until predict() finishes. Crop axes and output
        # tensor are private to the worker, including on error and shutdown.
        spare.pixels = self.crops.pixels
        self.worker_view = SimpleNamespace(crops=spare)
        self.yolo = detector.yolo
        self.executor = executor
        self.pending = None

    def finish_frame(self):
        future, self.pending = self.pending, None
        if future is not None:
            future.result()

    def prepare(self, image):
        self.finish_frame()
        return super().prepare(image)

    def forward(self, rect, flip=False):
        first = not self.batch_ready
        # A previously unseen crop can start TensorRT graph capture. ONNX
        # Runtime uses the legacy CUDA stream for YOLO, which cannot overlap
        # capture on the single-crop engine's blocking stream.
        if not first and self.pending is not None and (tuple(rect), bool(flip)) not in self.outputs:
            self.pending.result()
        result = super().forward(rect, flip)
        if first:
            self.pending = self.executor.submit(yolo_raw, self.worker_view, self.yolo, (0, 0, 2560, 1536))
        return result

    def full_yolo_output(self):
        if self.pending is None:
            raise RuntimeError("full-frame inference requested before batch completion")
        return self.pending.result()
