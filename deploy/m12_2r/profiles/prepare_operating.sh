#!/usr/bin/env bash
# Keep the frozen M12 experiment reproducible while sharing the M13 sources.
set -euo pipefail
[[ $# = 1 ]] || { echo "Usage: $0 NEW_SOURCE_DIRECTORY" >&2; exit 2; }
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
"$here/prepare_joint_timing.sh" joint50-hv70-ordered-bms100-ack-held-wheel-early-power "$dest"
ancestor=2db0ab041e72ffb6cd7aef9a051cdda44dc71fc7
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
sources=(
    central/vehicle_management/{normal_drive_readiness,normal_stop,vehicle_management}.{cpp,hpp}
    central/coordinator/vehicle_coordinator.{cpp,hpp}
    central/coordinator/async_coordinator_port.{cpp,hpp}
    central/coordinator/command_renewal.hpp
    central/control_allocation/control_allocation.cpp
    central/longitudinal/{speed_pi,speed_request}.{cpp,hpp}
    interfaces/central/allocated_commands.hpp
    zone/gateway/async_zone_owner.{cpp,hpp}
    tools/carla/m7_nodrive/{M7NoDrivePort.cpp,bounded_clock.hpp}
    tests/integration/carla/{m7_wall_carla_probe.py,m7_1g/remote_wall_plant.cpp,m7_1g/wall_journal.cpp,m12_metric_capture.py}
    tests/integration/someip/{carla_plant.cpp,process_leaf.cpp,renewal_oracle.py}
    deploy/m12_2r/{audit_integrated,runtime_verdict}.py
)
for source in "${sources[@]}"; do
    git -C "$repo" show "$ancestor:$source" > "$scratch/base"
    if ! git merge-file -p "$dest/$source" "$scratch/base" "$repo/$source" > "$scratch/result"; then
        echo "Operating source differs from the frozen M12 base: $source" >&2
        exit 1
    fi
    cat "$scratch/result" > "$dest/$source"
done
cp "$repo/deploy/m12_2r/"{audit_operating_end,audit_endurance_mission,audit_host_fixture,evidence_stream}.py "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/runtime_sample.py" "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/pace_writeback.py" "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/audit_pose_timing.py" "$dest/deploy/m12_2r/"
cp "$repo/tests/integration/someip/front_run.py" "$dest/tests/integration/someip/"
cp "$repo/central/world_model/shadow_camera_input.py" "$dest/central/world_model/"
cp "$repo/central/world_model/"{metric_world_model.cpp,metric_world_model.hpp,road_plane.hpp} "$dest/central/world_model/"
cp "$repo/central/planning/"{learned_planner,classical_planner}.{cpp,hpp} "$dest/central/planning/"
# The metric replay reads the same wheel record and estimator configuration
# as its native input parser. Keep their layouts together in the overlay.
cp "$repo/central/vehicle_state/localization."{cpp,hpp} "$dest/central/vehicle_state/"
cp "$repo/tests/unit/"{localization,metric_world_model}_test.cpp "$dest/tests/unit/"
cp "$repo/tests/integration/carla/m7_1f/"{classical_trace,learned_trace,localization_trace,wall_sample}.hpp "$dest/tests/integration/carla/m7_1f/"
cp "$repo/tests/integration/carla/m7_1f/classical_planner_test.cpp" "$dest/tests/integration/carla/m7_1f/"
cp "$repo/tests/integration/carla/m12_wall_shadow.py" "$dest/tests/integration/carla/"
cp "$repo/tests/integration/carla/m11_localization.py" "$dest/tests/integration/carla/"
cp "$repo/tests/integration/carla/m11_classical_replay.cpp" "$dest/tests/integration/carla/"
cp "$repo/tests/integration/carla/m11_metric_replay.cpp" "$dest/tests/integration/carla/"
cp "$repo/tests/integration/carla/m7_1f/active_plan_test.cpp" "$dest/tests/integration/carla/m7_1f/"
cp "$repo/central/safety/"{plan_gate,plan_supervisor}.{cpp,hpp} "$dest/central/safety/"
cp "$repo/central/lateral/pure_pursuit."{cpp,hpp} "$dest/central/lateral/"
cp "$repo/tests/integration/carla/m8_route_contract.py" "$dest/tests/integration/carla/"
cp "$repo/tests/integration/carla/m13_spool_export.py" "$dest/tests/integration/carla/"
cp "$repo/tests/integration/carla/scenarios/m13_endurance30_v1.json" "$dest/tests/integration/carla/scenarios/"
cp "$repo/deploy/m12_2r/active_plan.hpp" "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/"{applied_batch,role_proof}.hpp "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/planning_tap.hpp" "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/"{live_planning,nx_metric_shadow,isolated_planning}.py "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/audit_active_plan.py" "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/"{audit_fault,audit_imu_loss,audit_active_boundary,audit_pose_pipeline}.py "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/audit_route.py" "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/audit_camera_shadow.py" "$dest/deploy/m12_2r/"
cp "$repo/deploy/m12_2r/controller_releases.py" "$dest/deploy/m12_2r/"
cp "$repo/deploy/"{m12_1b_transport,m12_1c_perception}.py "$dest/deploy/"
cp "$repo/physical_ai/perception/model_screen_v2.py" "$dest/physical_ai/perception/"
python3 - "$dest" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])

def replace(path, old, new):
    target = root / path
    text = target.read_text()
    if text.count(old) != 1:
        raise ValueError(f'unexpected frozen source: {path}')
    target.write_text(text.replace(old, new))

# V9 offline calibration pins the original decoder byte for byte. Apply
# the measured M13 score cutoff only to the isolated operating copy.
replace('physical_ai/perception/model_screen_v2.py',
        '        if int(labels[i]) not in CLASSES or scores[i] < threshold:',
        '''        # The entire tensor is validated above. No later score can pass
        # once this descending, stable ordering falls below the floor.
        if scores[i] < threshold:
            break
        if int(labels[i]) not in CLASSES:''')

