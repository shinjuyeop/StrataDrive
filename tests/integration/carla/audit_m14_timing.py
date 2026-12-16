"""M14 functional timing from raw P05 parents, plan stamps and physical receipts.

Report simulation times and Host monotonic elapsed times separately. Use alongside
audit_m11_classical.py and audit_m7_1r_work.py, which establish control and energy
acceptance. This tool makes no real-time acceptance decision.
"""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path

from audit_m7_1q_native import check, frame, wire
from evidence_io import json_rows, read_json

MS = 1_000_000


def summary(values):
    ordered = sorted(values)
    check(ordered and ordered[0] >= 0, 'missing or negative duration')
    return dict(n=len(ordered), minimum=ordered[0]/MS, p50=ordered[math.ceil(.50*len(ordered))-1]/MS,
                p95=ordered[math.ceil(.95*len(ordered))-1]/MS, maximum=ordered[-1]/MS)


def distributed_stages(row):
    """Compare durations within each clock. The two clocks have unrelated origins."""
    item = row['distributed_camera']
    capture = item['capture']
    check((row['frame'], row['source_ns']) == (item['frame'], item['source_ns']) ==
          (capture['frame'], capture['source_ns']) and
          (capture['barrier_frame'], capture['barrier_ns']) == (row['barrier_frame'], row['barrier_source_ns'])
          and capture['authority'] == 'sensor-only' and
          all(item[k+'_sha256'] == row[k]['sha256'] and capture[k+'_sensor'] == row[k+'_sensor']
              for k in ('rgb', 'depth')), 'distributed capture identity')
    nx = item['nx']
    prepare, model, decode, infer = nx['infer_stages_ns']
    restore = nx['verified_ns'] - nx['receive_ns']
    processing = nx['result_ns'] - nx['verified_ns']
    compress = item['host_compress_ns']
    check(min(prepare, model, decode, *compress) >= 0 and prepare+model+decode <= infer <= processing
          and restore >= 0 and len(compress) == 2 and item['host_request_ack_ns'] >= 0 and
          sum(compress)+item['host_request_ack_ns'] == item['host_total_ns'] <=
          row['completed_wall_ns'] - row['inference_begin_wall_ns'], 'distributed stage duration')
    return dict(host_compression=sum(compress), host_request_to_reply=item['host_request_ack_ns'],
                nx_receive_to_verified=restore, nx_preprocess=prepare, nx_model=model,
                nx_postprocess=decode, nx_inference_total=infer, nx_processing_remainder=processing-infer,
                nx_receive_to_result=processing+restore)


def parents(proof, now, end):
    """Resolve each applied role through its own P05 command and original parent."""
    roots = []
    for role in range(3):
        zone = int(role == 2)
        packet = wire(proof['commands'][role], zone, role+2, 5)
        packet.get('IQQQI')
        child = frame(packet, role, False)
        check(packet.get('B') == 1, 'missing vehicle parent')
        epoch, seq, source, expiry, *_ = packet.get('IIQQdddB')
        actual = frame(wire(proof['actual'][role], zone, 7, 9), role, True)
        check(epoch == child['epoch'] == actual['epoch'] == 42 and child['causal'] == seq and
              actual['causal'] == child['seq'] and source <= child['source'] <= actual['source'] <= now < end < expiry,
              'unlinked or expired command')
        roots.append((seq, source, expiry))
    check(len(set(roots)) == 1, 'roles applied different parents')
    return roots[0]


def stages(pair, plan_ns, control_ns, begin_ns, end_ns, expiry_ns):
    source = pair['source_ns']
    arrival = pair['barrier_source_ns']
    check(source <= arrival <= plan_ns <= control_ns <= begin_ns < end_ns < expiry_ns <= source+200*MS,
          'simulation stage order or authority')
    return dict(capture_to_delivery=arrival-source, delivery_to_plan=plan_ns-arrival,
                plan_to_control=control_ns-plan_ns, control_to_physics=begin_ns-control_ns,
                capture_to_physics=begin_ns-source, capture_to_interval_end=end_ns-source,
                parent_expiry_margin=expiry_ns-end_ns)


