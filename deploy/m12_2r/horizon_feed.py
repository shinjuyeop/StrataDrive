"""Bound detector input preparation on the NX monotonic clock."""


def bounds(frames):
    result = []
    for row in frames:
        prep, model, decode, total = row["inference_stages_ns"]
        first = row["nx_begin_ns"] + row["rx_to_rgb_ready_ns"]
        last = row["nx_inference_end_ns"] - total
        if not (0 < first <= last and min(prep, model, decode) > 0 and prep + model + decode == total):
            raise ValueError("invalid inference bounds")
        result.append((first, last, prep, row["frame"]))
    return result


def classify(windows, start, end):
    """Intersection of half-open intervals for every feasible start, some, or none."""
    if end < start:
        raise ValueError("reversed stage")
    possible = [w for w in windows if start < end and w[0] < end and start < w[1] + w[2]]
    if any(b < end and start < a + length for a, b, length, _ in possible):
        return "overlap", possible
    return ("uncertain" if possible else "separate"), possible
