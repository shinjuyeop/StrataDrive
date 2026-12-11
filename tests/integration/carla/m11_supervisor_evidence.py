"""Join planner authority to original controller requests and physical evidence."""
from collections import Counter
from math import cos, sin, hypot, isclose
from statistics import median

from audit_m7_1q_native import frame, wire


MS = 1_000_000


def endurance_mission_cap(elapsed_ns):
    seconds = elapsed_ns / 1e9
    if seconds < 17:
        return .5 - .2 * min(max((seconds - 12) / 5, 0), 1)
    if seconds < 30:
        return .3 * min(max((30 - seconds) / 6, 0), 1)
    return .5 * min(max((seconds - 36) / 4, 0), 1)


class SupervisionEvidence:
    def __init__(self, fault, cruise_origin=None):
        self.fault = fault
        self.cruise_origin = cruise_origin
        self.releases = {}
        self.learned = {}
        self.requests = {}
        self.request_sequences = {}
        self.controller_outputs = {}
        self.decisions = {}
        self.actual = {}
        self.adjusted = []
        self.following = {}
        self.issues = Counter()

    def observe(self, native, receipt):
        if row := native.get('classical'):
            self.releases[row['release_ns']] = row
        if row := native.get('learned_shadow'):
            self.learned[row['release_ns']] = row
        if row := native.get('plan_supervisor'):
            self.decisions[row['decision_ns']] = row
        request = native.get('plan_request')
        if not request:
            return None
        stamp = request['request_ns']
        if stamp not in self.requests:
            self.requests[stamp] = request
            if not request['stop']:
                self.request_sequences[request['request_sequence']] = request
            self.audit_request(request, native)
        proof = receipt.get('original_actual', {})
        call = proof.get('admitted_actual', {})
        if call.get('normal') and not call.get('normal_stop') and not request['stop']:
            self.audit_applied(proof, native['now_ns'])
        return request

    def audit_applied(self, proof, now):
        call, native = proof['admitted_actual'], proof['native']
        commands, actuals = native['commands'], native['actual']
        if len(commands) != 3 or len(actuals) != 3:
            self.issues['missing_actuator_role'] += 1
            return
        parents = set()
        for role, (command_packet, actual_packet) in enumerate(zip(commands, actuals)):
            zone = int(role == 2)
            command = wire(command_packet, zone, role + 2, 5)
            command.get('IQQQI')
            applied_command = frame(command, role, False)
            actual = frame(wire(actual_packet, zone, 7, 9), role, True)
            if command.get('B') != 1:
                self.issues['missing_command_parent'] += 1
                return
            epoch, sequence, stamp, expiry, acceleration, curvature, _, hold = command.get('IIQQdddB')
            parent = self.request_sequences.get(sequence)
            if parent is None or parent['request_ns'] != stamp:
                self.issues['unmatched_applied_command'] += 1
                return
            if not (epoch == applied_command['epoch'] == actual['epoch'] and
                    actual['causal'] == applied_command['seq'] and applied_command['causal'] == sequence and
                    stamp <= applied_command['source'] <= actual['source'] <= now and
                    now + 10*MS < int(call['exclusive_expiry_ns']) <= expiry == parent['request_expiry_ns']):
                self.issues['actual_identity_or_expiry'] += 1
                return
            if self.controller_outputs.get(stamp) != (acceleration, curvature, hold):
                self.issues['controller_output_not_applied'] += 1
                return
            parents.add(stamp)
        if len(parents) == 1:
            self.actual.setdefault(stamp, now)

    def audit_request(self, request, native):
        release, stamp = request['release_ns'], request['request_ns']
        row = self.releases.get(release)
        if not row or not row.get('scene') or not row.get('force') or not row.get('pose'):
            self.issues['missing_original_inputs'] += 1
            return
        scene, pose = row['scene'], row['pose']
        expiry=min(release+80*MS,scene['stamp'][3]+200*MS)
        if not (release+10*MS<=stamp and stamp+10*MS<=request['request_expiry_ns']<=expiry
                and request['plan_expiry_ns']==expiry and request['scene_source_ns']==scene['stamp'][3]
                and request['pose_source_ns']==pose['stamp'][3] and request['force_source_ns']==row['force'][2]):
            self.issues['request_identity_or_expiry'] += 1
            return
        if request['kind']==1:
            proposal=self.learned.get(release)
            if not proposal or proposal['status']!=10 or proposal.get('admission_ns')!=release+10*MS:
                self.issues['learned_without_admission'] += 1
                return
            if proposal['sequence']!=request['plan_sequence'] or proposal['model_revision']!=request['model_revision']:
                self.issues['learned_identity'] += 1
            raw=proposal['raw']
            trajectory=proposal.get('adjusted') or [raw[i:i+4] for i in range(0,84,4)]
            target=trajectory[2][3]
            if 'adjusted' in proposal and 'retained_velocity' in proposal:
                self.adjusted.append(proposal['retained_velocity'])
        else:
            proposal=row.get('candidate')
            if not proposal or row['reason'] or proposal['sequence']!=request['plan_sequence'] or request['model_revision']:
                self.issues['classical_identity'] += 1
                return
            trajectory,target=proposal['trajectory'],proposal['target_mps']
        if request['stop']:
            return
        control=native.get('speed_control')
        steering=native.get('lateral_control')
        if (not control or control['sequence']!=request['request_sequence'] or control['release_ns']!=stamp
                or control['expiry_ns']!=request['request_expiry_ns'] or control['input_expiry_ns']>expiry
                or not steering):
            self.issues['controller_lineage'] += 1
            return
        self.controller_outputs[stamp]=(control['acceleration_mps2'],steering['curvature_inv_m'],control['target_mps']==0)
        fraction=1+(stamp-release)/(100*MS)
        i=int(fraction)
        requested=min(target,trajectory[i][3]+(fraction-i)*(trajectory[i+1][3]-trajectory[i][3]))
        if request['kind']==1 and 'following' in proposal:
            v1,v2,nx,ny=proposal['following']['neutral']
            neutral=min(v2,v1+(fraction-1)*(v2-v1))
            self.following[stamp]=(abs(requested-neutral),hypot(trajectory[-1][0]-nx,trajectory[-1][1]-ny))
        x,y,yaw=pose['state'][:3]
        a,b=trajectory[-1][:2]
        goal=(x+cos(yaw)*a-sin(yaw)*b,y+sin(yaw)*a+cos(yaw)*b)
        recorded=request.get('goal',[])
        targets = [requested]
        if self.cruise_origin is not None:
            cap = endurance_mission_cap(stamp - self.cruise_origin)
            targets = [min(cap, requested)]
            _, route_cap, _, _, clear, gap, _, _, _, obstacle, stop = row['limits']
            # The Classical cruise branch can advance the reference to one
            # second only along the originally approved, clear trajectory.
            if (request['kind'] == 0 and not obstacle and not stop and
                    all(a[3] <= b[3] for a, b in zip(trajectory[:10], trajectory[1:11])) and
                    hypot(*trajectory[10][:2]) + 1 <= min(clear, gap)):
                targets.append(min(cap, route_cap, trajectory[10][3]))
        if (len(recorded)!=2 or not any(isclose(value,request.get('target_mps', float('nan')),
                                              rel_tol=0,abs_tol=1e-6) for value in targets)
                or not isclose(hypot(goal[0]-recorded[0],goal[1]-recorded[1]),0,abs_tol=1e-6)):
            self.issues['trajectory_not_used'] += 1

    def summarize(self, series, camera_pairs):
        end=series[-1]['ns']+1
        handoff=next((r['handoff_ns'] for r in series if r['handoff_ns']),None)
        stop_start=next((r['stop_trigger_ns'] for r in series if r['stop_trigger_ns']),None)
        warmup_end=min(self.releases,default=end)+11*50*MS+10*MS
        origin=warmup_end
        if self.requests:
            phase=min(self.requests)% (20*MS)
            origin+= (phase-origin)%(20*MS)
        # The accepted NormalStop root transfers control from the M8 driving
        # controller. The later StopLease records standing-hold authority.
        scheduled=range(origin,end,20*MS)
        eligible=range(origin,min(stop_start or end,end),20*MS)
        used=sum(t in self.actual and self.requests[t]['kind']==1 for t in eligible)
        classical=sum(t in self.actual and self.requests[t]['kind']==0 for t in eligible)
        stops=sum(t in self.requests and self.requests[t]['stop'] for t in eligible)
        result=dict(eligible=len(eligible),learned_actual=used,classical_actual=classical,normal_stop_requests=stops,
                    usage=used/len(eligible) if len(eligible) else 0,
                    excluded_normal_stop=sum(t>=stop_start and t<(handoff or end) for t in scheduled) if stop_start else 0,
                    excluded_after_stop_lease=sum(t>=handoff for t in scheduled) if handoff else 0,
                    learned_dispositions=dict(Counter(f"{r['status']}:{r['gate_reason']}" for r in self.learned.values())),
                    adjusted_requests=len(self.adjusted),minimum_retained_velocity=min(self.adjusted,default=1),
                    median_retained_velocity=median(self.adjusted) if self.adjusted else 1,
                    lineage_issues=dict(self.issues))
        first_protection=min((r['protection_detection_ns'] for r in series if r['protection_detection_ns']),default=end)
        before_protection=range(origin,min(eligible.stop,first_protection),20*MS)
        plans=[r for r in self.learned.values() if r['status']!=0 and warmup_end<=r['scheduled_ns']<first_protection]
        prior_learned=sum(t in self.actual and self.requests[t]['kind']==1 for t in before_protection)
        result['before_protection']=dict(eligible=len(before_protection),learned_actual=prior_learned,
            usage=prior_learned/len(before_protection) if before_protection else None,
            accepted=sum(r['status']==10 for r in plans),evaluated=len(plans))
        shaped=[self.following[t] for t in eligible if t in self.actual and t in self.following]
        if shaped:
            result['following_contribution']=dict(applied=len(shaped),
                changed_target=sum(speed>1e-4 for speed,_ in shaped),
                changed_path_goal=sum(distance>1e-4 for _,distance in shaped),
                median_target_delta_mps=median(speed for speed,_ in shaped),
                median_goal_delta_m=median(distance for _,distance in shaped))
        if self.fault=='none':
            result['passed']=bool(len(eligible)>=50 and result['usage']>=.9 and not self.issues)
            return result
        event=next((r for r in self.decisions.values() if r['injected']),None)
        if event is None:
            result.update(fault=self.fault,passed=False)
            return result
        onset=event['decision_ns']
        later=[r for t,r in self.requests.items() if t>=onset]
        prior=any(t<onset and self.requests[t]['kind']==1 for t in self.actual)
        fault_result=self.learned.get(event['release_ns'],{})
        detected_fault=fault_result.get('status')==(7 if self.fault=='invalid' else 4)
        if self.fault in ('timeout','invalid'):
            fallback=next((r for r in later if r['kind']==0 and r['request_ns'] in self.actual),None)
            recovered=next((r for r in later if r['kind']==1 and r['request_ns'] in self.actual),None)
            delay=(fallback['request_ns']-onset)/MS if fallback else None
            recovery=self.decisions.get(recovered['request_ns']) if recovered else None
            newest_fault=max(r['release_ns'] for r in self.decisions.values() if r['injected'])
            confirmed=bool(recovery and all(t>newest_fault and self.learned.get(t,{}).get('status')==10
                for t in (recovery['release_ns']-100*MS,recovery['release_ns']-50*MS,recovery['release_ns'])))
            samples=[r for r in series if onset-100*MS<=r['ns']<=onset+500*MS and r['steer'] is not None]
            steering_slew=max((abs(b['steer']-a['steer'])*1e9/(b['ns']-a['ns'])
                               for a,b in zip(samples,samples[1:])),default=0)
            acceleration=[(b['speed']-a['speed'])*1e9/(b['ns']-a['ns']) for a,b in zip(samples,samples[1:])]
            applied_bounds=bool(samples and max(abs(r['steer']) for r in samples)<=.3001 and steering_slew<=1.001
                                and acceleration and min(acceleration)>=-5 and max(acceleration)<=2)
            passes=(prior and detected_fault and event['authority']==1 and delay is not None and delay<=20
                    and recovered==next((p for p in later if p['kind']==1),None)
                    and confirmed and recovery['recovery']==3 and applied_bounds and not self.issues
                    and not any(r['protection'] for r in series))
            result.update(fault=self.fault,detected_ns=onset,fallback_ms=delay,recovery=recovery,
                          fallback_actual_ms=(self.actual[fallback['request_ns']]-onset)/MS if fallback else None,
                          recovery_actual_ns=self.actual[recovered['request_ns']] if recovered else None,
                          rejected_status=fault_result.get('status'),three_accepted=confirmed,steering_slew_rad_s=steering_slew,
                          acceleration_range_mps2=[min(acceleration),max(acceleration)] if acceleration else None,passed=bool(passes))
        else:
            post=[r for r in series if r['ns']>=onset]
            brake=next((r for r in post if r['protection'] and r['pressure_pa'] is not None and
                        r['pressure_pa']>=1_000_000 and abs(r['drive_torque_nm'])<=1),None)
            stopped=next((r for r in post if brake and r['ns']>=brake['ns'] and abs(r['speed'])<=.05),None)
            brake_ms=(brake['ns']-onset)/MS if brake else None
            stop_s=(stopped['ns']-onset)/1e9 if stopped else None
            fault_end=onset+150*MS
            recovered_pairs=sum(pair['source_ns']>=fault_end for pair in camera_pairs)
            valid_pose=sum(r['ns']>=fault_end and r['valid_pose'] for r in post)
            passes=(prior and detected_fault and event['authority']==3 and not later and brake_ms is not None and brake_ms<=230
                    and stop_s is not None and stop_s<=5 and brake and not self.issues and recovered_pairs and valid_pose and
                    all(not r['normal'] and r['protection_detection_ns']==onset for r in post) and
                    all(r['protection'] and not r['normal'] for r in post
                        if r['ns']>=brake['ns'] and r['pressure_pa'] is not None))
            result.update(fault=self.fault,detected_ns=onset,protection_brake_ms=brake_ms,stop_s=stop_s,
                          brake_pressure_pa=brake['pressure_pa'] if brake else None,
                          brake_drive_torque_nm=brake['drive_torque_nm'] if brake else None,
                          valid_pose_after_fault=valid_pose,camera_pairs_after_fault=recovered_pairs,
                          after_fault_requests=len(later),passed=bool(passes))
        return result