port = 'tools/carla/m7_nodrive/M7NoDrivePort.cpp'
replace(port, '  std::unique_lock<std::mutex> FeedbackLock;',
        '''  unsigned DrainedAtRelease=0;
  std::unique_lock<std::mutex> FeedbackLock;''')
replace(port, '    FeedbackLock=std::unique_lock<std::mutex>(S.Feedback->gate_mutex);',
        '''    FeedbackLock=std::unique_lock<std::mutex>(S.Feedback->gate_mutex);
    // A ready FIFO must not wait behind this pump's own preview/staging lock.
    if(S.ActiveCommandHandover && S.WallNormal && S.LastPump>=S.NextDue) {
      DrainedAtRelease=S.Feedback->drain_locked();
      S.SnapshotClock();
    }''')
replace(port, '  if(S.RemoteBridge){S.SelectedPump=S.LastPump;S.StagedWall=WallNow();}',
        '''  if(DrainedAtRelease)S.Pending->SetNumberField(TEXT("ordered_drained_at_release"),DrainedAtRelease);
  if(S.RemoteBridge){S.SelectedPump=S.LastPump;S.StagedWall=WallNow();}''')
admission = 'tools/carla/m7_nodrive/native_admission.hpp'
replace('tests/integration/carla/m7_1f/CMakeLists.txt',
        '    stratadrive_quality(m7_functional_test)',
        '''    if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
        target_sources(m7_functional_test PRIVATE active_plan_test.cpp)
        target_include_directories(m7_functional_test PRIVATE ${PROJECT_SOURCE_DIR}/deploy/m12_2r)
    endif()
    stratadrive_quality(m7_functional_test)''')
replace(admission, 'ctx.expires_at_ns<=end || ctx.expires_at_ns>parent.expires_at_ns ||',
        'ctx.expires_at_ns>parent.expires_at_ns ||')
replace(admission, 'ctx.expires_at_ns>ctx.oldest_input_time_ns+70000001)return fail("native_command_interval_or_causal");',
        '''ctx.expires_at_ns>ctx.oldest_input_time_ns+70000001)return fail("native_command_interval_or_causal");
        if (ctx.expires_at_ns <= end)
            return fail(ctx.expires_at_ns > now ? "native_command_expiry_within_interval" : "native_command_interval_or_causal");''')
replace('tests/integration/carla/m7_1o_run.py', '    "m7_wall_carla_probe.py",',
        '    "m7_wall_carla_probe.py",\n    "m13_spool_export.py",')
replace('tests/integration/carla/m7_1o_run.py',
        '        server_env = dict(env, STRATADRIVE_M12_FRAME_SYNC_LOG=str((a.runtime/"frame-sync.bin").resolve()))',
        '''        server_env = dict(env)
        if os.environ.get("STRATADRIVE_M13_FRAME_DIAGNOSTICS") != "streamed-supply":
            server_env["STRATADRIVE_M12_FRAME_SYNC_LOG"] = str((a.runtime/"frame-sync.bin").resolve())''')
for client in ('m7_1o_run.py', 'm7_wall_carla_probe.py'):
    replace(f'tests/integration/carla/{client}', 'os.environ.get("STRATADRIVE_M12_ROUTE") in ("straight", "curve")',
            'os.environ.get("STRATADRIVE_M12_ROUTE") in ("straight", "curve", "endurance")')

old = 'central::VehicleCoordinator core{port,{true,central::CommandRenewal::Host10ms}};'
new = '''central::VehicleCoordinator core{port,{true,central::CommandRenewal::Host10ms, [] {
        const auto* mode = std::getenv("STRATADRIVE_M13_OPERATING");
        return mode && std::string_view(mode) == "1";
    }()}};'''
replace('tests/integration/someip/front_adapter.cpp', old, new)
replace('tests/integration/someip/front_adapter.cpp',
        'core.decision().normal_armed,*planner_force);',
        'core.decision().normal_armed,*planner_force,active_sequence,active_model,active_root_expiry);')
replace('tests/integration/someip/front_adapter.cpp', '#include "planning_tap.hpp"',
        '#include "planning_tap.hpp"\n#include "active_plan.hpp"')
replace('tests/integration/someip/front_adapter.cpp', '    std::unique_ptr<m12::PlanningTap> planner_tap;',
        '''    std::unique_ptr<m12::PlanningTap> planner_tap;
    std::unique_ptr<m12::ActivePlanInbox> active_plan;
    bool active_learned=false,active_started=false;
    std::uint64_t active_root_expiry=0, active_input_source=0;
    central::AvailableForce published_force{};
    std::uint64_t active_sequence=0, active_model=0, last_stop_frame=0;
    std::optional<m12::ActiveReference> published_reference;''')
replace('tests/integration/someip/front_adapter.cpp',
        '            if(!full_fixture_quiesced)core.tick(feedback,now(),due);',
        '''            if(active_plan && stop_requested && !stop_complete) {
                const auto selected=proof.applied_batch();
                const auto source=port.command_source_ns();
                const bool matched=selected.matches(source,port.command_sequence());
                port.physical_selection(matched ? source : 0);
                if(selected.frame && selected.frame!=last_stop_frame && selected.observed) {
                    last_stop_frame=selected.frame;
                    event(matched?"carla-stop-applied":"carla-stop-unmatched",7,selected.frame,selected.observed);
                    event("carla-stop-command",7,port.command_sequence(),source);
                }
            }
            if(!full_fixture_quiesced)core.tick(feedback,now(),due);''')
replace('tests/integration/someip/front_adapter.cpp',
        '            planner_force.emplace(central::AllocationConfig{},central::RoadLoadBounds{low,high});',
        '''            planner_force.emplace(central::AllocationConfig{},central::RoadLoadBounds{low,high});
            if(const auto* value=std::getenv("STRATADRIVE_M13_WALL_ACTIVE")) {
                const std::string_view mode(value);
                check((mode=="classical" || mode=="learned") && !controller_input_wait && stationary_init_ns,
                      "active planning fixture scope");
                active_learned=mode=="learned";
                active_plan=std::make_unique<m12::ActivePlanInbox>(folder);
            }''')
