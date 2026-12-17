"""Independent small observations protect the report's denominator and tail meaning."""
import importlib.util
import copy
import json
from pathlib import Path
import tempfile
import unittest
import sys
import os
import struct

PATH = Path(__file__).resolve().parents[1] / "integration/runtime/check_timing.py"
SPEC = importlib.util.spec_from_file_location("check_timing", PATH)
report = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = report
SPEC.loader.exec_module(report)

def load_helper(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

diagnostics = load_helper('runtime_diagnostics', PATH.parents[3] / 'tools/runtime_diagnostics.py')
rtos = load_helper('check_rtos', PATH.with_name('check_rtos.py'))
rtos_build = load_helper('build_rtos_pilot', PATH.parents[3] / 'tools/build_rtos_pilot.py')


class TimingReportTest(unittest.TestCase):
    @staticmethod
    def write_timer_trace(directory, samples, mode=1, **overrides):
        header=dict(zip(rtos.TIMER_HEADER,[0x5354524154494d31,1,64,512,len(samples),0,0,mode,
                                         10_000_000,1_000_000_000,12,13,os.SCHED_OTHER,0,0,50000]))
        header.update(overrides)
        data=struct.pack('<16Q',*(header[k] for k in rtos.TIMER_HEADER))
        data+=b''.join(struct.pack('<8Q',*(row[k] for k in rtos.TIMER_RECORD)) for row in samples)
        path=directory/'viper-timer-13.bin'
        path.write_bytes(data+bytes((512-len(samples))*64))
        return path

    def test_timer_expirations_remain_misses_even_when_latest_control_is_fast(self):
        samples=[dict(target_ns=1_010_000_000,wake_ns=1_010_001_000,send_begin_ns=1_010_002_000,
                      send_end_ns=1_010_003_000,skipped_periods=0,policy=0,priority=0,cpu=0),
                 dict(target_ns=1_050_000_000,wake_ns=1_050_001_000,send_begin_ns=1_050_002_000,
                      send_end_ns=1_050_003_000,skipped_periods=3,policy=0,priority=0,cpu=0)]
        jobs=[dict(release_ns=r['send_end_ns']+1000,end_ns=r['send_end_ns']+2000) for r in samples]
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary); self.write_timer_trace(directory,samples)
            result=rtos.timer_metrics(directory,jobs,dict(scenario='normal'))
            self.assertEqual((result['verdict'],result['skipped_periods']),('FAIL',3))
            samples[1]['skipped_periods']=0; self.write_timer_trace(directory,samples)
            with self.assertRaisesRegex(AssertionError,'accounting'): rtos.timer_trace(directory/'viper-timer-13.bin')

    def test_relative_timer_targets_cannot_hide_accumulated_nominal_drift(self):
        samples=[]; jobs=[]; target=1_010_000_000
        for _ in range(12):
            samples.append(dict(target_ns=target,wake_ns=target+1_000_000,send_begin_ns=target+1_000_001,
                                send_end_ns=target+1_000_002,skipped_periods=0,policy=0,priority=0,cpu=0))
            jobs.append(dict(release_ns=target+1_000_003,end_ns=target+1_000_004))
            target+=11_000_002
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary); self.write_timer_trace(directory,samples,mode=0)
            result=rtos.timer_metrics(directory,jobs,dict(scenario='normal'))
            self.assertEqual(result['verdict'],'FAIL')
            self.assertGreater(result['timer_to_release_ms']['max'],12)

    def test_nonqueued_timer_signals_and_incomplete_traces_cannot_pass_timing(self):
        samples=[dict(target_ns=1_000_000_000+i*10_000_000,wake_ns=1_000_000_001+i*10_000_000,
                      send_begin_ns=1_000_000_002+i*10_000_000,send_end_ns=1_000_000_003+i*10_000_000,
                      skipped_periods=0,policy=0,priority=0,cpu=0) for i in (1,2,3)]
        jobs=[dict(release_ns=samples[i]['send_end_ns']+1,end_ns=samples[i]['send_end_ns']+2) for i in (0,2)]
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary); self.write_timer_trace(directory,samples)
            healthy=[dict(release_ns=r['send_end_ns']+1,end_ns=r['send_end_ns']+2) for r in samples]
            self.assertEqual(rtos.timer_metrics(directory,healthy,dict(scenario='normal'))['verdict'],'PASS')
            result=rtos.timer_metrics(directory,jobs,dict(scenario='normal'))
            self.assertEqual((result['verdict'],result['coalesced_signals']),('FAIL',1))
            for changes in (dict(overflow=1),dict(error=22),dict(count=513)):
                self.write_timer_trace(directory,samples,**changes)
                with self.assertRaisesRegex(AssertionError,'incomplete'): rtos.timer_trace(directory/'viper-timer-13.bin')
            path=self.write_timer_trace(directory,samples); path.write_bytes(path.read_bytes()[:100])
            with self.assertRaisesRegex(AssertionError,'truncated'): rtos.timer_trace(path)

    @staticmethod
    def scheduling_fixture():
        priorities=list(report.FIFO_PRIORITIES)
        caller=dict(policy=os.SCHED_OTHER,priority=0,tid=123,allowed_cpus=[0,1])
        return dict(enable_ns=1000,threads={name:dict(policy=os.SCHED_FIFO,priority=p,allowed_cpus=[0],observed_cpu=0)
                    for name,p in zip(report.OWNER_NAMES,priorities)},
                    runtime_scheduling=dict(requested_fifo_priorities=priorities,ready_ns=[10]*7,startup_release_ns=20,
                    setup_errors=[0]*7,restore_error=0,caller_before=caller,caller_after=copy.deepcopy(caller)))

    def test_requested_fifo_cannot_silently_fall_back_or_rewrite_its_request(self):
        metadata=self.scheduling_fixture()
        report.validate_scheduling(metadata,list(report.FIFO_PRIORITIES))
        report.validate_placement(metadata,0,list(report.FIFO_PRIORITIES))
        metadata['threads']['rx'].update(policy=os.SCHED_OTHER,priority=0)
        with self.assertRaisesRegex(AssertionError,'no fallback'):
            report.validate_scheduling(metadata,list(report.FIFO_PRIORITIES))
        metadata=self.scheduling_fixture()
        with self.assertRaisesRegex(AssertionError,'request'):
            report.validate_scheduling(metadata,None)

    def test_runtime_release_requires_every_owner_to_be_ready_before_enable(self):
        for change in (dict(ready_ns=[10]*6+[0]),dict(ready_ns=[10]*6+[21]),dict(startup_release_ns=1000),dict(setup_errors=[0]*6+[1])):
            metadata=self.scheduling_fixture(); metadata['runtime_scheduling'].update(change)
            with self.assertRaises(AssertionError): report.validate_scheduling(metadata,list(report.FIFO_PRIORITIES))

    def test_returning_to_caller_must_restore_policy_priority_and_affinity(self):
        for change in (dict(policy=os.SCHED_FIFO,priority=19),dict(allowed_cpus=[0]),dict(tid=999)):
            metadata=self.scheduling_fixture(); metadata['runtime_scheduling']['caller_after'].update(change)
            with self.assertRaisesRegex(AssertionError,'not restored'):
                report.validate_scheduling(metadata,list(report.FIFO_PRIORITIES))

    def test_scheduler_campaign_rotates_every_policy_load_and_trace_condition(self):
        conditions=list(report.placement_conditions(3,report.SCHEDULER_LAYOUTS))
        self.assertEqual(len(conditions),24)
        for layout in report.SCHEDULER_LAYOUTS:
            self.assertEqual(sum(item[0]==layout for item in conditions),6)
            for detailed in (True,False):
                self.assertEqual(sum(item[:2]==(layout,detailed) for item in conditions),3)
        self.assertEqual(report.parse_fifo_priorities('10,10,9,10,18,20,19'),list(report.FIFO_PRIORITIES))
        for value in ('0,10,9,10,18,20,19','100,10,9,10,18,20,19','10,10,9,10,18,20','10,10,9,10,18,20,19,'):
            with self.assertRaises(AssertionError): report.parse_fifo_priorities(value)

    def test_invalid_scheduler_controls_remain_failures_without_pooling_their_trace(self):
        run=dict(layout='fifo-quiet',detailed_trace=True,runtime_contract_verdict='FAIL',verdict='FAIL',label='failed-setup',
                 placement_and_load_verdict='FAIL',observation_scope='retained',directory='/missing/never-read')
        group=report.placement_comparison([run],require_controls=True)['fifo-quiet-full']
        self.assertEqual((group['runs'],group['run_passes']),(1,0))
        self.assertEqual(group['excluded_from_statistics'],['failed-setup'])
        self.assertEqual(group['by_task'],{})

    def test_toolchain_compiler_detection_does_not_require_a_cached_variable(self):
        with tempfile.TemporaryDirectory() as temporary:
            build = Path(temporary)
            (build / 'CMakeCache.txt').write_text('# Compiler set as a normal toolchain variable\n')
            detected = build / 'CMakeFiles/3.22.1/CMakeCXXCompiler.cmake'
            detected.parent.mkdir(parents=True)
            detected.write_text(f'set(CMAKE_CXX_COMPILER "{sys.executable}")\n')
            rtos_build.validate_cached_compiler(build, sys.executable)
            detected.write_text('set(CMAKE_CXX_COMPILER "/different/compiler")\n')
            with self.assertRaisesRegex(RuntimeError, 'compiler differs'):
                rtos_build.validate_cached_compiler(build, sys.executable)

    def test_cross_build_cannot_be_used_as_a_native_runtime_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / 'steering_rtos'
            header = bytearray(20)
            header[:6] = b'\x7fELF\x02\x01'
            header[18:20] = (183).to_bytes(2, 'little')
            executable.write_bytes(header)
            self.assertEqual(rtos_build.elf_architecture(executable), 'aarch64')
            with self.assertRaisesRegex(ValueError, 'cross-build is not a runtime test'):
                rtos_build.validate_runtime_architecture([executable], host='x86_64')
            rtos_build.validate_runtime_architecture([executable], host='aarch64')

    def test_invalid_or_truncated_binary_is_not_architecture_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / 'invalid'
            for content in (b'not an executable', b'\x7fELF\x02\x01', b'\x7fELF\x01\x01' + bytes(14)):
                executable.write_bytes(content)
                with self.assertRaisesRegex(ValueError, 'ELF'):
                    rtos_build.elf_architecture(executable)

    def test_dynamic_preemption_is_not_reported_as_preempt_rt(self):
        configuration = diagnostics.preemption_configuration('CONFIG_PREEMPT_DYNAMIC=y\n# CONFIG_PREEMPT_RT is not set\nCONFIG_SCHED_INFO=y\n')
        self.assertFalse(configuration['preempt_rt'])
        self.assertTrue(configuration['preempt_dynamic'])
        self.assertTrue(configuration['sched_info'])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux scheduling capability probe')
    def test_fifo_capability_probe_preserves_caller_policy_and_priority(self):
        before = os.sched_getscheduler(0), os.sched_getparam(0)
        result = diagnostics.fifo_probe(1)
        self.assertEqual((os.sched_getscheduler(0), os.sched_getparam(0)), before)
        self.assertIn(result['verdict'], ('AVAILABLE', 'BLOCKED'))
        self.assertTrue(result['restored'])
        if result['verdict'] == 'AVAILABLE':
            self.assertEqual((result['observed_policy'], result['observed_priority']), (os.SCHED_FIFO, 1))
        else:
            self.assertIn('errno', result)

    def test_fifo_probe_rejects_an_invalid_request_before_spawning(self):
        for priority in (0, 100):
            with self.assertRaisesRegex(ValueError, 'priority'):
                diagnostics.fifo_probe(priority)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux affinity worker')
    def test_diagnostic_cpu_load_can_start_with_the_spawn_import_protocol(self):
        cpu=min(os.sched_getaffinity(0))
        load=diagnostics.timing.CpuLoad(cpu)
        result=load.finish()
        self.assertEqual(result['exitcode'],0)
        self.assertEqual(result['allowed_cpus'],[cpu])

    def test_schedstat_delta_requires_samples_covering_the_entire_miss(self):
        samples = [dict(begin_ns=10,end_ns=11,cpu_ns=20,queue_ns=30,slices=1,voluntary=1,involuntary=0),
                   dict(begin_ns=20,end_ns=21,cpu_ns=22,queue_ns=35,slices=2,voluntary=2,involuntary=0)]
        result = diagnostics.covering_delta(samples,12,19)
        self.assertEqual(result['coverage'],'complete')
        self.assertEqual(result['delta']['queue_ns'],5)
        self.assertEqual(result['boundary_extra_ns'],4)
        self.assertIn('covering interval',result['attribution'])
        for begin,end in ((9,19),(12,22)):
            self.assertEqual(diagnostics.covering_delta(samples,begin,end)['coverage'],'incomplete')

    def test_zero_schedstat_wait_does_not_assign_a_timer_or_irq_cause(self):
        samples = [dict(begin_ns=n,end_ns=n+1,cpu_ns=20,queue_ns=30,slices=1,voluntary=1,involuntary=0) for n in (10,20)]
        self.assertIn('unproven',diagnostics.covering_delta(samples,12,19)['attribution'])
        samples[1]['queue_ns']=29
        self.assertEqual(diagnostics.covering_delta(samples,12,19)['coverage'],'counter_regressed')

    def test_rtos_actual_preserves_acquisition_and_late_completion_is_not_admitted(self):
        row=dict(job=0,release_ns=100,deadline_ns=5_000_100,start_ns=110,phase_ns=120,end_ns=130,
                 source_ns=105,actual_source_ns=105,reported=1,actual_valid=1,detected_ns=0)
        rtos.validate_jobs([row])
        row['actual_source_ns']=120
        with self.assertRaisesRegex(AssertionError,'retimestamped'):
            rtos.validate_jobs([row])
        row.update(actual_source_ns=105,end_ns=6_000_000,detected_ns=6_000_001)
        with self.assertRaisesRegex(AssertionError,'late'):
            rtos.validate_jobs([row])
        row['reported']=0
        rtos.validate_jobs([row])

    def test_rtos_skipped_release_needs_watchdog_detection_and_no_fabricated_work(self):
        row=dict(job=0,release_ns=100,deadline_ns=5_000_100,start_ns=0,phase_ns=0,end_ns=0,
                 source_ns=0,actual_source_ns=0,reported=0,actual_valid=0,detected_ns=0)
        with self.assertRaisesRegex(AssertionError,'watchdog'):
            rtos.validate_jobs([row])
        row['detected_ns']=5_000_101
        rtos.validate_jobs([row])
        row['source_ns']=1
        with self.assertRaisesRegex(AssertionError,'fabricated'):
            rtos.validate_jobs([row])

    @staticmethod
    def owner_fixture():
        config = dict(first_release_ns=1000, period_ns=10, slots=4, cpu_time_recorded=True)
        rows = [dict(slot=i, release_ns=1000+i*10, wake_target_ns=1000+i*10,
                     sleep_begin_ns=900 if i == 0 else 995+i*10, start_ns=1001+i*10,
                     phase_ns=1002+i*10, end_ns=1004+i*10, ran=1, cpu_begin_ns=10+i*10,
                     cpu_end_ns=11+i*10, injection_begin_ns=0, injection_end_ns=0,
                     expired_outputs=0, expired_feedback=0) for i in range(4)]
        return config, rows

    @staticmethod
    def skip_cycle(rows, index):
        rows[index] = {k: v if k in ("slot", "release_ns", "guarded", "deadline_ns", "detected_ns") else 0 for k, v in rows[index].items()}

    def guarded_fixture(self):
        config, rows = self.owner_fixture()
        config.update(guarded_slots=3, deadline_ns=15)
        for i, row in enumerate(rows):
            row.update(guarded=int(i < 3), deadline_ns=row["release_ns"] + 15 if i < 3 else 0, detected_ns=0)
        return config, rows

    def test_guard_denominator_keeps_skipped_work_and_excludes_the_observation_tail(self):
        config, rows = self.guarded_fixture()
        self.skip_cycle(rows, 1)
        rows[1]["detected_ns"] = 1026
        report.validate_owner_cycles(rows, config)
        guard = report.owner_cycle_metrics([rows], 10)["guarded_deadlines"]
        self.assertEqual((guard["eligible_jobs"], guard["executed_jobs"], guard["missed_jobs"]), (3, 2, 1))

    def test_timely_end_with_late_completion_publication_remains_a_guard_miss(self):
        config, rows = self.guarded_fixture()
        rows[0]["detected_ns"] = 1016
        report.validate_owner_cycles(rows, config)
        self.assertEqual(report.owner_cycle_metrics([rows], 10)["guarded_deadlines"]["missed_jobs"], 1)

    def test_missing_peer_detection_early_detection_and_fabricated_tail_deadlines_are_rejected(self):
        config, original = self.guarded_fixture()
        for mutation in ("skipped", "early", "tail", "late"):
            rows = copy.deepcopy(original)
            if mutation == "skipped":
                self.skip_cycle(rows, 0)
                rows[1]["wake_target_ns"] = 1000; rows[1]["sleep_begin_ns"] = 900
            elif mutation == "early":
                rows[0]["detected_ns"] = 1014
            elif mutation == "tail":
                rows[-1]["deadline_ns"] = 1045
            else:
                rows[0]["end_ns"] = 1016
            with self.assertRaises(AssertionError, msg=mutation):
                report.validate_owner_cycles(rows, config)

    def test_guard_first_fault_is_tied_to_the_peer_and_requires_tail_coverage(self):
        _, rows = self.guarded_fixture()
        peer = copy.deepcopy(rows)
        rows[0]["detected_ns"] = peer[2]["phase_ns"]
        info = dict(monitor=dict(observer="plant_fixture", clock_error=False,
                                 first_fault=dict(job=0, deadline_ns=1015, detected_ns=1022)),
                    plant_fixture=dict(observer="monitor", clock_error=False, first_fault=None))
        # Last guarded deadline is 1035; the observer must reach it.
        rows[-1]["phase_ns"] = peer[-1]["phase_ns"] = 1036
        report.validate_owner_guards(dict(monitor=rows, plant_fixture=peer), dict(owner_guards=info))
        info["monitor"]["observer"] = "monitor"
        with self.assertRaisesRegex(AssertionError, "observer"):
            report.validate_owner_guards(dict(monitor=rows, plant_fixture=peer), dict(owner_guards=info))
        info["monitor"]["observer"] = "plant_fixture"
        peer[-1]["phase_ns"] = 1034
        with self.assertRaisesRegex(AssertionError, "last owner deadline"):
            report.validate_owner_guards(dict(monitor=rows, plant_fixture=peer), dict(owner_guards=info))

    def test_guard_placement_compares_rx_and_monitor_with_fixed_work_and_load_cpus(self):
        for layout in report.GUARD_LAYOUTS:
            owners = report.guard_placement(layout, 2, 4, 6)
            self.assertEqual({owners[n] for n in ("brake", "drive", "bms", "power")}, {4})
            self.assertEqual(owners["plant_fixture"], 2)
            self.assertEqual(owners["rx"], 6 if layout == "rx-separated" else 2)
            self.assertEqual(owners["monitor"], 6 if layout in ("guard-separated", "guard-baseline") else 2)
        topology = {c: dict(physical_package_id=0, core_id=k) for c, k in ((2, 0), (4, 1), (6, 0), (8, 2))}
        self.assertEqual(report.select_guard_cpu([2, 4, 6, 8], topology, 2, 4), 8)
        for allowed, requested in (([2, 4], None), ([2, 4, 6], 4), ([2, 4, 6], 8)):
            with self.assertRaises(AssertionError):
                report.select_guard_cpu(allowed, topology, 2, 4, requested)

    def test_redundant_receive_detection_preserves_early_backup_and_late_primary_records(self):
        primary = dict(last_valid_ns=100, detected_ns=120_000_100, health=2)
        backup = dict(last_valid_ns=100, detected_ns=82_000_100, health=2)
        stream = dict(**backup, observer="plant_fixture", observers=dict(monitor=primary, plant_fixture=backup))
        report.validate_receive_observers([stream], [dict(time_ns=82_000_101, stream_fault_mask=1)],
                                          [dict(time_ns=120_000_100, stream_fault_mask=1)], True)
        self.assertEqual(report.receive_latency(stream), 82)
        stream["observer"] = "monitor"
        with self.assertRaisesRegex(AssertionError, "original observer"):
            report.validate_receive_observers([stream], [], [], False)

    def test_owner_wake_delay_keeps_the_requested_target_when_a_newer_release_is_selected(self):
        config, rows = self.owner_fixture()
        self.skip_cycle(rows, 0)
        rows[1].update(wake_target_ns=1000, sleep_begin_ns=900, start_ns=1012, phase_ns=1013, end_ns=1015)
        report.validate_owner_cycles(rows, config)
        metrics = report.owner_cycle_metrics([rows], 10)
        self.assertEqual(metrics["skipped_slots"], 1)
        self.assertEqual(metrics["skip_locations"]["after_requested_wake"], 1)
        self.assertEqual(metrics["wake_target_to_start_ms"]["max"], .000012)
        self.assertEqual(metrics["latest_release_to_start_ms"]["max"], .000002)

    def test_owner_body_overrun_keeps_skips_and_distinguishes_cpu_work_from_wall_time(self):
        config, rows = self.owner_fixture()
        rows[0]["end_ns"] = 1025
        self.skip_cycle(rows, 1); self.skip_cycle(rows, 2)
        rows[3]["sleep_begin_ns"] = 1026
        report.validate_owner_cycles(rows, config)
        metrics = report.owner_cycle_metrics([rows], 10)
        self.assertEqual((metrics["scheduled_slots"], metrics["executed_cycles"], metrics["skipped_slots"]), (4, 2, 2))
        self.assertEqual(metrics["skip_locations"]["inside_previous_body"], 2)
        self.assertEqual(metrics["body_crossed_next_release"], 1)
        self.assertEqual(metrics["body_elapsed_ms"]["max"], .000024)
        self.assertEqual(metrics["thread_cpu_ms"]["max"], .000001)

    def test_owner_bookkeeping_gap_is_separate_from_body_and_wake_return_delay(self):
        config, rows = self.owner_fixture()
        self.skip_cycle(rows, 1); self.skip_cycle(rows, 2)
        rows[3]["sleep_begin_ns"] = 1029
        report.validate_owner_cycles(rows, config)
        metrics = report.owner_cycle_metrics([rows], 10)
        self.assertEqual(metrics["skip_locations"]["before_requested_wake"], 2)
        self.assertEqual(metrics["body_crossed_next_release"], 0)

    def test_late_sleep_call_is_not_reported_entirely_as_sleep_return_delay(self):
        config, rows = self.owner_fixture()
        self.skip_cycle(rows, 1)
        rows[2].update(wake_target_ns=1010, sleep_begin_ns=1021, start_ns=1023, phase_ns=1024, end_ns=1025)
        rows[3]["sleep_begin_ns"] = 1026
        report.validate_owner_cycles(rows, config)
        metrics = report.owner_cycle_metrics([rows], 10)
        self.assertEqual(metrics["wake_target_to_start_ms"]["max"], .000013)
        self.assertEqual(metrics["sleep_call_lateness_ms"]["max"], .000011)
        self.assertEqual(metrics["sleep_return_delay_ms"]["max"], .000002)

    def test_late_terminal_cycle_does_not_invent_more_scheduled_slots(self):
        config, rows = self.owner_fixture(); config["slots"] = 2; rows = rows[:2]
        rows[0]["end_ns"] = 1015
        rows[1].update(wake_target_ns=1020, sleep_begin_ns=1016, start_ns=1021, phase_ns=1022, end_ns=1024)
        report.validate_owner_cycles(rows, config)
        self.assertEqual(report.owner_cycle_metrics([rows], 10)["scheduled_slots"], 2)

    def test_fabricated_owner_work_cpu_time_old_release_and_incomplete_tail_are_rejected(self):
        config, original = self.owner_fixture()
        for mutation in ("skipped", "cpu", "cpu_regression", "release", "tail"):
            rows = copy.deepcopy(original)
            if mutation == "skipped":
                rows[0]["ran"] = 0
            elif mutation == "cpu":
                rows[0]["cpu_end_ns"] = 100
            elif mutation == "cpu_regression":
                rows[1]["cpu_begin_ns"] = 1; rows[1]["cpu_end_ns"] = 2
            elif mutation == "release":
                rows[0]["start_ns"] = 1011; rows[0]["phase_ns"] = 1012; rows[0]["end_ns"] = 1014
            else:
                self.skip_cycle(rows, 3)
            with self.assertRaises(AssertionError, msg=mutation):
                report.validate_owner_cycles(rows, config)

    def test_minimal_owner_trace_keeps_intervals_but_has_no_cpu_clock_samples(self):
        config, rows = self.owner_fixture(); config["cpu_time_recorded"] = False
        for row in rows:
            row["cpu_begin_ns"] = row["cpu_end_ns"] = 0
        report.validate_owner_cycles(rows, config)
        metrics = report.owner_cycle_metrics([rows], 10)
        self.assertEqual(metrics["body_elapsed_ms"]["samples"], 4)
        self.assertEqual(metrics["thread_cpu_ms"]["samples"], 0)
        rows[0]["cpu_begin_ns"] = 1
        with self.assertRaisesRegex(AssertionError, "minimal"):
            report.validate_owner_cycles(rows, config)

    def test_normal_contract_still_rejects_any_expired_output(self):
        metadata = dict(schema=4, clock="CLOCK_MONOTONIC", aborted=False, trace_drops=0, expired_outputs=1, scenario="normal")
        with self.assertRaisesRegex(AssertionError, "expired output"):
            report.analyze_multirate(Path("unused"), metadata)

    def test_plant_injection_does_not_allow_unrelated_or_unaccounted_expiry_later(self):
        _, rows = self.owner_fixture()
        rows[1].update(injection_begin_ns=1012, injection_end_ns=1013)
        rows[2].update(expired_outputs=2, expired_feedback=1)
        report.validate_plant_overrun_expiry(rows)
        rows[3]["expired_outputs"] = 1
        with self.assertRaisesRegex(AssertionError, "unrelated expiry"):
            report.validate_plant_overrun_expiry(rows)

    def test_rx_correlation_retains_each_miss_and_owner_slots_without_claiming_a_cause(self):
        config, rows = self.owner_fixture()
        rows[0]["end_ns"] = 1025; rows[3]["sleep_begin_ns"] = 1026
        self.skip_cycle(rows, 1); self.skip_cycle(rows, 2)
        rx = [dict(job=0, release_ns=1010, deadline_ns=1018, start_ns=0, end_ns=0, ran=0, detected_ns=1019),
              dict(job=1, release_ns=1020, deadline_ns=1028, start_ns=1021, end_ns=1022, ran=1, detected_ns=1028)]
        result = report.correlate_rx_owners(rx, dict(monitor=rows, plant_fixture=copy.deepcopy(rows)), config)
        self.assertEqual((result["rx_missed_jobs"], result["both_owners_skipped_same_slot"]), (2, 2))
        event = result["events"][0]["owners"]["monitor"]
        self.assertEqual((event["previous_phase_ns"], event["next_phase_ns"], event["phase_gap_ns"]), (1002, 1032, 30))
        self.assertTrue(event["next_phase_at_or_after_rx_deadline"])

    def test_owner_pooling_uses_individual_samples_and_excludes_inter_run_gaps(self):
        _, rows = self.owner_fixture(); second = copy.deepcopy(rows)
        for row in second:
            for key in ("release_ns", "wake_target_ns", "sleep_begin_ns", "start_ns", "phase_ns", "end_ns"):
                row[key] += 10000
        metrics = report.owner_cycle_metrics([rows, second], 10)
        self.assertEqual(metrics["observed_start_interval_ms"]["samples"], 6)
        self.assertEqual(metrics["observed_start_interval_ms"]["max"], .00001)

    def test_guarded_owner_pooling_keeps_misses_and_excludes_run_gaps_and_tail(self):
        config, first = self.guarded_fixture()
        second = copy.deepcopy(first)
        for row in second:
            for key in ("release_ns", "wake_target_ns", "sleep_begin_ns", "start_ns", "phase_ns", "end_ns", "deadline_ns"):
                if row[key]:
                    row[key] += 10000
        self.skip_cycle(second, 1)
        second[1]["detected_ns"] = 11026
        report.validate_owner_cycles(first, config)
        report.validate_owner_cycles(second, dict(config, first_release_ns=11000))
        metrics = report.owner_cycle_metrics([first, second], 10)
        self.assertEqual((metrics["scheduled_slots"], metrics["executed_cycles"]), (8, 7))
        guard = metrics["guarded_deadlines"]
        self.assertEqual((guard["eligible_jobs"], guard["executed_jobs"], guard["skipped_jobs"], guard["missed_jobs"]), (6, 5, 1, 1))
        self.assertEqual(guard["observed_start_interval_ms"]["samples"], 3)
        self.assertEqual(guard["observed_start_interval_ms"]["max"], .00002)
        self.assertEqual(guard["response_time_ms"]["samples"], 5)
        self.assertEqual(guard["response_time_ms"]["max"], .000004)

    def test_bad_owner_trace_does_not_discard_valid_failed_run_job_observations_or_break_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            metadata = dict(schema=4, owner_cycles={}, tasks=[dict(name="rx", jobs=1, first_release_ns=100, period_ns=10, deadline_ns=5)])
            (directory / "rx-jobs.csv").write_text("job,release_ns,deadline_ns,start_ns,end_ns,ran,detected_ns\n0,100,105,101,106,1,105\n")
            (directory / "run.json").write_text(json.dumps(metadata))
            observed = report.observe_jobs(directory)
            self.assertEqual(observed["metrics"]["rx"]["missed_jobs"], 1)
            self.assertIn("owner_observation_error", observed)
            metadata["schema"] = 3
            (directory / "run.json").write_text(json.dumps(metadata))
            self.assertNotIn("owner_observation_error", report.observe_jobs(directory))

    @staticmethod
    def feedback_observations():
        wire=dict(crc_ok=1,source_ns=10,sequence=0,value_valid=1,torque_nm=12.4,
                  speed_valid=1,speed_source_ns=14,capability_valid=1,capability_source_ns=15,
                  input_time_ns=12,payload_hex="01"*64)
        tx=dict(wire,begin_ns=16,end_ns=17,generation_ns=15,deadline_ns=20,job=0,candidate_job=0,replayed=0)
        rx=dict(wire,time_ns=18,accepted_ns=19,usable=1,usable_source_ns=10,usable_torque_nm=12.4)
        job=dict(reported=1,phase_ns=15,report_source_ns=10,value_valid=1,input_source_ns=10,input_torque_nm=12.35)
        return tx,rx,job

    def test_actual_socket_observation_preserves_acquisition_and_separate_generation_time(self):
        tx,rx,job=self.feedback_observations()
        result=report.drive_feedback_metrics([tx],[rx],[job])
        self.assertEqual(result["accepted"],1)
        self.assertEqual(result["source_to_rx_ms"]["max"],.000008)
        self.assertEqual(result["generation_to_tx_ms"]["max"],.000001)
        self.assertEqual(result["tx_to_rx_ms"]["max"],.000002)

    def test_report_generation_cannot_replace_the_actual_torque_acquisition(self):
        tx,rx,job=self.feedback_observations(); tx["source_ns"]=15; job["report_source_ns"]=15
        with self.assertRaisesRegex(AssertionError,"acquisition"):
            report.drive_feedback_metrics([tx],[rx],[job])

    def test_actual_receiver_requires_recorded_transmitted_bytes_and_valid_acceptance(self):
        tx,rx,job=self.feedback_observations(); rx["payload_hex"]="02"*64
        with self.assertRaisesRegex(AssertionError,"socket TX"):
            report.drive_feedback_metrics([tx],[rx],[job])
        rx["payload_hex"]=tx["payload_hex"]; rx["accepted_ns"]=0
        with self.assertRaisesRegex(AssertionError,"no independent"):
            report.drive_feedback_metrics([tx],[rx],[job])

    def test_replayed_actual_stays_in_raw_counts_without_a_new_accepted_sample(self):
        tx,rx,job=self.feedback_observations()
        repeated=dict(tx,begin_ns=100,end_ns=101,replayed=1,candidate_job=1)
        rejected=dict(rx,time_ns=102,accepted_ns=0,usable=0)
        result=report.drive_feedback_metrics([tx,repeated],[rx,rejected],[job])
        self.assertEqual((result["sent"],result["received"],result["accepted"]),(2,2,1))

    def test_actual_csv_keeps_uint64_nanoseconds_and_exact_payload_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"actual.csv"; p.write_text("source_ns,torque_nm,payload_hex\n9007199254740993,12.4,"+"00"*64+"\n")
            row=report.multirate_rows(p)[0]
            self.assertEqual(row["source_ns"],9007199254740993)
            self.assertEqual(row["payload_hex"],"00"*64)

    def test_skipped_and_late_jobs_are_not_dropped_from_miss_rate(self):
        rows = [dict(release_ns=100, deadline_ns=105, start_ns=101, end_ns=104, ran=1, detected_ns=0),
                dict(release_ns=110, deadline_ns=115, start_ns=111, end_ns=116, ran=1, detected_ns=116),
                dict(release_ns=120, deadline_ns=125, start_ns=0, end_ns=0, ran=0, detected_ns=125)]
        result = report.job_metrics(rows)
        self.assertEqual(result["eligible_jobs"], 3)
        self.assertEqual(result["executed_jobs"], 2)
        self.assertEqual(result["missed_jobs"], 2)
        self.assertEqual(result["miss_rate"], 2 / 3)
        self.assertEqual(result["job_elapsed_ms"]["samples"], 2)
        self.assertAlmostEqual(result["job_elapsed_ms"]["mean"], .000004)

    def test_monitor_miss_survives_worker_end_timestamp_before_progress_publish(self):
        row = dict(release_ns=100, deadline_ns=105, start_ns=101, end_ns=104, ran=1, detected_ns=105)
        self.assertEqual(report.job_metrics([row])["missed_jobs"], 1)

    def test_nearest_rank_uses_individual_samples_with_a_rare_tail(self):
        result = report.distribution([1] * 99 + [100])
        self.assertEqual((result["p95"], result["p99"], result["max"]), (1, 1, 100))
        self.assertEqual(report.distribution([])["mean"], None)

    def test_invalid_intervals_and_fabricated_skipped_duration_are_rejected(self):
        row = dict(release_ns=100, deadline_ns=105, start_ns=102, end_ns=101, ran=1, detected_ns=0)
        with self.assertRaisesRegex(AssertionError, "interval"):
            report.job_metrics([row])
        row.update(ran=0, end_ns=103)
        with self.assertRaisesRegex(AssertionError, "fabricated"):
            report.job_metrics([row])

    def test_unavailable_generation_time_is_not_a_new_sensor_acquisition(self):
        row = dict(feedback_publish_ns=108, feedback_source_ns=105, input_source_ns=100,
                   feedback_valid=0, job_time_ns=105, deadline_ns=110, fault=1,
                   feedback_failsafe=1, command_rx_ns=0)
        report.validate_feedback(row)
        row["feedback_valid"] = 1
        with self.assertRaisesRegex(AssertionError, "fabricated"):
            report.validate_feedback(row)
        row["feedback_source_ns"] = row["input_source_ns"]
        report.validate_feedback(row)

    def test_loss_latency_keeps_original_valid_rx_and_both_budget_boundaries(self):
        stream = dict(health=2, last_valid_ns=1_000_000_000, detected_ns=1_080_000_000)
        self.assertEqual(report.receive_latency(stream), 80)
        stream["detected_ns"] = 1_100_000_000
        self.assertEqual(report.receive_latency(stream), 100)

    def test_raw_packet_time_cannot_disguise_a_late_valid_loss_detection(self):
        stream = dict(health=2, last_valid_ns=1_000_000_000, detected_ns=1_100_000_001)
        with self.assertRaisesRegex(AssertionError, "budget"):
            report.receive_latency(stream)
        stream["detected_ns"] = 1_079_999_999
        with self.assertRaisesRegex(AssertionError, "budget"):
            report.receive_latency(stream)

    def test_missing_original_reference_and_clock_fault_are_not_pass_results(self):
        for stream in [dict(health=2, last_valid_ns=0, detected_ns=1_100_000_000),
                       dict(health=3, last_valid_ns=1_000_000_000, detected_ns=1_100_000_000)]:
            with self.assertRaises(AssertionError):
                report.receive_latency(stream)
        self.assertIsNone(report.receive_latency(dict(health=1, last_valid_ns=1_000_000_000, detected_ns=0)))

    def test_cpu_selection_prefers_a_different_physical_core_and_respects_allowed_mask(self):
        topology = {0: dict(physical_package_id="0", core_id="0"),
                    1: dict(physical_package_id="0", core_id="0"),
                    2: dict(physical_package_id="0", core_id="1")}
        self.assertEqual(report.select_cpus([0, 1, 2], topology), (0, 2))
        self.assertEqual(report.select_cpus([0, 1, 2], topology, 2, 0), (2, 0))
        self.assertEqual(report.select_cpus([3, 7], {}), (3, 7))

    def test_impossible_or_outside_cpu_placement_is_rejected(self):
        for allowed, runtime, load in [([0], None, None), ([0, 1], 2, None), ([0, 1], 0, 0), ([0, 1], 0, 2)]:
            with self.assertRaises(AssertionError):
                report.select_cpus(allowed, {}, runtime, load)

    def test_layout_order_rotates_and_every_trace_condition_keeps_all_repetitions(self):
        conditions = list(report.placement_conditions(3))
        self.assertEqual(len(conditions), 18)
        self.assertEqual([conditions[i][0] for i in (0, 6, 12)], ["baseline", "shared", "separate"])
        self.assertEqual([conditions[i][1] for i in (0, 6, 12)], [True, False, True])
        for layout in ("baseline", "shared", "separate"):
            for detailed in (True, False):
                self.assertEqual(sum(a == layout and b == detailed for a, b, _ in conditions), 3)

    def test_pooling_retains_misses_and_excludes_only_the_gap_between_independent_runs(self):
        def row(t, ran=1):
            return dict(release_ns=t, deadline_ns=t+5, start_ns=t+1 if ran else 0,
                        end_ns=t+2 if ran else 0, ran=ran, detected_ns=0 if ran else t+5)
        result = report.pooled_job_metrics([[row(100), row(110), row(120, 0)], [row(10000), row(10010)]])
        self.assertEqual((result["eligible_jobs"], result["executed_jobs"], result["missed_jobs"]), (5, 4, 1))
        self.assertEqual(result["observed_start_interval_ms"]["samples"], 2)
        self.assertEqual(result["observed_start_interval_ms"]["max"], .00001)

    def test_load_cpu_bounds_keep_partial_boundary_cycles_without_inventing_cpu_time(self):
        load = dict(exitcode=0, hard_limit_reached=False, allowed_cpus=[1], policy=0, first_release_ns=100,
                    period_ns=10, busy_window_ns=7, stopped_ns=130, wall_begin_ns=90, total_cpu_ns=20,
                    rows=[dict(release_ns=t, start_ns=t, end_ns=t+7, cpu_ns=6, ran=1) for t in (100, 110, 120)])
        result = report.validate_load(load, 1, 105, 125)
        self.assertEqual(result["requested_busy_fraction"], .7)
        self.assertEqual(result["measurement_busy_cpu_fraction_lower"], .3)
        self.assertEqual(result["measurement_busy_cpu_fraction_upper"], .9)
        self.assertEqual(result["worker_loop_cpu_fraction"], .5)
        self.assertEqual(result["cycles"], 3)

    def test_load_without_window_coverage_or_correct_affinity_cannot_validate(self):
        base = dict(exitcode=0, hard_limit_reached=False, allowed_cpus=[1], policy=0,
                    first_release_ns=110, period_ns=10, busy_window_ns=7, stopped_ns=130, rows=[])
        with self.assertRaisesRegex(AssertionError, "span"):
            report.validate_load(base, 1, 100, 125)
        with self.assertRaisesRegex(AssertionError, "placement"):
            report.validate_load(base, 0, 115, 125)

    def test_every_owner_must_confirm_its_mask_and_scheduler(self):
        threads = {name: dict(allowed_cpus=[3], observed_cpu=3, policy=0, priority=0)
                   for name in ("brake", "drive", "bms", "power", "rx", "monitor", "plant_fixture")}
        report.validate_placement(dict(threads=threads), 3)
        threads["monitor"]["allowed_cpus"] = [3, 4]
        with self.assertRaisesRegex(AssertionError, "placement"):
            report.validate_placement(dict(threads=threads), 3)

    def test_owner_layouts_move_only_the_declared_owners_and_keep_load_cpu_fixed(self):
        colocated = report.owner_placement("colocated", 3, 7)
        rx = report.owner_placement("rx-isolated", 3, 7)
        io = report.owner_placement("io-isolated", 3, 7)
        self.assertEqual(set(colocated.values()), {7})
        self.assertEqual({n for n in rx if rx[n] != colocated[n]}, {"rx"})
        self.assertEqual({n for n in io if io[n] != colocated[n]}, {"rx", "monitor", "plant_fixture"})
        self.assertEqual(io, report.owner_placement("io-baseline", 3, 7))

    def test_wrong_owner_can_not_be_hidden_by_the_correct_set_of_used_cpus(self):
        owners = report.owner_placement("io-isolated", 3, 7)
        threads = {name: dict(allowed_cpus=[cpu], observed_cpu=cpu, policy=0, priority=0) for name, cpu in owners.items()}
        metadata = dict(threads=threads, requested_owner_cpus=[owners[n] for n in report.OWNER_NAMES])
        report.validate_placement(metadata, owners)
        threads["drive"], threads["rx"] = threads["rx"], threads["drive"]
        with self.assertRaisesRegex(AssertionError, "placement"):
            report.validate_placement(metadata, owners)

    def test_fixed_owner_map_needs_seven_decimal_ids_without_missing_or_extra_fields(self):
        self.assertEqual(report.parse_owner_cpus("7,7,7,7,3,3,3"), report.owner_placement("io-isolated", 3, 7))
        for invalid in ("", "0,0", "0,0,0,0,0,0,0,0", "0,0,0,0,0,0,", "0,0,0,0,0,0,-1", "0,0,0,0,0,0, 1"):
            with self.assertRaises(AssertionError):
                report.parse_owner_cpus(invalid)

    def test_four_owner_layouts_keep_repetitions_and_rotate_without_dropping_a_layout(self):
        conditions = list(report.placement_conditions(4, report.OWNER_LAYOUTS))
        self.assertEqual(len(conditions), 32)
        self.assertEqual([conditions[i][0] for i in (0, 8, 16, 24)], list(report.OWNER_LAYOUTS))
        for layout in report.OWNER_LAYOUTS:
            for detailed in (True, False):
                self.assertEqual(sum(a == layout and b == detailed for a, b, _ in conditions), 4)

    def test_failed_contract_observations_remain_in_trace_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name in ("brake", "drive", "bms", "power", "rx"):
                (directory / (name + "-jobs.csv")).write_text("start_ns,end_ns,ran\n100,120,1\n0,0,0\n")
            failed = dict(label="shared-full-1", directory=tmp, verdict="FAIL", observation_scope="validated job intervals",
                          metadata=dict(scenario="normal", detailed_trace=True))
            compared = report.trace_comparison([failed], "multirate")["by_task"]["drive"]
            self.assertEqual(compared["full_ms"]["samples"], 1)
            self.assertEqual(compared["full_runs"], ["shared-full-1"])
            self.assertEqual(compared["full_excluded_runs"], [])

    def test_owner_cycle_metrics_rejects_missing_terminal_slot_without_index_error(self):
        _, rows = self.owner_fixture()
        self.skip_cycle(rows, 3)
        with self.assertRaisesRegex(AssertionError, "monitoring tail"):
            report.owner_cycle_metrics([rows], 10)

    def _multirate_fixture(self, directory, scenario="normal"):
        t0 = 1_000_000_000
        periods = {"brake": 10_000_000, "drive": 10_000_000, "bms": 20_000_000, "power": 10_000_000, "rx": 2_000_000}
        tasks = [dict(name=n, jobs=2, first_release_ns=t0, period_ns=p, deadline_ns=min(p, 5_000_000))
                 for n, p in periods.items()]
        for t in tasks:
            name, period, dline = t["name"], t["period_ns"], t["deadline_ns"]
            rows = []
            for i in range(2):
                rel = t0 + i * period
                row = dict(job=i, release_ns=rel, deadline_ns=rel + dline,
                           start_ns=rel + 100_000, phase_ns=rel + 200_000, end_ns=rel + 400_000,
                           ecu_elapsed_ns=100_000, ran=1, detected_ns=0, input_source_ns=rel + 200_000,
                           report_source_ns=rel + 200_000, value_valid=1, reported=1, raw_frames=1,
                           fault=0, active=1, selected=100.0, state=2 if name == "bms" else 7,
                           inhibit=0 if (scenario == "normal" or i == 0) else 1,
                           injection_begin_ns=0, injection_end_ns=0, input_torque_nm=10.0)
                rows.append(row)
            header = list(rows[0])
            (directory / f"{name}-jobs.csv").write_text(
                ",".join(header) + "\n" + "\n".join(",".join(str(r[k]) for k in header) for r in rows) + "\n")
        streams = [dict(name=n, health=2 if scenario == "rx-corrupt" else 1,
                        last_valid_ns=t0, detected_ns=t0 + 90_000_000 if scenario == "rx-corrupt" else 0)
                   for n in ("brake", "drive", "limits", "permission", "request", "drive_actual")]
        (directory / "physical.csv").write_text(
            "time_ns,brake_source_ns,torque_source_ns,physics_begin_ns,physics_end_ns,balance_j,torque_nm,pressure_pa,independent_floor,positive,negative\n"
            f"{t0},{t0},{t0},{t0+10},{t0+20},0.0,250.0,1300000.0,0,1,1\n"
            f"{t0+10_000_000},{t0+10_000_000},{t0+10_000_000},{t0+10_000_010},{t0+10_000_020},0.0,250.0,1300000.0,0,1,1\n")
        (directory / "monitor.csv").write_text(f"time_ns,stream_fault_mask\n{t0},0\n")
        (directory / "can-rx.csv").write_text(
            "time_ns,stream,crc_ok,kernel_drops\n"
            + "\n".join(f"{t0+i},{i},1,0" for i in range(6)) + "\n"
            + (f"{t0+95_000_000},0,0,0\n" if scenario == "rx-corrupt" else ""))
        (directory / "actual-tx.csv").write_text("")
        (directory / "actual-rx.csv").write_text("")
        return dict(schema=2, clock="CLOCK_MONOTONIC", aborted=False, monitor_clock_error=False,
                    trace_drops=0, expired_outputs=0, rx_budget=8, detailed_trace=True,
                    enable_ns=t0, monitor_ended_ns=t0 + 200_000_000, scenario=scenario,
                    tasks=tasks, streams=streams, floor_applied_ns=0, zero_applied_ns=0,
                    final_physical=dict(soc=0.4, balance_j=0.0, pressure_pa=1300000.0, torque_nm=250.0))

    def test_multirate_rejects_nan_energy_balance_and_early_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            metadata = self._multirate_fixture(directory, "normal")
            self.assertEqual(report.analyze_multirate(directory, metadata)["verdict"], "PASS")
            phys = (directory / "physical.csv").read_text().splitlines()
            phys[-1] = phys[-1].replace(",0.0,250.0,", ",nan,250.0,")
            (directory / "physical.csv").write_text("\n".join(phys) + "\n")
            with self.assertRaisesRegex(AssertionError, "energy conservation"):
                report.analyze_multirate(directory, metadata)

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            metadata = self._multirate_fixture(directory, "normal")
            rows = (directory / "brake-jobs.csv").read_text().splitlines()
            cols = rows[0].split(",")
            vals = rows[1].split(",")
            vals[cols.index("detected_ns")] = str(int(vals[cols.index("deadline_ns")]) - 1)
            rows[1] = ",".join(vals)
            (directory / "brake-jobs.csv").write_text("\n".join(rows) + "\n")
            with self.assertRaisesRegex(AssertionError, "early deadline"):
                report.analyze_multirate(directory, metadata)

    def test_multirate_rx_corrupt_requires_independent_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            metadata = self._multirate_fixture(directory, "rx-corrupt")
            with self.assertRaisesRegex(AssertionError, "independent protection"):
                report.analyze_multirate(directory, metadata)


if __name__ == "__main__":
    unittest.main()
