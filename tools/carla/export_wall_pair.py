"""Reproduce the two wall-clock examples from the original CARLA logs."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess

DEPLOY = Path(__file__).resolve().parents[2]/'deploy'


def read(path):
    return json.loads(path.read_bytes())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(root, hashes, name):
    require(hashlib.sha256((root/name).read_bytes()).hexdigest() == hashes[name], name)


def export_image(trial, number, run, dest):
    with (trial/'shadow-pairs.jsonl').open() as stream:
        pair, = (r for r in map(json.loads, stream) if r['frame'] == number)
    ack, = (r for r in read(trial/'shadow-transport.json') if r['frame'] == number)
    raw, = trial.glob(f'*-pairs/{number}-rgb.bgra')
    data = raw.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    require(pair['run'] == run and pair['source_ns'] == ack['source_ns'] and
            (pair['width'], pair['height']) == (960, 576) and len(data) == 960*576*4 and
            digest == pair['rgb_sha256'] == ack['rgb_sha256'], 'camera evidence')
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-n', '-f', 'rawvideo',
                    '-pixel_format', 'bgra', '-video_size', '960x576', '-i', '-',
                    '-frames:v', '1', '-pix_fmt', 'rgb24', '-threads', '1', str(dest)],
                   input=data, check=True)
    print(number, digest, len(ack['detections']), 'detections')


def capture(trial, run, expected):
    trace = {}
    digest = hashlib.sha256()
    with (trial/'trace.jsonl').open('rb') as stream:
        for line in stream:
            digest.update(line)
            row = json.loads(line)
            receipt = row['receipt']
            if not receipt:
                require(not trace, 'unexpected missing receipt')
                continue
            frame = int(receipt['frame'])
            applied = int(receipt['wall_applied_ns'])
            require(receipt['run'] == run and int(row['frame'])+1 == frame and
                    (not trace or frame-1 in trace and applied > trace[frame-1][0]),
                    'inconsistent physics')
            trace[frame] = applied, float(receipt['physics']['body_forward_velocity_m_s'])
    require(digest.hexdigest() == expected, 'unexpected trace')
    return trace


def graph(output, series):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 600" role="img" aria-labelledby="title desc">',
             '<title id="title">CARLA · Measured speed across two control transitions</title>',
             '<desc id="desc">Each panel uses its own time scale. Upper panel shows a return to Learned. Lower panel shows the stop after loss of authority.</desc>',
             '<rect width="960" height="600" fill="#102130" rx="12"/>',
             '<g font-family="DejaVu Sans,sans-serif" fill="#f0f6fa">']
    for i, (title, trace, origin, end, ticks, levels, label) in enumerate(series):
        top = 90+279*i
        def x(t):
            return 92+826*(t-ticks[0])/(ticks[-1]-ticks[0])
        def y(v):
            return top+146*(levels[-1]-v)/(levels[-1]-levels[0])
        def text(a, b, s, size=14, color='#b8cddb', align='start'):
            parts.append(f'<text x="{a:.1f}" y="{b:.1f}" font-size="{size}" fill="{color}" text-anchor="{align}">{s}</text>')
        text(36, top-49, title, 21, '#f0f6fa')
        text(92, top-15, 'Forward speed (m/s)')
        text(918, top-15, label, 15, '#ffc473', 'end')
        left, right = x(0), x(end)
        parts.append(f'<rect x="{left:.1f}" y="{top}" width="{right-left:.1f}" height="146" fill="#ffb455" opacity=".13"/>')
        for v in levels:
            if v >= 0:
                text(79, y(v)+5, f'{v:g}', align='end')
            parts.append(f'<path d="M92 {y(v):.1f}h826" stroke="#395063"/>')
        for t in ticks:
            text(x(t), top+170, f'{t:g}', align='middle')
        for a in (left, right):
            parts.append(f'<path d="M{a:.1f} {top}v146" stroke="#ffc473" stroke-dasharray="4 4"/>')
        points = [((ns-origin)/1e6, v) for ns, v in trace.values()
                  if ticks[0] <= (ns-origin)/1e6 <= ticks[-1]]
        require(len(points) >= 30 and all(levels[0] <= v <= levels[-1] for t, v in points), 'plot bounds')
        poly = ' '.join(f'{x(t):.2f},{y(v):.2f}' for t, v in points)
        parts.append(f'<polyline points="{poly}" fill="none" stroke="#57dbc7" stroke-width="3"/>')
        text(506, top+194, 'Host elapsed time from transition (ms)', align='middle')
    parts.extend(['</g>', '</svg>'])
    output.write_text('\n'.join(parts)+'\n')


def export(high, output):
    output.mkdir(parents=True, exist_ok=True)
    grid = high/'grid'
    a, b = grid/'w14c', high/'s01wall/obstacle/zoom/w14lw'
    learned = read(DEPLOY/'m14-learned-refresh.json')['runs']['w14c']
    follow = read(DEPLOY/'m14-1-wall-recovery.json')['attempts']['w14lw']
    for name in ('trial/result.json', 'trial/shadow-pairs.jsonl', 'active-plan-audit.json'):
        verify(grid, learned['sha256'], 'w14c/'+name)
    for name in ('trial/result.json', 'trial/native-first-boundary.csv', 'trial/shadow-transport.json'):
        verify(b, follow['sha256'], name)
    run = read(a/'trial/result.json')['binding']['run']
    first = capture(a/'trial', run, learned['sha256']['w14c/trial/trace.jsonl'])
    second = capture(b/'trial', follow['run'], '3de77c5b0e163ccb841c6d113b14787bca8bcfc4bbc769cc8ac91a664c4b341e')
    with (b/'trial/native-first-boundary.csv').open() as stream:
        boundary, = csv.DictReader(stream)
    require(boundary == follow['first_boundary'] and boundary['predicate'] == 'NX_authority', 'authority')
    lost = int(boundary['at_ns'])
    verify(grid, {'w14c.transitions.json': '24979821a85bcb6e35e2a1de0e47c9daf14d5fa6baf725ee57198263a551ca75'},
           'w14c.transitions.json')
    switch, = read(grid/'w14c.transitions.json')['moving_transitions']
    require((switch['frame'], switch['recovered_frame'], switch['prior_model']) == (5551, 5562, 4302)
            and first[5562][0]-first[5551][0] == switch['classical_span_ns'] == 109986449, 'handover')
    require(second[4381][0] < lost <= second[4382][0], 'boundary not between applies')
    stopped = next(t for t, v in second.values() if t >= lost and abs(v) <= .05)
    require(all(abs(v) <= .05 for t, v in second.values() if t >= stopped), 'missing stop hold')
    to_stop = (stopped-lost)/1e6
    print('first held stop (ms)', to_stop)
    for trace, origin, lo, hi in ((first, first[5551][0], -250, 500), (second, lost, -500, 4500)):
        values = [v for ns, v in trace.values() if lo <= (ns-origin)/1e6 <= hi]
        print(len(values), min(values), max(values))
    export_image(a/'trial', 3932, run, output/'town04-3932.png')
    export_image(b/'trial', 4371, follow['run'], output/'s01-4371.png')
    graph(output/'wall-transitions.svg', [
        ('Town04    /    w14c    /    Learned recovery', first, first[5551][0], 109.986449,
         [-250, 0, 110, 250, 500], [.46, .48, .50, .52], 'Classical control    109.986 ms'),
        ('Town06    /    w14lw    /    Protective stop', second, lost, to_stop,
         [-500, 0, 1000, 2000, 3000, 4000, 4500], [-.2, 0, 2, 4, 6], f'NX authority lost to |v| ≤ 0.05 m/s    {to_stop:.1f} ms')
    ])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('high', type=Path)
    parser.add_argument('output', type=Path)
    export(**vars(parser.parse_args()))
