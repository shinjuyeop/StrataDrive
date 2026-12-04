"""Three-ECU evidence: real endpoints, participants, Leaf renewal and shutdown.
No raw exit or timing verdict is rewritten here.
"""
import csv
import json
from pathlib import Path
from renewal_oracle import renewal_oracle


def carla_terminal_drain(folder, central):
    """Match every issued token exactly once through the negotiated Plant End."""
    pending = {}
    issued = set()
    end = None
    cancelled = completed = outstanding = 0
    try:
        plant = json.loads((folder/'plant.json').read_text())
        if not (plant['pass'] and plant['last_frame'] == plant['durable_frame'] and plant['sensor_frames'] > 0):
            raise ValueError('incomplete Plant End')
        with (folder/'central-1.events.csv').open() as stream:
            for row in csv.DictReader(stream):
                event = row['event']
                t, value, deadline = (int(row[k]) for k in ('ns','value','deadline'))
                token = (int(row['epoch']), value)
                if event == 'command-enqueue':
                    if end is not None or token in issued or t >= deadline:
                        raise ValueError('late or duplicate issuance')
                    issued.add(token)
                    pending[token] = deadline
                elif event == 'durable-plant-end':
                    if end is not None or not (0 < plant['end_received_ns'] <= t and
                            0 < central['normal_stop_complete'] < t and value == len(pending)):
                        raise ValueError('incorrect outstanding count or End boundary')
                    end, outstanding = t, value
                elif event in ('result','cancelled-on-protection'):
                    if pending.pop(token, None) != deadline or t >= deadline:
                        raise ValueError('unknown, expired or already retired token')
                    if event == 'cancelled-on-protection':
                        if end is None or not end <= central['protected_ns'] <= t:
                            raise ValueError('cancellation before terminal protection')
                        cancelled += 1
                    else:
                        completed += 1
        if (not issued or pending or end is None or cancelled != central['pending_cancelled'] or
                central['pending_expired'] or central['pre_shutdown_protection']):
            raise ValueError('incomplete terminal accounting')
    except (OSError, ValueError, KeyError) as error:
        return {'pass': False, 'error': str(error)}
    return {'pass': True, 'issued': len(issued), 'completed': completed, 'cancelled': cancelled,
            'pending_at_end': outstanding, 'end_ns': end}


def expected_paused_overflow(case,role,target,summary,watch,injection):
    # Only saturation caused by the declared stopped consumer, after an independently
    # detected deadline fault. This is a fault outcome, never normal availability.
    return (case=='owner-pause' and role==target and summary.get('overflow') is True
            and injection<=watch.get('fault_ns',0)<=summary.get('rx_overflow_ns',0)
            and summary.get('authority_highwater')==8 and summary.get('authority_rejected',0)>0)