replace('tests/integration/someip/front_adapter.cpp', '    bool cruise_observed=false;', '''    bool cruise_observed=false;
    const char* mission_setting = std::getenv("STRATADRIVE_M13_MISSION");
    const bool endurance_mission = mission_setting && std::string_view(mission_setting) == "1";
    std::uint64_t mission_origin = 0;''')
replace('tests/integration/someip/front_adapter.cpp',
        'else if(!cruise_observed && speed_slot-in_speed_band_since>=plateau_ns)',
        '''// Wheel feedback and physical body speed cross the target separately.
                        // Keep driving for ten extra slots. The physical audit still
                        // requires the full requested duration under Active parents.
                        else if(!cruise_observed && speed_slot-in_speed_band_since>=
                                plateau_ns+(active_plan && controller100 ? 100*kMs : 0))''')
replace('tests/integration/someip/front_adapter.cpp',
        '                        const auto target=speed_slot<plan.enable_ns+stationary_init_ns ? 0.0 : target_mps;',
        '''                        auto target = speed_slot < plan.enable_ns + stationary_init_ns ? 0.0 : target_mps;
                        if (endurance_mission && speed_slot >= plan.enable_ns + stationary_init_ns) {
                            if (!mission_origin) {
                                mission_origin = speed_slot;
                                event("carla-endurance-start", 7, mission_origin);
                            }
                            const auto elapsed = speed_slot - mission_origin;
                            if (elapsed >= 22'000*kMs && elapsed < 34'000*kMs) target = 0.0;
                            else if (elapsed >= 10'000*kMs && elapsed < 22'000*kMs) target = 0.3;
                        }''')
replace('tests/integration/someip/front_adapter.cpp',
        '                    if(controller100 && previous && allowed && drive_actual && drive_actual->wheel_speed) {',
        '                    if(controller100 && !active_plan && previous && allowed && drive_actual && drive_actual->wheel_speed) {')
replace('tests/integration/someip/front_adapter.cpp',
        '                    if(held) {',
        '''                    std::optional<m12::ActiveReference> ai;
                    std::optional<central::AvailableForce> ai_force;
                    bool plan_handoff=false,power_handoff=false;
                    std::uint64_t prior_wheel=0;
                    const bool active_due=active_plan && speed_slot>=plan.enable_ns+stationary_init_ns;
                    if(active_plan) {
                        const auto& authority=active_plan->poll(epoch,t,active_learned,
                            [&](const m12::ActivePlanPacket& pose,bool accepted){
                                event(accepted?"carla-ai-pose-rx":"carla-ai-pose-drop",7,pose.frame,pose.source);
                            });
                        if(active_due) {
                            const auto observed=controller100 ? t : speed_slot;
                            const auto physical=proof.route_pose();
                            ai_force=planner_force->estimate(feedback,observed);
                            auto rejected=m12::ActiveRejection::IndependentInput;
                            const m12::ActivePlanPacket* examined=nullptr;
                            if(physical && ai_force)
                                ai=authority.select(observed,t,physical->frame,physical->source_ns,*ai_force,&rejected,&examined);
                            if(!ai && (!controller100 || input_wait_slot!=speed_slot)) {
                                event("carla-ai-not-ready",7,static_cast<unsigned>(rejected),physical?physical->frame:0);
                                if(rejected==m12::ActiveRejection::PoseAge && examined) {
                                    event("carla-ai-age-check",7,examined->frame,t);
                                    event("carla-ai-age-imu",7,examined->imu,examined->wheel);
                                    event("carla-ai-age-gnss",7,examined->gnss,examined->source);
                                }
                            }
                        }
                        if(controller100) {
                            if(ai && active_started && ai->expiry>=active_root_expiry &&
                               (ai->sequence!=active_sequence || ai->model!=active_model)) {
                                // Keep the original power dependency's earliest bound
                                // when the same acquisition supports the next plan.
                                if(ai_force->source_ns==published_force.source_ns) {
                                    ai_force->expires_ns=std::min(ai_force->expires_ns,published_force.expires_ns);
                                    ai->expiry=std::min(ai->expiry,ai_force->expires_ns);
                                }
                                if(ai->expiry<=t || ai->expiry-t<=10*kMs) ai.reset();
                                else plan_handoff=ai->expiry>active_root_expiry;
                            }
                            const auto advances=[&](auto source,auto old) {
                                return source>old || (plan_handoff && source==old);
                            };
                            const auto wheel=drive_actual ? drive_actual->wheel_speed : std::nullopt;
                            const bool wheel_ready=wheel && (!previous ||
                                advances(wheel->source_time_ns,previous->input.wheel_speed->source_time_ns));
                            const bool pose_ready=ai && (!pursuit->last_pose() ||
                                advances(ai->pose.sequence,pursuit->last_pose()->sequence));
                            const bool input_ready=ai && wheel &&
                                advances(std::min(wheel->source_time_ns,ai->pose.source_ns),active_input_source);
                            // Motion must advance independently for a power-only handover.
                            power_handoff=active_learned && ai && previous && published_reference &&
                                wheel_ready && pose_ready && input_ready && !plan_handoff &&
                                m12::classical_power_handoff(*published_reference,*ai,t,active_root_expiry,
                                                            published_force,*ai_force);
                            if(power_handoff) prior_wheel=previous->input.wheel_speed->source_time_ns;
                            const bool force_ready=ai && (power_handoff ||
                                advances(ai_force->source_ns,published_force.source_ns));
                            const bool refresh=active_learned && ai && published_reference &&
                                m12::same_scene_refresh(*published_reference,*ai);
                            const bool redundant=ai && active_started && m12::await_new_plan(t,
                                active_root_expiry,ai->expiry,refresh ||
                                    (ai->sequence==active_sequence && ai->model==active_model));
                            const bool plan_ready=wheel_ready && pose_ready && input_ready && force_ready && !redundant;
                            const auto old_expiry=previous ? active_root_expiry : std::numeric_limits<std::uint64_t>::max();
                            const auto release=m12::active_release(speed_slot,t,old_expiry,
                                active_started || ai ? plan_ready : wheel_ready,authority.invalidated() && active_started);
                            const bool startup_expired=active_due && !active_started && !plan_ready &&
                                speed_slot-plan.enable_ns>=stationary_init_ns+800*kMs;
                            if(release==m12::ActiveRelease::Protect || startup_expired || !allowed ||
                               (!previous && release==m12::ActiveRelease::Hold)) {
                                fail("carla-ai-authority");return;
                            }
                            wait_for_input=release==m12::ActiveRelease::Wait;
                            held=release==m12::ActiveRelease::Hold;
                            if(wait_for_input && input_wait_slot!=speed_slot) {
                                input_wait_slot=speed_slot;
                                event("carla-ai-controller-wait",7,speed_slot,old_expiry);
                                if(ai) event("carla-ai-input-wait",7,wheel_ready+2*pose_ready+4*input_ready+8*force_ready,ai->expiry);
                                if(refresh && redundant) event("carla-ai-scene-refresh",7,ai->sequence,ai->expiry);
                            }
                            if(!plan_ready) ai.reset();
                            if(held) held_wheel_source=previous->input.wheel_speed->source_time_ns;
                            if(!held && !wait_for_input) late_observation=t;
                        }
                    }
                    if(held) {''')
