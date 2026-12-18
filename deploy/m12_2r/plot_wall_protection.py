"""Compare two S01 protective transitions on elapsed Host time, without joining the runs."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from xml.sax.saxutils import escape


def read_run(path):
    boundary = path / 'trial/native-first-boundary.csv'
    with boundary.open() as stream:
        event, = csv.DictReader(stream)
    if event['predicate'] != 'NX_authority':
        raise ValueError('expected NX authority loss')
    frame, zero = int(event['last_frame']), int(event['at_ns'])
    digest = hashlib.sha256()
    points = []
    origin = previous = session = None
    with (path / 'trial/trace.jsonl').open('rb') as stream:
        for raw in stream:
            digest.update(raw)
            r = json.loads(raw)['receipt']
            if not r:
                continue
            if session is None:
                session = r['run']
            if session != r['run']:
                raise ValueError('mixed trial identities')
            n = int(r['frame'])
            if n < frame:
                continue
            actual = r['original_actual']['admitted_actual']
            xy = r['rear_axle_x_m'], r['rear_axle_y_m']
            apply, end = int(r['wall_applied_ns']), int(r['physics_acquisition_end_ns'])
            if n == frame:
                if origin is not None or not actual['normal'] or not apply <= end < zero:
                    raise ValueError('missing normal sample before withdrawal')
                origin = xy
            elif (origin is None or n != previous + 1 or not actual['protection']
                  or not zero <= apply <= end or apply <= points[-1][0]):
                raise ValueError('incomplete protective interval')
            speed = abs(r['physics']['body_forward_velocity_m_s'])
            distance = math.dist(origin, xy)
            if not math.isfinite(speed + distance):
                raise ValueError('invalid physics')
            points.append((end, speed, distance))
            previous = n
    # A brief crossing of zero does not count if motion resumes later.
    last = max(i for i, (_, v, _) in enumerate(points) if v > .05)
    if len(points) - last < 101:
        raise ValueError('insufficient stationary tail')
    curve = [((t-zero)/1e9, v*3.6, d) for t, v, d in points[:last+2]]
    if curve[-1][0] > 6 or any(v > 40 or d > 30 for _, v, d in curve):
        raise ValueError('sample beyond plot scale')
    return curve, dict(session=session, trace=digest.hexdigest(),
                       boundary=hashlib.sha256(boundary.read_bytes()).hexdigest())


def draw(lead, straight):
    first, a = read_run(lead)
    second, b = read_run(straight)
    if a['session'] == b['session'] or lead.name == straight.name:
        raise ValueError('two distinct recordings required')
    meta = escape(json.dumps({lead.name: a, straight.name: b}, sort_keys=True))
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1060 600" width="1060" height="600" '
           'role="img" aria-labelledby="title desc">',
           '<title id="title">S01 protective braking after loss of NX authority</title>',
           '<desc id="desc">Absolute longitudinal speed and rear axle displacement from two separate '
           'failed runs. Markers indicate when speed stays at or below 0.05 metres per second.</desc>',
           f'<metadata>{meta}</metadata>', '<rect width="1060" height="600" rx="14" fill="#102236"/>',
           '<g font-family="DejaVu Sans,sans-serif">']
    white, grey, grid = '#f7fbff', '#b0c6dd', '#304b61'
    series = [(lead.name, first, '#63e1c5'), (straight.name, second, '#ffab73')]

    def text(x, y, value, size=16, color=grey, anchor='start'):
        svg.append(f'<text x="{x:.1f}" y="{y:.1f}" fill="{color}" font-size="{size}" '
                   f'text-anchor="{anchor}">{escape(str(value))}</text>')

    def line(coords, color=grid, width=1):
        data = ' '.join(f'{x:.1f},{y:.1f}' for x, y in coords)
        svg.append(f'<polyline fill="none" points="{data}" stroke="{color}" stroke-width="{width}"/>')

    text(38, 46, 'S01    /    Protective braking', 27, white)
    text(1022, 45, 'Host + Orin NX    ·    CARLA SIL', 17, grey, 'end')
    text(38, 78, 'Separate runs. Neither reached the planned normal stop.', 17)
    for index, base, limit, label in [(1, 292, 40, 'Longitudinal speed  (km/h)'),
                                       (2, 521, 30, 'Rear axle displacement  (m)')]:
        text(38, base-170, label, 18, white)
        for value in range(0, limit+1, 10):
            y = base - 148*value/limit
            line([(79, y), (775, y)])
            text(64, y+5, value, 15, grey, 'end')
        for sec in range(7):
            x = 85+115*sec
            line([(x, base-148), (x, base)])
            text(x, base+23, sec, 15, grey, 'middle')
        for i, (name, points, color) in enumerate(series):
            coords = [(85+115*p[0], base-148*p[index]/limit) for p in points]
            line(coords, color, 3)
            x, y = coords[-1]
            svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{color}"/>')
            text(808, base-123+i*82, name, 17, color)
            result = (f'{points[0][1]:.2f} km/h' if index == 1 else
                      f'{points[-1][2]:.2f} m  ·  {points[-1][0]:.3f} s')
            text(808, base-96+i*82, result, 18, white)
    text(425, 581, 'Seconds from NX authority loss recorded by the Host', 16, grey, 'middle')
    svg.append('</g></svg>')
    return '\n'.join(svg)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('lead', type=Path)
    parser.add_argument('straight', type=Path)
    args = parser.parse_args()
    print(draw(args.lead, args.straight))
