"""Plot a failed S01 run on separate NX plan and Host thermal axes, without clock fusion."""
import argparse
import csv
import hashlib
import json
from math import ceil
from pathlib import Path


def draw(run):
    plans = run/'nx/live-plan.jsonl'
    boundary = run/'trial/native-first-boundary.csv'
    thermals = run.with_suffix('.thermal.csv')
    with plans.open() as stream:
        rows = list(map(json.loads, stream))
    with boundary.open() as stream:
        event, = csv.DictReader(stream)
    with thermals.open() as stream:
        host = [(int(r['wall_ns']), int(r['temperature_mC'])/1000, int(r['throttle']))
                for r in csv.DictReader(stream)]
    if event['predicate'] != 'NX_authority':
        raise ValueError('expected an NX authority boundary')
    points = [((r['native_submit_ns']-r['slot'])/1e6, (r['native_decision']-r['slot'])/1e6) for r in rows]
    missed, = [i for i, (_, decision) in enumerate(points) if decision > 10]
    if (missed < 1 or not all(0 <= sent <= decided for sent, decided in points)
            or not all(r['active_reference'] for r in rows[:missed])
            or any(r['active_reference'] for r in rows[missed:])):
        raise ValueError('expected one late decision followed by withdrawal')
    event_time = int(event['at_ns'])
    window = [((t-event_time)/1e9, v, count) for t, v, count in host if abs(t-event_time) <= 10**10]
    if not window or window[0][0] > -9 or window[-1][0] < 9:
        raise ValueError('thermal sample window missing')
    p95 = sorted(p[1] for p in points[:missed])[ceil(missed*.95)-1]
    if (max(y for _, y in points) > 12 or any(not 50 <= v <= 105 for _, v, _ in window)):
        raise ValueError('sample beyond plot scale')
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in [plans, boundary, thermals]}
    canvas = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1040 642" width="1040" height="642"'
              ' role="img" aria-labelledby="title desc">',
              '<title id="title">S01 / 40 km/h target / distributed timing</title>',
              '<desc id="desc">Orin NX plan timing by release number. Host CPU temperature by time '
              'relative to withdrawal of authority. These axes have distinct clocks.</desc>',
              '<metadata>'+json.dumps(hashes)+'</metadata>',
              '<rect width="1040" height="642" fill="#102130"/>',
              '<g font-family="DejaVu Sans, sans-serif">']

    def text(x, y, label, size=17, color='#c3d6e3', align='start'):
        canvas.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" text-anchor="{align}">{label}</text>')

    def line(coords, color='#3c5266', width=1):
        path = ' L'.join(f'{x:.1f} {y:.1f}' for x, y in coords)
        canvas.append(f'<path d="M{path}" stroke="{color}" stroke-width="{width}" fill="none"/>')

    white, red, mint, blue = '#f2f6fa', '#ff9476', '#54dabe', '#6b9dd5'
    text(40, 47, 'S01   /   40 km/h target', 29, white)
    text(998, 47, 'Host + Orin NX    ·    authority withdrawn', 20, red, 'end')
    text(40, 93, 'Orin NX   /   plan latency (ms)', 20, white)
    text(996, 93, f'First {missed} decisions   ·   p95 {p95:.3f} ms', 17, mint, 'end')
    for n in range(0, 13, 2):
        y = 318-16*n
        text(69, y+5, n, 15, align='end')
        line([(82, y), (956, y)], red if n == 10 else '#3c5266')
    for i in [1, 50, 100, 150, 200, 250, len(points)]:
        text(82+874*(i-1)/(len(points)-1), 344, i, 15, align='middle')
    for j, color in [(1, mint), (0, blue)]:
        line([(82+874*i/(len(points)-1), 318-16*p[j]) for i, p in enumerate(points)], color, 1.6)
    x = 82+874*missed/(len(points)-1)
    y = 318-16*points[missed][1]
    canvas.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{red}"/>')
    text(938, 133, f'#{missed+1}   {points[missed][1]:.3f} ms', 17, red, 'end')
    text(82, 378, 'Native submit', 16, blue)
    text(248, 378, 'Decision', 16, mint)
    text(367, 378, '10 ms deadline', 16, red)
    text(956, 378, 'Plan number', 16, align='end')
    text(40, 432, 'Host   /   CPU package (°C)', 20, white)
    change = window[-1][2]-window[0][2]
    text(996, 432, f'{len(window)} samples   ·   throttle count change {change:+d}', 17, white, 'end')
    for n in [60, 80, 100]:
        y = 585-2.4*(n-50)
        text(69, y+5, n, 15, align='end')
        line([(82, y), (956, y)])
    for n in [-10, -5, 0, 5, 10]:
        text(519+43.7*n, 596, str(n), 15, align='middle')
    line([(519, 453), (519, 578)], red, 2)
    line([(519+43.7*t, 585-2.4*(v-50)) for t, v, _ in window], mint, 2.5)
    text(519, 627, 'Seconds from the first Host authority boundary', 16, align='middle')
    canvas.append('</g></svg>')
    return '\n'.join(canvas)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    print(draw(parser.parse_args().run))