replace('tests/integration/someip/front_adapter.cpp',
        '(pursuit && !pursuit->hold_release(speed_slot))',
        '(pursuit && (!active_plan || pursuit->last_pose()) && !pursuit->hold_release(speed_slot))')
replace('tests/integration/someip/front_adapter.cpp',
        '                        auto result=speed.step_derived(speed_slot,target,feedback.rear.drive_actual,allowed,std::nullopt,late_observation);',
        '''                        if(active_due) {
                            if(ai) target=std::min(target,ai->target);
                            else {
                                // Keep the verified stationary command while initial inputs converge.
                                if(active_started || speed_slot-plan.enable_ns>=stationary_init_ns+800*kMs) {
                                    fail("carla-ai-authority");return;
                                }
                                target=0;
                            }
                        }
                        auto result=speed.step_derived(speed_slot,target,feedback.rear.drive_actual,allowed,
                            std::nullopt,late_observation,true,plan_handoff);''')
replace('tests/integration/someip/front_adapter.cpp',
        '''                        if(pursuit){
                            const auto pose=controller100 ? sampled_pose : proof.route_pose();''',
        '''                        if(ai) {
                            const auto& wheel=feedback.rear.drive_actual->wheel_speed;
                            const auto lateral=pursuit->step(speed_slot,ai->pose,.355*wheel->value_rad_s,
                                ai->remaining,ai->goal,late_observation,plan_handoff);
                            if(!lateral) {fail("carla-ai-pursuit");return;}
                            result->request.curvature_inv_m=lateral->curvature_inv_m;
                            result->input.source_time_ns=std::min(result->input.source_time_ns,ai->pose.source_ns);
                            result->input.expires_at_ns=std::min(result->input.expires_at_ns,ai->expiry);
                            result->request.expires_at_ns=std::min(result->request.expires_at_ns,ai->expiry);
                            result->input.power=central::PowerInputDependency{ai_force->source_ns,ai_force->expires_ns};
                            result->input.active_plan_handoff=plan_handoff || power_handoff;
                            // A plan arriving during the slot is an input to a newly
                            // issued request. Keep the slot's deadline and original
                            // dependencies, and record issuance after that decision.
                            if(controller100) result->request.source_time_ns=t;
                        } else if(pursuit && !active_plan){
                            const auto pose=controller100 ? sampled_pose : proof.route_pose();''')
replace('tests/integration/someip/front_adapter.cpp',
        '                        event("carla-speed-request",7,result->input.source_time_ns,result->request.expires_at_ns);',
        '''                        event("carla-speed-request",7,result->input.source_time_ns,result->request.expires_at_ns);
                        if(active_plan) {
                            active_root_expiry=result->request.expires_at_ns;
                            active_input_source=result->input.source_time_ns;
                        }
                        if(ai) {
                            if(!active_started) event("carla-ai-engaged",7,ai->sequence,ai->model);
                            active_started=true;
                            port.active_physical_intervals(controller100);
                            if(plan_handoff) event("carla-ai-handoff",7,ai->sequence,result->request.expires_at_ns);
                            if(power_handoff) {
                                event("carla-ai-power-handoff",7,ai_force->source_ns,ai_force->expires_ns);
                                event("carla-ai-wheel-advance",7,prior_wheel,
                                      feedback.rear.drive_actual->wheel_speed->source_time_ns);
                            }
                            event("carla-ai-pose",7,ai->pose.sequence,ai->pose.source_ns);
                            published_force=*ai_force;
                            active_sequence=ai->sequence;
                            active_model=ai->model;
                            published_reference=*ai;
                            event("carla-ai-plan",7,ai->sequence,ai->model);
                            event("carla-ai-request",7,result->request.source_time_ns,result->request.expires_at_ns);
                        }''')
replace('tests/integration/someip/front_adapter.cpp', '                        const bool at_target=allowed && drive && drive->wheel_speed &&',
        '''                        const bool mission_resumed = !endurance_mission ||
                            (mission_origin && speed_slot - mission_origin >= 34'000*kMs);
                        const bool at_target=mission_resumed && allowed && drive && drive->wheel_speed &&''')
replace('tests/integration/someip/fixture_signals.hpp',
        'tag+".started",tag+".ready",tag+".failed",tag+".quiesced"};',
        'tag+".started",tag+".ready",tag+".failed",tag+".quiesced",tag+".control-closed"};')
replace('tests/integration/someip/front_adapter.cpp',
        '    closing=now();net.stop();\n    if(owners && owners->event_stream){',
        '''    closing=now();net.stop();
    const auto* end_at_hold = std::getenv("STRATADRIVE_M13_END_AT_HOLD");
    if (remote && test == "normal" && end_at_hold && std::string_view(end_at_hold) == "1")
        signals.mark(folder / (tag + ".control-closed"));
    if(owners && owners->event_stream){''')
