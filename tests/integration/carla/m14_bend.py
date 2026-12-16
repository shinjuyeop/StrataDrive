"""Measure the S01 approach and turn independently of speed limits reported by the planner."""
import math


def assess_bend(route, series, tracking):
    points = route['points']
    if route['scenario'] != 'S01-Bend' or len(points) != 911:
        raise ValueError('unexpected route for the S01 bend')
    edge = next(i for i, p in enumerate(points) if p['road'] != 40)
    if edge != 842 or any(p['lane'] != -7 or p['junction'] or p['width'] < 3.5 or
                          p['road'] != (40 if i < edge else 71) for i, p in enumerate(points)):
        raise ValueError('unexpected change of lane or road')
    arcs = [0.]
    for p, q in zip(points, points[1:]):
        ds = math.hypot(q['x'] - p['x'], q['y'] - p['y'])
        if not .49 < ds < .58:
            raise ValueError('invalid waypoint spacing')
        arcs.append(arcs[-1] + ds)

    # Use the last tangent point, never the first interior curve sample.
    entry = arcs[edge-1]
    curvature = max(abs(math.radians(points[i]['yaw']-points[i-1]['yaw'])) /
                    (arcs[i]-arcs[i-1]) for i in range(edge, len(points)))
    if not .009 < curvature < .011:
        raise ValueError('invalid S01 turn radius')
    start, stop = tracking['motion_origin_ns'], tracking['requested_stop_ns']
    approach = [s for s in series if start+43_340_000_000 <= s['ns'] < stop]
    if (len(approach) != 2666 or
            any(abs(b['ns']-a['ns']-10_000_000) > 2 or
                abs(b['progress']-a['progress']-.005*(a['speed']+b['speed'])) > .02
                for a, b in zip(approach, approach[1:])) or
            any(not math.isfinite(r[k]) for r in series
                for k in ('speed', 'progress', 'cross', 'heading_deg')) or
            # The final receipt closes the last interval. It has a measured
            # pose and speed, but no actuator command for a further step.
            any(r['steer'] is None or not math.isfinite(r['steer'])
                for r in series if r['ns'] < series[-1]['ns'] or r['ns'] < stop) or
            any(not math.isfinite(r['ego_gt'][2]) for r in series)):
        raise ValueError('incomplete turn measurements')
    braking = next((s for s in approach if s['speed']*3.6 < 39.), None)
    turn = [s for s in approach if s['progress'] >= entry]
    before = [s for s in approach if entry-2 <= s['progress'] < entry]
    peak = max((abs(s['speed']) for s in turn), default=0.)
    distance = (turn[-1]['progress'] - entry) if turn else 0.
    # Audited independently at 100 Hz, including the last 2 m before entry.
    # Reject an early stop, coast to rest, or a fast, late entry.
    passed = bool(braking and braking['progress'] < entry-2 and before and turn and
                  0 < approach[0]['progress'] < braking['progress'] and
                  all(2. <= s['speed'] <= 3. for s in before + turn) and
                  distance >= 10. and peak*peak*curvature <= .75 and
                  max(abs(s['cross']) for s in turn) <= .30 and
                  max(abs(s['heading_deg']) for s in turn) <= 3. and
                  abs(turn[-1]['ego_gt'][2]-turn[0]['ego_gt'][2]) > math.radians(3))
    return dict(passed=passed, entry_m=entry, max_map_curvature_inv_m=curvature,
                first_below_39_before_entry_m=(entry-braking['progress']) if braking else None,
                turn_samples=len(turn), turn_m=distance, peak_kmh=peak*3.6,
                entry_kmh=turn[0]['speed']*3.6 if turn else None,
                geometric_lateral_acceleration_mps2=peak*peak*curvature,
                peak_steer_rad=max((abs(s['steer']) for s in turn), default=None),
                peak_cross_m=max((abs(s['cross']) for s in turn), default=None),
                peak_heading_error_deg=max((abs(s['heading_deg']) for s in turn), default=None))
