"""The registered six-class RTX 3090 detector, used only by the paired renderer."""

from contextlib import ExitStack, contextmanager
import hashlib
import json
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[3]
REFERENCE = ROOT / "docs/test-plan/evidence/m10_quality_latency_v2/comparison.json"
ENGINE = ROOT / "build/m10-quality-latency-v1/dfine-fp16.plan"
LIBRARY = ENGINE.with_name("quality_crop_v2.so")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


VIEW_REGISTRATION = ROOT / "docs/test-plan/evidence/m10_quality_views_v3/verifier.json"


def fitted_verifier(indices):
    registration = json.loads(VIEW_REGISTRATION.read_text())
    if list(indices or ()) != registration["indices"]:
        raise ValueError("fitted verifier requires its registered view schedule")
    path = ROOT / registration["path"]
    if path.name != "verifier.joblib" or digest(path) != registration["sha256"]:
        raise ValueError("fitted view verifier hash")
    return path


BATCH_REGISTRATION = (
    ROOT / "docs/test-plan/evidence/m10_quality_pipeline_v4/batch-model.json"
)


def batch_assets():
    entries = json.loads(BATCH_REGISTRATION.read_bytes())
    paths = {}
    for key in ("engine", "library"):
        path = ROOT / entries[key]["path"]
        if digest(path) != entries[key]["sha256"]:
            raise ValueError(f"batch {key} changed")
        paths[key] = path
    return paths


# Both registered view sources run the same serial branch. The new source adds
# an opt-in input for the full-frame YOLO output. Record the executing source.
SERIAL_VIEWS_SHA = "770bfc2839746ff31a5ba2b465c162c6004ee17c801c546a3a9eb554c67cd260"
EARLY_VIEWS_SHA = "1a5c94b51da2244329835605d9c11c201a9b70a3fb15bc733f03a007a7d2b7e3"


def binding(indices=None, fitted=False, reuse_outputs=False, batch=False, early_yolo=False, edge_consensus=False, batch_cuda_graph=False):
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import m10_bus_support_quality as current

    reference = json.loads(REFERENCE.read_text())["runs"]["run1"]["binding"].copy()
    del reference["startup_ms"]
    for name, expected in reference["source"].items():
        folder = (
            ROOT / "tools"
            if name == "m10_quality_latency.py"
            else Path(__file__).parent
        )
        actual = digest(folder / name)
        if name == "quality_views.py" and expected == SERIAL_VIEWS_SHA and actual == EARLY_VIEWS_SHA:
            reference["source"][name] = actual
        elif actual != expected:
            raise ValueError(f"changed quality candidate source: {name}")
    if (
        current.nomination() != json.loads(current.MARK.read_text())
        or digest(current.MARK) != reference["reference"]
        or digest(ENGINE) != reference["engine_sha256"]
        or digest(LIBRARY) != reference["library_sha256"]
    ):
        raise ValueError("quality candidate identity")
    if indices is not None:
        if (
            not indices
            or indices[0] != 0
            or list(indices) != sorted(set(indices))
            or any(type(i) is not int or not 0 <= i < 10 for i in indices)
        ):
            raise ValueError("expected unique ordered view indices starting at zero")
        reference.update(
            view_indices=list(indices),
            schedule_sha256=digest(
                Path(__file__).with_name("quality_view_schedule.py")
            ),
        )
    if fitted:
        path = fitted_verifier(indices)
        reference.update(
            view_verifier_sha256=digest(path),
            view_registration_sha256=digest(VIEW_REGISTRATION),
        )
    if reuse_outputs:
        if indices is None:
            raise ValueError("crop reuse requires a declared view schedule")
        reference["crop_reuse_sha256"] = digest(
            Path(__file__).with_name("quality_cached_views.py")
        )
    if batch:
        if not (reuse_outputs and fitted and list(indices) == [0, 1, 3, 5, 7, 9]):
            raise ValueError(
                "batch engine requires the registered cached six-view candidate"
            )
        batch_assets()
        reference["batch_registration_sha256"] = digest(BATCH_REGISTRATION)
        reference["batch_implementation_sha256"] = digest(
            Path(__file__).with_name("quality_batch_views.py")
        )
    if batch_cuda_graph:
        if not batch:
            raise ValueError("batch CUDA Graph requires the registered batch engine")
        reference["batch_cuda_graph"] = True
    if early_yolo:
        if not batch or reference["source"]["quality_views.py"] != EARLY_VIEWS_SHA:
            raise ValueError("early YOLO requires the registered batch and full-frame read")
        reference["early_yolo_sha256"] = digest(Path(__file__).with_name("quality_early_yolo.py"))
    if edge_consensus:
        if not early_yolo:
            raise ValueError("edge consensus requires the registered parallel six-view detector")
        for name in ("quality_edge_consensus", "quality_edge_detector"):
            reference[name + "_sha256"] = digest(Path(__file__).with_name(name + ".py"))
    return reference