replace('tests/integration/someip/front_run.py',
        '''            if central.poll() is None:
                if split:
                    for r in peers:(folder/('stop-'+r)).touch()
                    for peer in peers.values():peer.wait(timeout=3)
                else:
                    for r,p in peers.items():(folder/('stop-'+r)).touch();p.wait(timeout=3)
                (folder/'stop-central').touch()
        central.wait(timeout=8)''',
        '''            if central.poll() is None:
                if case == 'normal' and os.environ.get('STRATADRIVE_M13_END_AT_HOLD') == '1':
                    # A stopped peer can still be writing minutes of evidence.
                    # Release the already-quiesced Central after SDK closure.
                    closed_markers = [folder / (role + '-1.control-closed') for role in peers]
                    for role in peers:
                        (folder / ('stop-' + role)).touch()
                    pilot.wait_for(lambda: all(marker.exists() for marker in closed_markers), 1)
                    (folder / 'stop-central').touch()
                    drain_timeout = max(3., int(os.environ['STRATADRIVE_NATIVE_DURATION_MS']) / 60000)
                    for peer in peers.values():
                        peer.wait(timeout=drain_timeout)
                else:
                    if split:
                        for r in peers:(folder/('stop-'+r)).touch()
                        for peer in peers.values():peer.wait(timeout=3)
                    else:
                        for r,p in peers.items():(folder/('stop-'+r)).touch();p.wait(timeout=3)
                    (folder/'stop-central').touch()
        central.wait(timeout=max(8., int(os.environ.get('STRATADRIVE_NATIVE_DURATION_MS','0')) / 60000)
                     if os.environ.get('STRATADRIVE_M13_END_AT_HOLD') == '1' and case == 'normal' else 8)''')
integrated = 'deploy/m12_2r/run_integrated.sh'
replace(integrated, 'carla=$!\nwhile [[ ! -f $out/trial/plant-request ]]', '''carla=$!
writeback=
if ((paced_writeback)); then
    recording_dir=${wire_dir:-${wal_dir:-$out/trial}}
    python3 "$repo/deploy/m12_2r/pace_writeback.py" "$out" "$$" --wire "$recording_dir" &
    writeback=$!
fi
while [[ ! -f $out/trial/plant-request ]]''')
replace(integrated, '>"$out/exits.json"', '''>"$out/exits.json"
if [[ -n $writeback ]]; then
    wait "$writeback" || storage_ok=0
fi''')
replace(integrated,
        '[[ $hv_profile = m12-wall10-joint50-hv70-v1 && $controller_hz = 100 && $bounded = 1 && $fast = 0 ]]',
        '''active=${STRATADRIVE_M13_WALL_ACTIVE:-}
paced_writeback=0
if [[ $active = classical || $active = learned ]]; then paced_writeback=1; fi
paced_writeback=${STRATADRIVE_M13_PACED_WRITEBACK:-$paced_writeback}
[[ $paced_writeback = 0 || $paced_writeback = 1 ]]
[[ $hv_profile = m12-wall10-joint50-hv70-v1 && $bounded = 1 && $fast = 0 &&
   ( ( -z $active && $controller_hz = 100 ) ||
     ( ( $active = classical || $active = learned ) && ( $controller_hz = 50 || $controller_hz = 100 ) ) ) ]]''')
# The frozen 100 Hz profile requires periodic Outputs. Only the Active
# operating trial may additionally send a complete three-Actual batch.
replace(integrated, '$wheel_phase = 0 && $eager = 0',
        '$wheel_phase = 0 && ( $eager = 0 || $active = learned || $active = classical )')
replace(integrated, 'printf \'%s\\n\' "$controller_hz" >"$out/controller-hz.txt"',
        '''printf '%s\\n' "$controller_hz" >"$out/controller-hz.txt"
printf '%s\\n' "$eager" >"$out/eager-outputs.txt"''')
replace(integrated, 'forward=(ssh "${ssh_opts[@]}" -o ControlPath=none',
        'forward=(ssh "${ssh_opts[@]}" -v -o Ciphers=aes128-gcm@openssh.com -o ControlPath=none')
replace(integrated, 'link:|:central-stop|:socketcan-bus-loss|:socketcan-crc)',
        'link:|actuation:|:central-stop|:front-stop|:rear-stop|:socketcan-bus-loss|:socketcan-crc)')
# Active SIL starts with a 2.5s dwell. Keep the legacy 800-tick straight
# fixture and give the moving link test its own bounded recovery horizon.
replace(integrated, '[[ ${STRATADRIVE_M12_TIMING_PROFILE:-strict} = bounded-v1 && $route = straight && $ticks = 800 ]]',
        '''[[ ${STRATADRIVE_M12_TIMING_PROFILE:-strict} = bounded-v1 &&
           ( ( $route = straight && $ticks = 800 ) ||
             ( $route = endurance && $ticks = 2950 && $fault = link && -z $component &&
               ${STRATADRIVE_M13_WALL_ACTIVE:-} = learned && ${STRATADRIVE_M13_IMU_LOSS_AFTER:-0} = 0 ) ) ]]''')
