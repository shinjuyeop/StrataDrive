"""Keep the current batch's observations until the edge consensus step finishes."""
import time

from quality_early_yolo import EarlyYoloViews
from quality_edge_consensus import apply
from quality_latency import Detector


class EdgeViews(EarlyYoloViews):
    def prepare(self, image):
        base, new, observations = super().prepare(image)
        self.edge_observations = observations
        return base, new, observations


class EdgeDetector(Detector):
    def predict(self, image):
        boxes, stages = super().predict(image)
        start = time.perf_counter()
        boxes = apply(boxes, self.views.edge_observations)
        stages["edge_consensus"] = (time.perf_counter() - start) * 1000
        return boxes, stages