@contextmanager
def detector(indices=None, fitted=False, reuse_outputs=False, batch=False, early_yolo=False, edge_consensus=False, batch_cuda_graph=False):
    import cv2
    import tensorrt
    from quality_latency import Detector
    from quality_latency_cuda import CropInput, Engine

    spec = binding(indices, fitted, reuse_outputs, batch, early_yolo, edge_consensus, batch_cuda_graph)
    if tensorrt.__version__ != spec["tensorrt"]:
        raise ValueError("TensorRT version changed")
    cv2.setNumThreads(1)
    with ExitStack() as stack:
        crops = stack.enter_context(CropInput(LIBRARY))
        engine = stack.enter_context(Engine(ENGINE))
        if edge_consensus:
            from quality_edge_detector import EdgeDetector, EdgeViews

        model_type = EdgeDetector if edge_consensus else Detector
        model = model_type(crops, "targeted", engine)
        if indices is not None:
            from quality_view_schedule import ScheduledViews

            if fitted:
                from multiview_detector import load_verifier

                model.model.bundle = load_verifier(fitted_verifier(indices).parent)
            if batch:
                from quality_batch_views import BatchEngine, BatchViews

                paths = batch_assets()
                backend = stack.enter_context(
                    BatchEngine(
                        paths["engine"], paths["library"], model.model.spec["outputs"], use_graph=batch_cuda_graph
                    )
                )
                if early_yolo:
                    from concurrent.futures import ThreadPoolExecutor
                    from quality_early_yolo import EarlyYoloViews

                    spare = stack.enter_context(CropInput(LIBRARY))
                    pool = stack.enter_context(ThreadPoolExecutor(1, thread_name_prefix="m10-yolo"))
                    view_type = EdgeViews if edge_consensus else EarlyYoloViews
                    model.views = view_type(model, indices, backend, spare, pool)
                    stack.callback(model.views.finish_frame)
                else:
                    model.views = BatchViews(model, indices, backend)
            elif reuse_outputs:
                from quality_cached_views import CachedFrameViews

                model.views = CachedFrameViews(model, indices)
            else:
                model.views = ScheduledViews(model, indices)
        # Model setup can configure OpenCV. Apply the worker's explicit CPU setting.
        cv2.setNumThreads(1)
        yield model, spec


def predict(model, bgra):
    start = time.monotonic_ns()
    image = model.decode(bgra)
    decoded = time.monotonic_ns()
    boxes, stages = model.predict(image)
    return dict(detections=boxes, decode_ns=decoded - start, stages_ms=stages)


def replay_boxes(folder, renderer, images):
    """Check every completed live result against a fresh inference on the retained BGRA."""
    from endurance_recording_v1 import RawReader

    reader = RawReader(folder)
    try:
        with detector(
            renderer["quality_binding"].get("view_indices"),
            "view_verifier_sha256" in renderer["quality_binding"],
            "crop_reuse_sha256" in renderer["quality_binding"],
            "batch_registration_sha256" in renderer["quality_binding"],
            "early_yolo_sha256" in renderer["quality_binding"],
            "quality_edge_consensus_sha256" in renderer["quality_binding"],
            renderer["quality_binding"].get("batch_cuda_graph", False),
        ) as (model, spec):
            recorded = renderer["quality_binding"]
            if ("early_yolo_sha256" not in recorded
                    and recorded["source"].get("quality_views.py") == SERIAL_VIEWS_SHA
                    and spec["source"]["quality_views.py"] == EARLY_VIEWS_SHA):
                # Verify the historic serial capture with the same serial path.
                spec = dict(spec, source=dict(spec["source"], **{"quality_views.py": SERIAL_VIEWS_SHA}))
            if recorded != spec:
                raise ValueError("renderer used another quality candidate")
            for row in renderer["inference"]:
                bgra = reader.read(images[row["renderer_frame"]])
                if predict(model, bgra)["detections"] != row["detections"]:
                    raise ValueError(
                        f"live box replay differs at frame {row['renderer_frame']}"
                    )
    finally:
        reader.close()