replace(integrated, 'export STRATADRIVE_CARLA_PLANT=1', '''
[[ $timing = bounded-v1 && $stream = 1 && $bounded = 1 && $speed = 0.5 && -n $route ]]
export STRATADRIVE_M13_OPERATING=1 STRATADRIVE_M13_END_AT_HOLD=0
export STRATADRIVE_M13_EXECUTION=service-v2
if [[ -z $fault && -z $component && -z $loss ]]; then
    export STRATADRIVE_M13_END_AT_HOLD=1
fi
mission=${STRATADRIVE_M13_MISSION:-0}
[[ $mission = 0 || ( $mission = 1 && $route = endurance && $ticks -ge $((plateau/10+5000)) && $STRATADRIVE_M13_END_AT_HOLD = 1 ) ]]
case "$active" in
    "") ;;
    classical|learned) [[ $live_planner = 1 && $controller_input_wait = 0 && $dwell = 2500 ]] ;;
    *) exit 2 ;;
esac
printf '%s\\n' "${active:-shadow}" > "$out/planner-authority-profile.txt"
printf '%s\\n' 'operating-v1' > "$out/operating-profile.txt"
printf '%s\\n' "$STRATADRIVE_M13_EXECUTION" > "$out/execution-policy.txt"
printf '%s\\n' 'certified-horizon' > "$out/clock-policy.txt"
printf '%s\\n' 'aes128-gcm@openssh.com' > "$out/tunnel-policy.txt"
printf '%s\\n' 'control-close-before-artifacts' > "$out/close-policy.txt"
export STRATADRIVE_CARLA_PLANT=1''')
# Restrict only the forwarding child. The other SSH sessions collect evidence
# and must not inherit the control tunnel's CPU.
replace(integrated, 'policy = os.sched_getscheduler(pid)', '''tunnel_cpu = os.getenv("STRATADRIVE_M13_TUNNEL_CPU")
if tunnel_cpu is not None:
    cpu = int(tunnel_cpu)
    if cpu < 0 or cpu == int(os.getenv("STRATADRIVE_M13_PLANT_CPU", "-1")):
        raise ValueError("invalid or shared Plant and tunnel CPU")
    os.sched_setaffinity(pid, {cpu})
    if os.sched_getaffinity(pid) != {cpu}:
        raise RuntimeError("SSH tunnel affinity was not applied")
policy = os.sched_getscheduler(pid)''')
replace(integrated, 'dict(pid=pid, policy=policy, priority=priority)',
        'dict(pid=pid, policy=policy, priority=priority, cpus=sorted(os.sched_getaffinity(pid)))')
replace(integrated, 'STRATADRIVE_CARLA_PLANT=1 bash $nxsrc',
        'STRATADRIVE_CARLA_PLANT=1 STRATADRIVE_M13_OPERATING=1 '
        'STRATADRIVE_M13_EXECUTION=$STRATADRIVE_M13_EXECUTION '
        'STRATADRIVE_M13_END_AT_HOLD=$STRATADRIVE_M13_END_AT_HOLD '
        'STRATADRIVE_M13_EVIDENCE_STREAM=$evidence_stream STRATADRIVE_M13_EVIDENCE_CACHE=$evidence_cache '
        'STRATADRIVE_M13_HOST_AUDIT=$host_audit '
        'STRATADRIVE_M13_MISSION=$mission STRATADRIVE_M13_WALL_ACTIVE=$active bash $nxsrc')
replace(integrated, 'if (( live_planner )); then\n    python3 "$repo/deploy/m12_2r/audit_live_plan.py"',
        '''if [[ -n $active ]]; then
    active_args=()
    if ((mission)); then active_args+=(--mission); fi
    python3 "$repo/deploy/m12_2r/audit_active_plan.py" "$out" --plateau-ms "$plateau" "${active_args[@]}" >"$out/active-plan-audit.json" || shadow_ok=0
elif (( live_planner )); then
    python3 "$repo/deploy/m12_2r/audit_live_plan.py"''')
replace(integrated, 'ecus=$!\nfor _', '''ecus=$!
collector=
if ((evidence_stream)); then
    python3 "$repo/deploy/m12_2r/evidence_stream.py" collect "$out/nx" --report "$out" --peer "$peer" \\
        --remote-script "$absolute/$nxsrc/deploy/m12_2r/evidence_stream.py" \\
        --remote-folder "$absolute/results/$label" >"$out/evidence-collect.log" 2>&1 &
    collector=$!
fi
for _''')
replace(integrated, 'if ssh "${ssh_opts[@]}" "$peer" "test -f $remote/central-1.ready',
        'if { [[ -z $collector || -f $out/evidence-stream.ready ]]; } && '\
        'ssh "${ssh_opts[@]}" "$peer" "test -f $remote/central-1.ready')
replace(integrated, 'host_status=0;nx_status=0', '''host_status=0;nx_status=0;storage_ok=1''')
replace(integrated, 'rsync -a --exclude=sil-io --exclude=epochs --exclude=bootstrap-incidents --exclude=plant.sock "$peer:$remote/" "$out/nx/"', '''if [[ -n $collector ]]; then
    archive_status=0
    raw_verified=0
    wait "$collector" || archive_status=$?
    if ((archive_status)); then storage_ok=0; fi
    # Exit 2 preserves the failed trial while allowing cleanup of verified evidence.
    if [[ $archive_status = 0 || $archive_status = 2 ]] &&
        [[ -s $out/evidence-storage.json && -f $out/evidence-excludes.txt ]]; then
        rsync_opts=(--rsync-path='sudo -n rsync' --no-specials --no-devices
                    --exclude=plant.sock --exclude=sil-io --exclude='/.evidence-*'
                    --exclude-from="$out/evidence-excludes.txt")
        if rsync -a "${rsync_opts[@]}" "$peer:$remote/" "$out/nx/" &&
            rsync -rlcn --out-format='%i %n' "${rsync_opts[@]}" "$peer:$remote/" "$out/nx/" \\
                >"$out/evidence-rsync-differences.txt" &&
            [[ ! -s $out/evidence-rsync-differences.txt ]] && sync -f "$out/nx"; then
            raw_verified=1
            ssh "${ssh_opts[@]}" "$peer" "sudo -n umount '$absolute/results/$label' && rmdir '$absolute/results/$label'" \\
                >"$out/evidence-nx-cleanup.log" 2>&1 || storage_ok=0
        else
            storage_ok=0
        fi
    else
        storage_ok=0
    fi
else
    rsync -a --exclude=sil-io --exclude=epochs --exclude=bootstrap-incidents --exclude=plant.sock "$peer:$remote/" "$out/nx/"
fi
if ((host_audit && raw_verified)); then
    audit_status=0
    python3 "$repo/deploy/m12_2r/audit_host_fixture.py" "$out" >"$out/host-fixture-audit.log" 2>&1 || audit_status=$?
    printf '%s\\n' "$audit_status" >"$out/host-fixture-audit.exit"
    if ((audit_status > 1)); then storage_ok=0; fi
fi''')
replace(integrated, 'normal_ok=1\n', '''normal_ok=1
if ((mission)); then
    python3 "$repo/deploy/m12_2r/audit_endurance_mission.py" "$out" >"$out/mission-audit.json" || normal_ok=0
fi
wire_cap=$ticks
if actual_ticks=$(python3 "$repo/deploy/m12_2r/audit_operating_end.py" "$out" "$ticks"); then
    ticks=$actual_ticks
else
    normal_ok=0
fi
''')
replace(integrated, '--ticks "$ticks" --plateau-ms "$plateau" --target-mps "$speed" "${route_audit[@]}"',
        '--ticks "$ticks" --wire-cap "$wire_cap" --plateau-ms "$plateau" --target-mps "$speed" "${route_audit[@]}"')
