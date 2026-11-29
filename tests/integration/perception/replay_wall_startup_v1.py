"""Lossless retained receipt/service-time conversion, not clock extrapolation."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"carla"))
from evidence_io import json_rows


def main():
    p=argparse.ArgumentParser();p.add_argument('--capture',type=Path,required=True);p.add_argument('--binary',type=Path,required=True)
    p.add_argument('--scenario',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--require-exact',action='store_true');a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=False)
    run=json.loads((a.capture/'result.json').read_text());meta=json.loads((a.capture/'native.json').read_text())
    receipts=[]
    for row in json_rows(a.capture/'trace.jsonl'):
        # Replay needs the exact receipt and previous physics, not duplicated raw substeps.
        receipts.append(dict(receipt=row['receipt'],physics=row['physics']))
    jobs=list(csv.DictReader((a.capture/'native.csv').open()))
    f32=lambda v:struct.unpack('<f',struct.pack('<f',v))[0]
    step=run.get('model_step_ns',10_000_000)
    assert step in (5_000_000,10_000_000),'original supported model step'
    hv=run.get('hv_dependency_ns',30_000_000)
    assert hv in (30_000_000,50_000_000)
    if hv==50_000_000:
        assert run.get('wall_profile')=='wall5-hv50-v1' and step==5_000_000 and run.get('endurance_seconds')
        assert meta['hv_dependency_ns']==hv==run['native_initial']['hv_dependency_ns']
    dt=f32(f32(step/1e9)*f32(1/320))
    by_end={int(row['receipt']['work_end_ns']):row for row in receipts};used=set()
    lines=[f"{meta['initial']} {run['binding']['logical_begin_ns']} {run['binding']['actor']}"]
    for job in jobs:
        end=int(job['energy_end']);row=by_end.get(end) if end not in used else None
        tokens=[job['now'],str(int(row is not None))]
        if row:
            used.add(end);r=row['receipt'];admitted=r['original_actual']['admitted_actual'];work=r['solver_work']
            assert int(job['wheel_source'])==int(r['physics_acquisition_begin_ns'])
            assert work['valid'] and not r['wall_authority_expired_during_physics']
            wheels=row['physics']['wheels'];begin=(wheels[2]['solver_omega_rad_s']+wheels[3]['solver_omega_rad_s'])/2
            tokens += [r['frame'],r['logical_begin_ns'],r['work_end_ns'],r['wall_applied_ns'],r['physics_acquisition_begin_ns'],r['physics_acquisition_end_ns'],
                       admitted['oldest_actuator_ns'] if int(admitted['oldest_actuator_ns']) else r['wall_applied_ns'],r['coil_source_ns'],r['coil_bits'],
                       str(work['sleeping']),repr(admitted['torque_nm']),repr(dt),repr(begin)]
            tokens += [repr(w['solver_omega_rad_s']) for w in r['physics']['wheels']]
            tokens += [repr(v) for v in work['rear_mean_rad_s']] if not work['sleeping'] else ['0']*320
        lines.append(' '.join(tokens))
    assert used==set(by_end)
    source=a.output/'input.txt';source.write_text('\n'.join(lines)+'\n')
    command=[str(a.binary.resolve()),str(source.resolve()),str(a.scenario.resolve()),str((a.output/'replay').resolve())]
    if step!=10_000_000:command.append(str(step//1_000_000))
    if run.get('endurance_seconds'):
        from endurance_profile_v1 import limits
        bounds=limits(run['endurance_seconds'])
        assert step==5_000_000 and meta['diagnostic_horizon_ns']==(bounds['seconds']+5)*1_000_000_000
        command.append(str(bounds['seconds']))
        if hv!=30_000_000:command.append(str(hv//1_000_000))
    if run['fault'] == 'physical-source-loss':
        event = json.loads((a.capture/'native-source-protection.json').read_bytes())
        if not run['fault_request']['wall_ns'] <= event['source_fault_ns'] <= event['protection_service_ns']:
            raise ValueError('original source loss and resulting native service order')
        command += ['--physical-source-loss-ns', str(event['protection_service_ns'])]
    stop_path=a.capture/'native-pedestrian-stop.json'
    if stop_path.exists() and (stop:=json.loads(stop_path.read_bytes())):
        fields=('accepted_ns','epoch','physical_frame','renderer_frame','source_ns','acquired_ns','callback_ns','state_received_ns')
        rejoin=a.capture/'native-rejoin.json'
        events=a.output/'pedestrian-stop.txt'
        events.write_text(' '.join(str(stop[k]) for k in fields)+' '+
                          str(json.loads(rejoin.read_bytes())['committed_ns'] if rejoin.exists() else 0)+'\n')
        second=a.capture/'native-rejoined-stop.json'
        if second.exists() and (admission:=json.loads(second.read_bytes())):
            with events.open('a') as stream:
                stream.write(' '.join(str(admission[k]) for k in fields)+'\n')
        command+=['--pedestrian-stop',str(events.resolve())]
    subprocess.run(command,check=True)
    output=list(csv.DictReader((a.output/'replay.csv').open()));assert len(output)==len(jobs)
    differences=[dict(index=i,original=x,replay=y) for i,(x,y) in enumerate(zip(jobs,output)) if x!=y]
    source_fields=('now','energy_end','wheel_source','hv_source','hv_dependency')
    original_sources=all(all(x[k]==y[k] for k in source_fields) for x,y in zip(jobs,output))
    assert original_sources, 'replay must retain original service/energy/sensor times'
    report=dict(scope='original wall timestamp/solver replay; not new live execution',calls=len(jobs),receipts=len(receipts),exact=not differences,
                original_source_fields_equal=original_sources,
                input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),first_difference=differences[:1],different_rows=len(differences))
    (a.output/'validation.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
    if a.require_exact:assert not differences


if __name__=='__main__':main()