def rear_oracle(folder,case,result,carla=False):
    folder=Path(folder);out={'pass':True,'errors':[]}
    def require(ok,why):
        if not ok:out['pass']=False;out['errors'].append(why)
    def rows(name):
        with (folder/name).open() as f:return list(csv.DictReader(f))
    try:
        capture=json.loads((folder/'capture.json').read_text())
        require(all(capture.get('peer_data_packets',{}).get(ip,0)>=4 for ip in ('10.88.0.2','10.88.0.3')),'missing both real TCP/IP paths')
        runtime=[json.loads((folder/(r+'.runtime.json')).read_text()) for r in ('central','front','rear')]
        require(len({r['netns'] for r in runtime})==3 and len({r['pid'] for r in runtime})==3,'ECUs not distinct processes/netns')
        live={r['role']:r.get('summary',{}) for r in result['processes'] if not r.get('expected_abrupt_stop')}
        for role in ('central','front','rear'):
            if role not in live:continue
            s=live[role]
            require(s.get('orderly_stop') is True and 0<s.get('stop_begin',0)<=s.get('stop_return',0)<=s.get('join_return',0),'stop/join not returned '+role)
            expected=False
            if s.get('overflow') and case=='owner-pause':
                watch=json.loads((folder/(role+'-1.native.watch.json')).read_text())
                expected=expected_paused_overflow(case,role,result['fault_target'],s,watch,int((folder/'inject').read_text()))
                if expected:out['expected_paused_consumer_overflow']={'role':role,'fault_ns':watch['fault_ns'],'overflow_ns':s['rx_overflow_ns'],'authority_rejected':s['authority_rejected']}
            require((not s.get('overflow') or expected) and s.get('rx_highwater',9)<=8 and s.get('authority_highwater',9)<=8,'unexpected overflow '+role)
        if carla:
            plant=live['plant']
            sensors=rows('carla-sensors.csv')
            end=plant['end_received_ns']
            require(case=='normal' and plant['model']=='HostCARLA' and plant['pass'] is True,'CARLA Plant closure')
            require(plant['sensor_frames']==len(sensors) and plant['durable_frame']==plant['last_frame']==int(sensors[-1]['frame']),'final durable frame')
            require(int((folder/'carla-plant-ended').read_text())==end and
                    live['central']['normal_stop_complete']<end<=live['central']['protected_ns'],'terminal hold to agreed end')
            require(all(int(b['frame'])==int(a['frame'])+1 for a,b in zip(sensors,sensors[1:])),'physical sensor frame gap')
            physical=[dict(ns=s['received_ns'],torque=s['torque_nm'],pressure=s['pressure_pa'],bus=s['bus_v'])
                      for s in sensors if s['torque_nm'] and s['pressure_pa'] and s['bus_v']]
            out['durable_frame']=plant['durable_frame']
        else:
            physical=rows('physical.csv')
        injection=int((folder/'inject').read_text()) if (folder/'inject').exists() else 0
        before=[r for r in physical if not injection or int(r['ns'])<injection]
        require(len(physical)>10 and any(float(r['torque'])>1 and float(r['pressure'])<1 for r in before),'no actual normal Drive/brake model response before injection')
        healthy=case in ('normal','restart-live','central-rejoin')
        if healthy:
            c=live['central'];f=live['front'];r=live['rear']
            require(c.get('release_ack_mask')==255 and c.get('armed_ns',0)>0,'missing real eight-participant release/arm')
            require(c.get('normal_stop_complete',0)>c.get('normal_stop_started',0)>c.get('armed_ns',0),'normal stop did not complete')
            retired = (carla_terminal_drain(folder,c)['pass'] if carla and case=='normal'
                       else c.get('pending_cancelled')==0)
            require((c.get('pre_shutdown_protection',0)>=c['normal_stop_complete'] if result.get('service') else c.get('pre_shutdown_protection')==0) and retired and c.get('pending_expired')==0,'normal command/protection failure')
            for role,s in [('front',f),('rear',r)]:
                require(s.get('pre_shutdown_protection',0)>=c.get('protected_ns',0),'premature protection '+role)
            require(r.get('drive_applied',0)>=10,'missing actual Drive commands')
            prefix=('central-2-service' if result.get('service') else 'central-2') if case=='central-rejoin' else 'central-1-rejoined' if case=='restart-live' else 'central-1'
            events=rows(prefix+'.events.csv')
            released={int(e['role']) for e in events if e['event']=='session-ack' and int(e['value'])==20}
            require(released==set(range(8)),'missing individual accepted Release ACKs')
            # release_ack_mask is generated only by accepted actual ACKs;
            # keep individual ACK events as the primary participant time axis.
            out['session_events']=len([e for e in events if e['event']=='session-ack'])
            complete=c['normal_stop_complete']
            final=[p for p in physical if int(p['ns'])>=complete]
            require(bool(final) and any(float(p['bus'])<=30 and abs(float(p['torque']))<=1 for p in final),'actual HV/torque not down after normal stop')
            if case=='central-rejoin':
                require(result.get('survivor_pids_before')==result.get('survivor_pids_after') and len(result.get('survivor_pids_before',{}))==2,'surviving ECU restarted')
                out['renewal']=renewal_oracle(folder,three=True,epoch=c['epoch'],central_prefix=prefix)
                require(out['renewal']['pass'],'new Central epoch Leaf renewal: '+str(out['renewal']['errors']))
                protected_actual=[p for p in physical if injection<=int(p['ns'])<=injection+100_000_000 and abs(float(p['torque']))<=1 and float(p['pressure'])>=100000]
                require(bool(protected_actual),'original100ms response after Central crash missing')
            if case=='restart-live':
                replaced=result.get('replacement_leaf')
                leaf=result.get('injected_leaf',{}).get('name') if replaced else None
                before=result.get('survivor_pids_before',{})
                after=result.get('survivor_pids_after')
                require(before==after and len(before)==(7 if replaced else 2),'surviving ECU restarted')
                if replaced:
                    zone=result['fault_target']
                    prefix=f'{zone}-1-replacement-{leaf}'
                    info=json.loads((folder/(prefix+'.pid.json')).read_text())
                    end=json.loads((folder/(prefix+'.end.json')).read_text())
                    watch=json.loads((folder/(prefix+'.watch.json')).read_text())
                    original=result['injected_leaf']
                    require(set(before)=={'central','front','rear','steering','brake','drive','bms','power'}-{leaf}
                            and len(set(before.values()))==7,'isolated surviving membership')
                    require(info==replaced and info['pid']!=original['pid'] and info['parent']==original['parent']==before[zone]
                            and info['pid'] not in before.values(),'replacement process identity')
                    # The BMS samples the Plant battery and publishes CAN status. Its
                    # power gate is shared with the Power actor in this fixture.
                    input_ok=end['can_rx']==0 if leaf=='bms' else end['can_rx']>0
                    if leaf=='bms':
                        limits=rows('central-1-rejoined.transport.csv')
                        require(any(row['event']=='permission-limit' and int(row['epoch'])==c['epoch']
                                    for row in limits),'no new epoch BMS permission support')
                    require(end['epoch']==c['epoch'] and end['can_tx']>0 and input_ok and not watch['fault_ns']
                            and watch['owner']['tid']==info['pid'],'replacement CAN/epoch/watchdog')
                out['renewal']=renewal_oracle(folder,three=True,epoch=c['epoch'],
                    target=None if replaced else result['fault_target'],replaced_leaf=leaf)
                require(out['renewal']['pass'],'new Epoch Leaf renewal: '+str(out['renewal']['errors']))
        else:
            injection=int((folder/'inject').read_text())
            protected=[]
            for role,s in live.items():
                if role=='plant':continue
                t=s.get('pre_shutdown_protection',0)
                require(t>=injection and t>0,'missing post-injection protection '+role)
                if role!='central':require(s.get('selected_ns',0)>=t,'actual Leaf protection not selected '+role)
                protected.append(t)
            after=[p for p in physical if int(p['ns'])>=max(protected,default=injection)]
            if result.get('physical_response') is not None:
                require(bool(result.get('energy_cycle')),'M6 physical profile applied outside energy fixture')
                from physical_response import response_oracle
                out['physical_response']=response_oracle(folder,result)
                require(out['physical_response']['pass'],'M6 actual response: '+str(out['physical_response']['errors']))
                out['physical_protection_ns']=out['physical_response'].get('first_model_complete_ns')
            else:
                protected_actual=[p for p in physical if injection<=int(p['ns'])<=injection+100_000_000 and abs(float(p['torque']))<=1 and float(p['pressure'])>=100000]
                require(bool(protected_actual),'actual torque/brake protection within original100ms not observed')
                out['physical_protection_ns']=int(protected_actual[0]['ns']) if protected_actual else None
            if case=='command-loss':
                target=result['fault_target'];events=rows(target+'-1.leaf-events.csv')
                expiry=[e for e in events if e['event']=='command-expired' and int(e['ns'])>=injection]
                require(bool(expiry) and all(int(e['ns'])>=int(e['deadline']) for e in expiry),'original command expiry not observed')
                out['expired_commands']=expiry
    except (OSError,KeyError,ValueError,TypeError,IndexError) as e:require(False,'missing three-ECU evidence: '+str(e))
    return out