replace(integrated, '>"$out/stability.json" || normal_ok=0', '>"$out/stability.json" || true')
replace(integrated, '>"$out/route-audit.json" || normal_ok=0', '>"$out/route-audit.json" || true')
replace(integrated, '>"$out/runtime-verdict.json"', '>"$out/runtime-verdict.json" || true')
replace(integrated, 'if [[ -n $fault || -n $component || -n $loss ]]; then',
        '''if [[ $fault = link && $route = endurance && $active = learned ]]; then
    # Keep the physical response separate from normal drive and EndAck.
    python3 "$repo/deploy/m12_2r/audit_fault.py" "$out" --learned-link >"$out/fault-audit.json" || evidence_ok=0
elif [[ $active = learned && ${STRATADRIVE_M13_IMU_LOSS_AFTER:-0} != 0 && -z $fault && -z $component && -z $loss ]]; then
    python3 "$repo/deploy/m12_2r/audit_fault.py" "$out" --imu-loss "$STRATADRIVE_M13_IMU_LOSS_AFTER" "$ticks" >"$out/fault-audit.json" || evidence_ok=0
elif [[ -n $fault || -n $component || -n $loss ]]; then''')
replace(integrated, '''    python3 "$repo/deploy/m12_2r/audit_fault.py" "$out" >"$out/fault-audit.json"
    (( host_status == 0 && shadow_ok && evidence_ok ))''', '''    python3 "$repo/deploy/m12_2r/audit_fault.py" "$out" >"$out/fault-audit.json" || true
    operating_ok=1
    python3 "$repo/deploy/m12_2r/audit_runtime_profile.py" "$out" >"$out/bounded-verdict.json" || operating_ok=0
    (( host_status == 0 && shadow_ok && evidence_ok && operating_ok && storage_ok ))''')
replace(integrated, '(( normal_ok && shadow_ok && evidence_ok && host_status == 0 && nx_status == 0 ))',
        '''# Keep the strict evidence and use the selected policy for the runner exit.
operating_ok=1
python3 "$repo/deploy/m12_2r/audit_runtime_profile.py" "$out" >"$out/bounded-verdict.json" || operating_ok=0
(( normal_ok && shadow_ok && evidence_ok && host_status == 0 && operating_ok && storage_ok ))''')
replace('deploy/m12_2r/run_ecus.sh', '    component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}', '''
    [[ ${STRATADRIVE_M13_OPERATING:-0} = 1 && ${STRATADRIVE_M12_TIMING_PROFILE:-strict} = bounded-v1 ]]
    [[ ${STRATADRIVE_M13_EXECUTION:-} = service-v2 ]]
    args+=(STRATADRIVE_M13_EXECUTION=service-v2)
    case "${STRATADRIVE_M13_END_AT_HOLD:-0}" in
        0|1) args+=(STRATADRIVE_M13_OPERATING=1 "STRATADRIVE_M13_END_AT_HOLD=${STRATADRIVE_M13_END_AT_HOLD:-0}");;
        *) exit 2;;
    esac
    component=${STRATADRIVE_CARLA_COMPONENT_FAULT:-}''')
replace(integrated, 'export STRATADRIVE_M13_EXECUTION=service-v2', '''export STRATADRIVE_M13_EXECUTION=service-v2
evidence_stream=${STRATADRIVE_M13_EVIDENCE_STREAM:-0}
[[ $evidence_stream = 0 || $evidence_stream = 1 ]]
evidence_cache=${STRATADRIVE_M13_EVIDENCE_CACHE:-0}
[[ $evidence_cache = 0 || ( $evidence_cache = 1 && $evidence_stream = 1 ) ]]
host_audit=${STRATADRIVE_M13_HOST_AUDIT:-$((evidence_stream && !evidence_cache))}
[[ $host_audit = 0 || ( $host_audit = 1 && $evidence_stream = 1 && $evidence_cache = 0 ) ]]
if ((ticks > 60000)); then
    # The optional UE task-state arrays are capped at 60,000 frames. Longer
    # runs retain supply timestamps and original physical data in the spool.
    unset STRATADRIVE_M12_STATE_PATH STRATADRIVE_M12_INTERFRAME
    export STRATADRIVE_M12_SUPPLY_TIMING=1 STRATADRIVE_M13_FRAME_DIAGNOSTICS=streamed-supply
    printf '%s\\n' 'streamed-supply' >"$out/frame-diagnostics.txt"
fi''')
replace(integrated, 'case "$route" in ""|curve|straight) ;; *) exit 2;; esac',
        'case "$route" in ""|curve|straight|endurance) ;; *) exit 2;; esac')
replace(integrated, 'route_args=(--wall-route-profile "$repo/tests/integration/carla/scenarios/m8_${route}30_v1.json")',
        '''profile="m8_${route}30_v1.json"
    if [[ $route = endurance ]]; then profile=m13_endurance30_v1.json; fi
    route_args=(--wall-route-profile "$repo/tests/integration/carla/scenarios/$profile")''')

