"""Calibrated 2K sensor and full-field 960 detector sampling."""
import numpy as np

WIDTH, HEIGHT = 2560, 1536
W, H = 960, 576
HORIZON = HEIGHT/2 - WIDTH/2*np.tan(np.deg2rad(5))
SCALES = {'uniform': WIDTH/W, 'native': 1., 'double': .5}


def axis_map(coords, length, pivot, slope):
    """Coordinates are pixel boundaries. Match the horizon and both image edges."""
    mid = pivot * W/WIDTH
    delta = coords - mid
    radius = np.where(delta < 0, mid, length-mid)
    return pivot + delta * (slope + (WIDTH/W-slope)*(delta/radius)**2)


def axis_steps(slope):
    steps = np.asarray(slope, dtype=float)
    if steps.ndim == 0:
        steps = np.repeat(steps, 2)
    if steps.shape != (2,) or not np.all((steps > 0) & (steps <= WIDTH/W)):
        raise ValueError("invalid sampling steps")
    return tuple(steps)


def project_box(box, slope):
    sx, sy = axis_steps(slope)
    coords = np.asarray(box, dtype=float)
    if (coords.shape != (4,) or not np.isfinite(coords).all() or
            not (0 <= coords[0] < coords[2] <= W and 0 <= coords[1] < coords[3] <= H)):
        raise ValueError('invalid detection bounds')
    coords = coords.copy()
    coords[::2] = axis_map(coords[::2], W, WIDTH/2, sx)
    coords[1::2] = axis_map(coords[1::2], H, HORIZON, sy)
    return coords.tolist()


def sampling_maps(slope):
    import cv2
    sx, sy = axis_steps(slope)
    x = axis_map(np.arange(W)+.5, W, WIDTH/2, sx)-.5
    y = axis_map(np.arange(H)+.5, H, HORIZON, sy)-.5
    return cv2.convertMaps(*np.meshgrid(x.astype('f'), y.astype('f')), cv2.CV_16SC2)
