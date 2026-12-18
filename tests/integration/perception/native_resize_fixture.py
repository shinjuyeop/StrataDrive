"""Build the native resize test library from the checked-out source."""

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch


def resize_fixture(case, resize_type, source, *, override=None):
    if override:
        library = Path(override)
    else:
        temp = tempfile.TemporaryDirectory(prefix="strata-native-resize-test-")
        case.addClassCleanup(temp.cleanup)
        library = Path(temp.name) / "resize.so"
        kernel = Path(__file__).resolve().parents[3] / "physical_ai/perception" / source
        subprocess.run(
            [
                "g++", "-std=c++17", "-O3", "-fPIC", "-shared", "-fopenmp",
                "-ffp-contract=off", "-Wall", "-Wextra", "-Werror",
                str(kernel), "-o", str(library),
            ],
            check=True,
        )
    policy = patch.dict(os.environ, OMP_WAIT_POLICY="PASSIVE")
    policy.start()
    case.addClassCleanup(policy.stop)
    return resize_type(library, hashlib.sha256(library.read_bytes()).hexdigest())