def evaluate(run, audit_directory=None):
    trial = run/'trial'
    audit = read_json((audit_directory or run/'audit')/'results.json')
    solver = read_json(run/'solver-audit.json')
    metadata = read_json(trial/'metric-config.json')
    config = metadata['classical']
    overlap = metadata.get('archive') == 'gzip-pair-drained-v1'
    check(audit['case'] == config['name'] and config['id'].startswith('m14-') and
          solver['status'] == 'PASS_SOLVER_WORK_SINGLE_EV' and
          solver['independently_verified_settlements'] == config['ticks'], 'functional fixture')
    pairs = {}
    wall, sim = defaultdict(list), defaultdict(list)
    distributed = (run/'bridge.json').is_file()
    remote = defaultdict(list)
    for row in json_rows(trial/'metric-pairs.jsonl'):
        key = row['frame']
        check(key not in pairs and row['barrier_frame'] == key+4 and
              all((row[s]['frame'], row[s]['source_ns']) == (key, row['source_ns']) for s in ('rgb', 'depth')),
              'missing aligned exposure')
        pairs[key] = row
        check(distributed == ('distributed_camera' in row), 'distributed timing coverage')
        if distributed:
            for stage, duration in distributed_stages(row).items():
                remote[stage].append(duration)
        if overlap:
            started = row['inference_begin_wall_ns']
            check(max(row['state_wall_ns'], row['rgb_wall_ns'], row['depth_wall_ns']) <= started
                  <= row['completed_wall_ns'], 'inference wall clock')
            wall['inference_call'].append(row['completed_wall_ns']-started)
        ready = max(row['state_wall_ns'], row['rgb_wall_ns'], row['depth_wall_ns'])
        wall['barrier_to_result'].append(row['completed_wall_ns']-row['state_wall_ns'])
        wall['inputs_ready_to_result'].append(row['completed_wall_ns']-ready)
    check(len(pairs) == config['ticks']//10, 'camera count')
    plans, controls = {}, {}
    used = set()
    for index, row in enumerate(json_rows(trial/'trace.jsonl')):
        check(row['index'] == index, 'physical timeline')
        native = row['native']
        if plan := native.get('classical'):
            if not plan['reason'] and plan['candidate']:
                key = plan['candidate']['sequence']
                check(key not in plans, 'duplicate plan')
                plans[key] = plan
        seq, until, reason = native.get('classical_control', [0, 0, 0])
        receipt = row.get('receipt')
        if not receipt or not seq or reason or native['speed_terminal']['trigger_ns']:
            continue
        original = receipt['original_actual']
        if not original['admitted_actual']['normal']:
            continue
        control = native['speed_control']
        plan = plans[seq]
        scene = plan['scene']
        capture, stamp = scene['stamp'][2:]
        pair = pairs[capture]
        now = native['now_ns']
        end = int(receipt['logical_end_ns'])
        check(now == int(receipt['logical_begin_ns']) and end-now == 10*MS, 'physical interval')
        parent = parents(original['native'], now, end)
        check(parent == (control['sequence'], control['release_ns'], control['expiry_ns']) and
              control['expiry_ns'] == until <= plan['candidate']['expiry_ns'] <= scene['times'][1] and
              stamp == pair['source_ns'] and scene['times'][0] == pair['barrier_source_ns'],
              'parent, selected plan and exposure do not agree')
        values = stages(pair, plan['release_ns'], control['release_ns'], now, end, until)
        for name, value in values.items():
            sim[name].append(value)
        previous = controls.setdefault(parent[0], (parent, seq))
        check(previous == (parent, seq), 'control identity reused')
        used.add(capture)
        if overlap:
            check(row['wall_native_begin_ns'] <= row['wall_control_begin_ns'] <= row['wall_control_end_ns']
                  <= row['wall_native_end_ns'], 'control wall clock')
            wall['control_exchange'].append(row['wall_control_end_ns']-row['wall_control_begin_ns'])
        wall['native_step'].append(row['wall_native_end_ns']-row['wall_native_begin_ns'])
        wall['advance_to_receipt'].append(row['wall_receipt_ns']-row['wall_advance_begin_ns'])
        wall['result_to_receipt'].append(row['wall_receipt_ns']-pair['completed_wall_ns'])
    check(index == config['ticks'] and len(sim['capture_to_physics']) == audit['authority_audited_intervals'],
          'incomplete physical application coverage')
    extra = dict(distributed_elapsed_ms={key:summary(data) for key, data in remote.items()}) if distributed else {}
    return dict(case=config['name'], **extra, functional_accepted=audit['passed'], realtime_evaluated=False,
                unique_controls=len(controls), unique_exposures=len(used),
                simulation_ms={key:summary(data) for key, data in sim.items()},
                host_elapsed_ms={key:summary(data) for key, data in wall.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--audit', type=Path, help='independent evaluation directory for the same run')
    args = parser.parse_args()
    print(json.dumps(evaluate(args.run, args.audit), indent=2, allow_nan=False))
