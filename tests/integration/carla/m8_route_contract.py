"""Frozen M8 curve fixture and original ActorSnapshot rear-axle conversion."""
import json
import math
import hashlib
from pathlib import Path

REAR = [-1.3886322021484376, 7.6293945e-8, .3595409393310547]


def load_route(path, *, collection=False, endurance=False):
    raw = Path(path).read_bytes()
    r = json.loads(raw)
    if r['schema'] == 'm14-flat60-v1':
        if hashlib.sha256(raw).hexdigest() != '4964bc4072ecb8866c5e35b544f142a28d4b420bf3c2b1c74ba1a77eb5552ddd':
            raise ValueError('flat road identity')
        # Half-metre stations on the fixed OpenDRIVE road 1, driving lane -1.
        r['points'] = [dict(x=25+.5*n, y=1.8, z=0., yaw=0., pitch=0., road=1, lane=-1,
                            width=3.6, junction=False, lane_type='Driving') for n in range(2001)]
        return r
    if r['schema'] == 'm14-bend40-v1':
        if hashlib.sha256(raw).hexdigest() != '0454108334031ac15a5f1696fe0cf26a3e49d13fc94652cf6d48cfbae7612503':
            raise ValueError('S01 bend identity')
        # Reuse the frozen, hash-checked 360 m approach for both live and replay.
        approach = load_route(Path(__file__).with_name('scenarios')/'m8_straight30_v1.json')
        if r.pop('prefix') != 'm8-straight30-v1' or r['xodr_sha256'] != approach['xodr_sha256']:
            raise ValueError('S01 bend approach')
        r['points'] = approach['points'] + r['points']
        return r
    if r['schema'] == 'm14-straight40-v1':
        if hashlib.sha256(raw).hexdigest() != 'ff06a324be10301872bde4a53d8d2bdc3cb1433987aba11e897bd2310d8ce58d':
            raise ValueError('extended S01 route identity')
        return r
    if endurance:
        if hashlib.sha256(raw).hexdigest() != 'a4e2f8e005754925606fcf650a8701172184de8b38f047b68e20ed1156e2cc2d':
            raise ValueError('frozen Town04 endurance route identity')
        return r
    if collection:
        points=r['points']
        if (r['schema']!='m11-collection-route-v1' or r['map'] not in
            ('Town01_Opt','Town02_Opt','Town04_Opt','Town05_Opt','Town06_Opt') or
            r['rear_axle_actor_m']!=REAR or len(r['xodr_sha256'])!=64 or
            not 81<=len(points)<=141 or not 1000<=r['ticks']<=3000):
            raise ValueError('M11 collection route')
        road=points[0]['road']
        for i,p in enumerate(points):
            if (p['road']!=road or p['junction'] or p['width']<3.25 or p['lane']!=-1 or
                not all(math.isfinite(p[k]) for k in ('x','y','z','yaw','pitch','width')) or
                abs(p['z']-points[0]['z'])>.15 or abs(p['pitch'])>.4):
                raise ValueError('M11 collection road geometry')
            if i and (not .48<math.hypot(p['x']-points[i-1]['x'],p['y']-points[i-1]['y'])<.53 or
                      abs(math.remainder(p['yaw']-points[i-1]['yaw'],360))>.16):
                raise ValueError('M11 collection spacing or curvature')
        return r
    reference = r['schema'] in ('m8-reference-v1','m8-reference-v2')
    stop30 = r['schema']=='m8-normal-stop30-v1'
    reference = reference or stop30
    v2 = r['schema']=='m8-reference-v2'
    scenario = 'S01' if stop30 else r.get('scenario') if reference else 'S02'
    contracts = {'S01': (300,6000,721,'d4a00933dacfabc7574a1737b2e602b57fed19eb16f5ec8b0a900af61c84e533'),
                 'S03': (345,8000,679,'9403807df84667d8f4364e8e0a1e5bdce86b6f302f0da053cfb999e7068b45d5')}
    if v2:contracts={'S03':(395,8000,779,'696f12a9bfc128958f73f8d0da17f1a7ad265dc5e27c611760f023cdfd387638')}
    if stop30:contracts={'S01':(240,6000,721,'58e147d0e35128b951434751795920a673d3b83ed116865a93f2e4b41896ca1a')}
    if reference and (scenario not in contracts or
            hashlib.sha256(Path(path).read_bytes()).hexdigest()!=contracts[scenario][3]):
        raise ValueError('frozen reference identity')
    completion,ticks,size = contracts[scenario][:3] if reference else (300,6000,721)
    if (r['schema'] not in ('m8-curve30-v1','m8-reference-v1','m8-reference-v2','m8-normal-stop30-v1')
            or r['map'] != ('Town06_Opt' if reference else 'Town04_Opt')
            or r['completion_m'] != completion or r['ticks'] != ticks
            or r['rear_axle_actor_m'] != REAR
            or len(r['xodr_sha256']) != 64 or len(r['points']) != size):
        raise ValueError('route contract')
    previous = None
    for p in r['points']:
        if (not all(math.isfinite(p[k]) for k in ('x','y','z','yaw','pitch','width'))
                or p['junction'] or p['width'] < 3
                or (reference and p['lane_type'] != 'Driving')
                or (not reference and p['lane'] != -1)):
            raise ValueError('route point')
        if previous:
            d = math.hypot(p['x']-previous['x'], p['y']-previous['y'])
            turn = math.atan2(math.sin(math.radians(p['yaw']-previous['yaw'])),
                              math.cos(math.radians(p['yaw']-previous['yaw'])))
            upper_spacing = .75 if scenario=='S03' else .53
            max_curvature = {'S01':1e-5,'S02':.008,'S03':.0225}[scenario]
            if not .48 < d < upper_spacing or abs(turn)/d > max_curvature:
                raise ValueError('route spacing/curvature')
        previous = p
    return r


def pose_from_snapshot(transform, route, carla):
    x,y,z = route['rear_axle_actor_m']
    rear = transform.transform(carla.Location(x=x,y=y,z=z))
    yaw = -math.radians(transform.rotation.yaw)
    return dict(x_m=rear.x,y_m=-rear.y,yaw_rad=math.atan2(math.sin(yaw),math.cos(yaw)))


def wall_route(path):
    """Select a fixed contiguous sector of the frozen M8 route for low-speed wall runs."""
    raw = Path(path).read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    if digest == 'a4e2f8e005754925606fcf650a8701172184de8b38f047b68e20ed1156e2cc2d':
        route = json.loads(raw)
        return dict(route, start_index=0, original_sha256=digest)
    sectors={'d21f0bf96b7572373995e95bb8ad6bd2f2902c2d63a75ee6ce1a073f93e1ee1c':160,
             'd4a00933dacfabc7574a1737b2e602b57fed19eb16f5ec8b0a900af61c84e533':0}
    first=sectors[digest]
    route=load_route(path)
    return dict(route,points=route['points'][first:],start_index=first,original_sha256=digest)


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description='Export frozen M8 rear-axle waypoints for the NX controller')
    p.add_argument('profile',type=Path)
    p.add_argument('destination',type=Path)
    args=p.parse_args()
    with args.destination.open('x') as output:
        for point in wall_route(args.profile)['points']:
            print(point['x'],-point['y'],file=output)
