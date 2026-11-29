"""Confirm side-clipped pedestrians using independent views of the current image."""


def iou(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return intersection / (area_a + area_b - intersection)


def at_side(box):
    # All six views have already been mapped to the 640x384 detector grid.
    return box[0] <= 2 or box[2] >= 638


def apply(detections, observations):
    # Each observation contains view ID, head ID, class, score and box coordinates.
    people = [row for row in observations if row[2] == 0 and row[3] >= 0.8 and at_side(row[4:])]
    supported = []
    for index, first in enumerate(people):
        for second in people[index + 1:]:
            if first[0] != second[0] and iou(first[4:], second[4:]) >= 0.55:
                stronger = first if first[3] >= second[3] else second
                supported.append((min(first[3], second[3]), stronger[4:]))
    if not supported:
        return detections

    result = list(detections)
    for score, box in sorted(supported, key=lambda pair: -pair[0]):
        matches = [d for d in result if d["class_id"] == 0 and iou(box, d["box"]) >= 0.4]
        if not matches:
            result.append(dict(class_id=0, score=score, box=box))
        elif len(matches) > 1:
            best = max(matches, key=lambda d: d["score"])
            duplicates = {id(d) for d in matches if d is not best and at_side(d["box"])
                          and iou(best["box"], d["box"]) >= 0.9}
            result = [d for d in result if id(d) not in duplicates]
    return result
