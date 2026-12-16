"""Offline S01 walker motion, path occupancy and physical separation checks."""
import math

from m8_route_contract import REAR

START, END = 2980, 3500
SPEED = 1.2
STATION, START_Y = 143.5, -3.5
LANE_HALF_WIDTH = 1.75


def check_crossing(metadata, target_gt, series, binding, trigger):
    expected = dict(name='pedestrian', blueprint='walker.pedestrian.0001', x_m=STATION,
                    y_m=START_Y, cross_speed_mps=SPEED, start_tick=START, stop_after_ticks=END)
    body = metadata['targets'].get('pedestrian', {})
    if (metadata['classical']['target'] != expected or set(metadata['targets']) != {'pedestrian'}
            or body.get('type_id') != expected['blueprint'] or len(series) != 4501
            or binding.get('fixture_walker_actor') != str(body['id'])
            or binding.get('fixture_walker_start') != str(START)
            or binding.get('fixture_walker_stop_after') != str(END)
            or binding.get('fixture_walker_mm_per_s') != '1200'):
        raise ValueError('S01 crossing binding')
    x0, y0, yaw0 = series[0]['ego_gt']
    c, s = math.cos(yaw0), math.sin(yaw0)
    hx, hy = body['extent'][:2]
    cx, cy = body['center'][:2]
    if not (0 < hx < 1 and 0 < hy < 1):
        raise ValueError('pedestrian footprint')
    # Coordinates are measured from the initial actor reference. Right is
    # positive in UE. The physical ego pose is in rear-axle, left-positive axes.
    rows = []
    previous_y, previous_speed = START_Y, 0.
    for tick, row in enumerate(series[1:], 1):
        actors = target_gt[row['frame']]
        if (set(actors) != {'pedestrian'} or row['gap'] is None or not math.isfinite(row['gap'])
                or row['frame'] != series[0]['frame'] + tick):
            raise ValueError('missing S01 pedestrian or physical gap')
        actor = actors['pedestrian']
        px, py = actor['pose']['location'][:2]
        vx, vy = actor['velocity_ue'][:2]
        forward = c*(px-x0) - s*(py+y0) + REAR[0]
        right = s*(px-x0) + c*(py+y0) + REAR[1]
        speed = s*vx + c*vy
        # CARLA accelerates the walker from rest. Use its actual velocity
        # and displacement rather than assuming instantaneous cruising.
        if not (abs(forward-STATION) <= .10 and abs(c*vx-s*vy) <= .05
                and abs((right-previous_y)-speed*.01) <= .001 and -.05 <= speed <= SPEED+.05
                and (tick >= START or abs(right-START_Y) <= .05)
                and (not START+2 <= tick < END or speed > .01)
                and (not START+100 <= tick < END or abs(speed-SPEED) <= .05)
                # The walker coasts briefly when the command is removed.
                # It must slow on that tick, keep slowing, then stay still.
                and (tick != END or speed < previous_speed-.05)
                and (not END <= tick < END+25 or speed <= previous_speed+.001)
                and (START <= tick < END+25 or abs(speed) <= .05)):
            raise ValueError(f'incorrect pedestrian motion at tick {tick}')
        previous_y, previous_speed = right, speed
        heading = math.radians(actor['pose']['rotation'][2])
        # Use both corners of each projected axis, not the actor centre.
        u, v = math.cos(heading+yaw0), math.sin(heading+yaw0)
        lateral = right + v*cx + u*cy
        radius = abs(v)*hx + abs(u)*hy
        ex, ey, yaw = row['ego_gt']
        u, v = math.cos(heading+yaw), math.sin(heading+yaw)
        closest = (math.cos(yaw)*(px-ex) - math.sin(yaw)*(py+ey)
                   + u*cx - v*cy - abs(u)*hx - abs(v)*hy)
        rows.append(dict(frame=row['frame'], ns=row['ns'], gap_m=row['gap'], right_m=right,
                         speed_mps=speed, near_from_rear_m=closest, left=lateral-radius, right=lateral+radius))
    if rows[-1]['left'] <= LANE_HALF_WIDTH or rows[0]['right'] >= -LANE_HALF_WIDTH:
        raise ValueError('incomplete pedestrian crossing')

    def event(r):
        return {k: r[k] for k in ('frame', 'ns', 'gap_m', 'right_m', 'speed_mps')}
    occupied = [r for r in rows if r['right'] >= -LANE_HALF_WIDTH and r['left'] <= LANE_HALF_WIDTH]
    center = next(r for r in rows if r['right_m'] >= 0)
    nearest = min(rows, key=lambda r: r['gap_m'])
    request = next(r for r in rows if r['ns'] >= trigger)
    blind = min(r['near_from_rear_m'] for r in rows)
    valid = (occupied[0]['ns'] <= request['ns'] <= occupied[-1]['ns']
             and request['speed_mps'] > 1 and blind >= 4.99)
    crossing = dict(passed=valid, lane_entry=event(occupied[0]), center=event(center),
                    last_occupied=event(occupied[-1]), at_request=event(request), closest=event(nearest),
                    final=event(rows[-1]), lane_minimum_gap_m=min(r['gap_m'] for r in occupied),
                    minimum_forward_from_rear_m=blind, occupied_samples=len(occupied))
    return dict(samples=len(rows), minimum_gap_m=nearest['gap_m'], final_gap_m=rows[-1]['gap_m'],
                crossing=crossing)
