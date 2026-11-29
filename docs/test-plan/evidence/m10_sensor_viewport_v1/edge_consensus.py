"""Offline candidate using the six existing views of the current camera frame."""
from check_edge_candidates import iou


def at_side(box):
    return box[0] <= 2 or box[2] >= 638


def apply(detections, observations):
    people = [a for a in observations if a[2] == 0 and a[3] >= .8 and at_side(a[4:])]
    if not people:
        return detections
    supported = []
    for i, a in enumerate(people):
        for b in people[i+1:]:
            if a[0] == b[0] or iou(a[4:], b[4:]) < .55:
                continue
            box = a[4:] if a[3] >= b[3] else b[4:]
            supported.append((min(a[3], b[3]), box))
    if not supported:
        return detections
    result = list(detections)
    for score, box in sorted(supported, key=lambda pair: -pair[0]):
        matching = [r for r in result if r["class_id"] == 0 and iou(box, r["box"]) >= .4]
        if not matching:
            result.append(dict(class_id=0, score=score, box=box))
        elif len(matching) > 1:
            winner = max(matching, key=lambda r: r["score"])
            result = [r for r in result if r is winner or r not in matching or
                      not (at_side(r["box"]) and iou(winner["box"], r["box"]) >= .9)]
    return result
