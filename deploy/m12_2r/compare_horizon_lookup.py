"""Verify two PLAN lookup traces and report any floating-point pose differences."""
import argparse
import hashlib
import json
from pathlib import Path


def differences(x, y, maxima, path=()):
    if type(x) is not type(y):
        raise ValueError(f"different types at {path}")
    if isinstance(x, dict) and x.keys() == y.keys():
        for key in x:
            differences(x[key], y[key], maxima, path + (key,))
    elif isinstance(x, list):
        for a, b in zip(x, y, strict=True):
            differences(a, b, maxima, path)
    elif x != y:
        if (not isinstance(x, float) or len(path) != 2 or path[0] not in ('pose', 'capture_pose')
                or path[1] not in ('state', 'covariance')):
            raise ValueError(f"different native result at {path}")
        name = '.'.join(path)
        maxima[name] = max(maxima.get(name, 0), abs(x-y))


def verify(host, arm):
    metrics, traces = [], []
    maxima = {}
    for stem in (host, arm):
        trace = stem.with_suffix('.raw').read_bytes()
        report = json.loads(stem.with_suffix('.json').read_bytes())
        if hashlib.sha256(trace).hexdigest() != report['native_sha256']:
            raise ValueError("wrong native trace")
        lines = trace.splitlines()
        if not lines or len(lines) != report["reused"]["count"] or len(lines) != report["fresh"]["count"]:
            raise ValueError("incomplete PLAN trace")
        traces.append(lines)
        metrics.append(report)
    if [m["architecture"] for m in metrics] != ["x86_64", "aarch64"]:
        raise ValueError("expected Host and Orin NX results")
    if any(metrics[0][k] != metrics[1][k] for k in ('input_sha256', 'exposures', 'accepted')):
        raise ValueError("different data or admissions")
    for x, y in zip(*traces, strict=True):
        differences(json.loads(x), json.loads(y), maxima)
    return dict(timing=metrics, absolute_difference=maxima)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("arm", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.host, args.arm), indent=2, allow_nan=False))