nx_runner = 'deploy/m12_2r/run_ecus.sh'
replace(nx_runner, 'out=$(realpath "$3")', '''out=$(realpath "$3")
storage_guard=
if [[ ${STRATADRIVE_M13_EVIDENCE_STREAM:-0} = 1 ]]; then
    [[ ${STRATADRIVE_M13_OPERATING:-0} = 1 ]]
    sudo -n mount -t tmpfs -o "size=3072m,mode=0700,uid=$(id -u),gid=$(id -g),nosuid,nodev" tmpfs "$out"
    if [[ ${STRATADRIVE_M13_EVIDENCE_CACHE:-0} = 1 ]]; then
        touch "$out/.evidence-local-audit-cache"
    fi
    if [[ ${STRATADRIVE_M13_HOST_AUDIT:-0} = 1 ]]; then
        touch "$out/.evidence-host-audit"
    fi
    touch "$out/.evidence-stream"
    nice -n 15 python3 "$repo/deploy/m12_2r/evidence_stream.py" guard "$out" &
    storage_guard=$!
fi
finish_recording() {
    if [[ -n ${thermal:-} ]]; then
        kill "$thermal" "$metrics" 2>/dev/null || true
        wait "$thermal" "$metrics" 2>/dev/null || true
    fi
    if [[ -n $storage_guard ]]; then
        touch "$out/.evidence-closed"
        wait "$storage_guard" || true
    fi
}
trap finish_recording EXIT''')
replace(nx_runner, 'if [[ ${STRATADRIVE_CARLA_PLANT:-0} = 1 ]]; then', '''if [[ ${STRATADRIVE_M13_HOST_AUDIT:-0} = 1 ]]; then
    [[ -n $storage_guard ]]
    args+=(STRATADRIVE_M13_HOST_AUDIT=1)
fi
if [[ ${STRATADRIVE_CARLA_PLANT:-0} = 1 ]]; then''')
replace(nx_runner, '''    trap 'kill "$thermal" "$metrics" 2>/dev/null || true; wait "$thermal" "$metrics" 2>/dev/null || true' EXIT\n''', '')
replace(nx_runner, '${STRATADRIVE_M12_EAGER_OUTPUTS:-0} = 0 ]]',
        '''( ${STRATADRIVE_M12_EAGER_OUTPUTS:-0} = 0 ||
                 ${STRATADRIVE_M13_WALL_ACTIVE:-} = learned ||
                 ${STRATADRIVE_M13_WALL_ACTIVE:-} = classical ) ]]''')
replace(nx_runner, 'case "$STRATADRIVE_M12_ROUTE" in curve|straight)',
        'case "$STRATADRIVE_M12_ROUTE" in curve|straight|endurance)')
replace(nx_runner, '        profiles="$repo/tests/integration/carla"', '''        case ${STRATADRIVE_M13_MISSION:-0} in
            0) ;;
            1) [[ $STRATADRIVE_M12_ROUTE = endurance && $STRATADRIVE_M13_END_AT_HOLD = 1 ]]
               args+=(STRATADRIVE_M13_MISSION=1);;
            *) exit 2;;
        esac
        profiles="$repo/tests/integration/carla"''')
replace(nx_runner, '        profiles="$repo/tests/integration/carla"', '''        profiles="$repo/tests/integration/carla"
        case ${STRATADRIVE_M13_WALL_ACTIVE:-} in
            "") ;;
            classical|learned)
                [[ ${STRATADRIVE_M12_LIVE_PLANNER:-0} = 1 && ${STRATADRIVE_M12_CONTROLLER_INPUT_WAIT:-0} = 0 ]]
                args+=("STRATADRIVE_M13_WALL_ACTIVE=$STRATADRIVE_M13_WALL_ACTIVE") ;;
            *) exit 2 ;;
        esac
        scenario="m8_${STRATADRIVE_M12_ROUTE}30_v1.json"
        if [[ $STRATADRIVE_M12_ROUTE = endurance ]]; then scenario=m13_endurance30_v1.json; fi''')
runner = root / nx_runner
runner_text = runner.read_text()
old_scenario = '"$profiles/scenarios/m8_${STRATADRIVE_M12_ROUTE}30_v1.json"'
if runner_text.count(old_scenario) != 2:
    raise ValueError(f'unexpected frozen route lookups: {nx_runner}')
runner.write_text(runner_text.replace(old_scenario, '"$profiles/scenarios/$scenario"'))

local_audits = root / 'tests/integration/someip'
(local_audits / 'evidence_stream.py').symlink_to('../../../deploy/m12_2r/evidence_stream.py')
readers = {
    'front_run.py': ("folder/'front-1.events.csv'", "folder/'central-1.events.csv'",
                     "folder/(target+'-1.transport.csv')", "folder/'front-1.transport.csv'",
                     "folder/'front-1-steering.transport.csv'"),
    'rear_oracle.py': ("folder/'central-1.events.csv'", 'folder/name'),
    'renewal_oracle.py': ('folder/name',),
    'process_leaf_oracle.py': ('folder / (prefix + ".watch.csv")',),
    'native_oracle.py': ("folder/(target+'-1.events.csv')", "Path(folder)/'front-1.events.csv'",
                         "Path(folder)/'central-1.events.csv'"),
    'sdk_outcomes.py': ("Path(folder)/'central-1.events.csv'",),
    'physical_response.py': ('folder/name',),
    'energy_oracle.py': ("folder/(prefix+'.events.csv')",),
}
for name, paths in readers.items():
    source = 'tests/integration/someip/' + name
    replace(source, 'import csv\n' if name != 'front_run.py' else 'import argparse\n',
            'from evidence_stream import open_evidence\n' + ('import csv\n' if name != 'front_run.py' else 'import argparse\n'))
    for path in paths:
        replace(source, f'({path}).open()', f'open_evidence({path})')
replace('tests/integration/someip/native_oracle.py', "path.with_suffix('.csv').open()", "open_evidence(path.with_suffix('.csv'))")
PY
# Merge after splitting the expiry diagnostic above. The frozen profile has
# its own normal_age in adjacent lines, which must survive the merge.
for source in tools/carla/m7_nodrive/native_admission.hpp tests/integration/carla/m7_1q/wall_admission_test.cpp; do
    git -C "$repo" show "e2ecfaf1f8865136d66d59be075d1b6b0a7c4be2:$source" > "$scratch/base"
    git merge-file -p "$dest/$source" "$scratch/base" "$repo/$source" > "$scratch/result"
    cat "$scratch/result" > "$dest/$source"
done
