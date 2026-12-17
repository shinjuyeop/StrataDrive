# Core unit/logical/runtime categories retain their original test names.
include(GoogleTest)
include(${CMAKE_CURRENT_LIST_DIR}/TestCategories.cmake)
function(stratadrive_unit_test target)
    cmake_parse_arguments(TEST "" "" "SOURCES;LIBRARIES" ${ARGN})
    if(TEST_UNPARSED_ARGUMENTS OR NOT TEST_SOURCES OR NOT TEST_LIBRARIES)
        message(FATAL_ERROR "Invalid test declaration: ${target}")
    endif()
    add_executable(${target} ${TEST_SOURCES})
    target_link_libraries(${target} PRIVATE ${TEST_LIBRARIES} GTest::gtest_main)
    stratadrive_quality(${target})
    stratadrive_discover_tests(${target})
endfunction()

# 현재 Host에 설치된 버전 사용. 자동 다운로드/설치하지 않는다.
find_package(GTest 1.11.0 EXACT CONFIG REQUIRED)
stratadrive_unit_test(localization_test
    SOURCES tests/unit/localization_test.cpp
    LIBRARIES localization)
stratadrive_unit_test(metric_world_model_test
    SOURCES tests/unit/metric_world_model_test.cpp
    LIBRARIES metric_world_model)
stratadrive_unit_test(perception_receiver_test
    SOURCES tests/unit/perception_receiver_test.cpp
    LIBRARIES perception_receiver)
stratadrive_unit_test(perception_2k_receiver_test
    SOURCES tests/unit/perception_2k_receiver_test.cpp
    LIBRARIES perception_2k_receiver)
stratadrive_unit_test(perception_2k_control_sil_test
    SOURCES tests/unit/perception_2k_control_sil_test.cpp
    LIBRARIES perception_2k_receiver m4_async_runtime)
if(TARGET perception_2k_ipc)
    add_executable(perception_2k_ipc_probe tests/integration/perception/perception_2k_ipc_probe.cpp)
    target_link_libraries(perception_2k_ipc_probe PRIVATE perception_2k_ipc)
    stratadrive_quality(perception_2k_ipc_probe)
    stratadrive_unit_test(perception_2k_ipc_test
        SOURCES tests/unit/perception_2k_ipc_test.cpp
        LIBRARIES perception_2k_ipc)
endif()
stratadrive_unit_test(diagnostics_test
    SOURCES tests/unit/diagnostics_test.cpp
    LIBRARIES diagnostics Threads::Threads)
stratadrive_unit_test(owner_schedule_test
    SOURCES tests/unit/owner_schedule_test.cpp
    LIBRARIES Threads::Threads)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    stratadrive_unit_test(native_execution_watch_test
        SOURCES tests/unit/native_execution_watch_test.cpp
        LIBRARIES m4_async_runtime)
endif()
stratadrive_unit_test(diagnostic_binding_test
    SOURCES tests/unit/diagnostic_binding_test.cpp
    LIBRARIES diagnostics_wire)
if(TARGET diagnostics_journal)
    stratadrive_unit_test(epoch_recorder_test
        SOURCES tests/unit/epoch_recorder_test.cpp
        LIBRARIES epoch_recorder)
    target_link_options(epoch_recorder_test PRIVATE -Wl,--wrap=fsync -Wl,--wrap=renameat)
    stratadrive_unit_test(bootstrap_journal_test
        SOURCES tests/unit/bootstrap_journal_test.cpp
        LIBRARIES bootstrap_journal epoch_store diagnostics_journal)
    stratadrive_unit_test(plant_io_test
        SOURCES tests/unit/plant_io_test.cpp
        LIBRARIES m4_async_runtime)
    stratadrive_unit_test(monotonic_condition_test
        SOURCES tests/unit/monotonic_condition_test.cpp
        LIBRARIES Threads::Threads)
    stratadrive_unit_test(concurrent_trace_buffer_test
        SOURCES tests/unit/concurrent_trace_buffer_test.cpp
        LIBRARIES Threads::Threads)
    stratadrive_unit_test(fixture_signals_test
        SOURCES tests/unit/fixture_signals_test.cpp
        LIBRARIES Threads::Threads)
    stratadrive_unit_test(remote_diagnostics_context_test
        SOURCES tests/unit/remote_diagnostics_context_test.cpp tests/unit/continuity_review_test.cpp tests/unit/continuity_service_test.cpp
        LIBRARIES continuity_review startup_diagnostics run_lease_issuer drive_receiver brake_receiver)
    stratadrive_unit_test(diagnostics_delivery_test
        SOURCES tests/unit/diagnostics_delivery_test.cpp tests/unit/epoch_merged_collector_test.cpp tests/unit/epoch_local_spool_test.cpp
        LIBRARIES diagnostics_delivery)
    stratadrive_unit_test(diagnostics_delivery_process_test
        SOURCES tests/unit/diagnostics_delivery_process_test.cpp tests/unit/continuity_review_process_test.cpp tests/unit/continuity_service_process_test.cpp
        LIBRARIES continuity_review startup_diagnostics run_lease_issuer drive_receiver brake_receiver)
    target_compile_definitions(diagnostics_delivery_process_test PRIVATE STRATADRIVE_SOURCE_DIR="${PROJECT_SOURCE_DIR}")
    stratadrive_unit_test(diagnostics_journal_test
        SOURCES tests/unit/diagnostics_journal_test.cpp
        LIBRARIES diagnostics_journal)
    stratadrive_unit_test(diagnostics_io_failure_test
        SOURCES tests/unit/diagnostics_io_failure_test.cpp
        LIBRARIES diagnostics_journal)
    target_link_options(diagnostics_io_failure_test PRIVATE
        -Wl,--wrap=write -Wl,--wrap=fsync -Wl,--wrap=renameat)
endif()
stratadrive_unit_test(speed_pi_test
    SOURCES tests/unit/speed_pi_test.cpp
    LIBRARIES speed_pi)
stratadrive_unit_test(speed_supervisor_test
    SOURCES tests/unit/speed_supervisor_test.cpp
    LIBRARIES speed_supervisor control_allocation available_force_estimator)
stratadrive_unit_test(speed_request_test
    SOURCES tests/unit/speed_request_test.cpp
    LIBRARIES control_diagnostics)
if(STRATADRIVE_LONGITUDINAL_EQUIVALENCE)
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    add_executable(speed_loop_run tests/integration/longitudinal/speed_loop_run.cpp)
    target_link_libraries(speed_loop_run PRIVATE m4_async_runtime)
    stratadrive_quality(speed_loop_run)
    add_test(NAME speed_loop_integration
        COMMAND ${Python3_EXECUTABLE} ${PROJECT_SOURCE_DIR}/tests/integration/longitudinal/check_speed_loop.py
            --runner $<TARGET_FILE:speed_loop_run>
            --output-root ${CMAKE_CURRENT_BINARY_DIR}/speed-loop)
    set_tests_properties(speed_loop_integration PROPERTIES LABELS "integration.logical" TIMEOUT 360)
    add_executable(speed_pi_replay tests/integration/longitudinal/speed_pi_replay.cpp)
    target_link_libraries(speed_pi_replay PRIVATE speed_pi)
    stratadrive_quality(speed_pi_replay)
    add_test(NAME speed_pi_equivalence
        COMMAND ${Python3_EXECUTABLE} ${PROJECT_SOURCE_DIR}/tests/integration/longitudinal/check_equivalence.py
            --replay $<TARGET_FILE:speed_pi_replay>
            --output-root ${CMAKE_CURRENT_BINARY_DIR}/longitudinal-equivalence)
    set_tests_properties(speed_pi_equivalence PROPERTIES LABELS "integration.logical" TIMEOUT 60)
    add_test(NAME speed_pi_propulsion_equivalence
        COMMAND ${Python3_EXECUTABLE} ${PROJECT_SOURCE_DIR}/tests/integration/longitudinal/check_propulsion_pi.py
            $<TARGET_FILE:speed_pi_replay>
            --output-root ${CMAKE_CURRENT_BINARY_DIR}/propulsion-equivalence)
    set_tests_properties(speed_pi_propulsion_equivalence PROPERTIES LABELS "integration.logical" TIMEOUT 60)
    add_test(NAME speed_pi_braking_equivalence
        COMMAND ${Python3_EXECUTABLE} ${PROJECT_SOURCE_DIR}/tests/integration/longitudinal/check_braking_pi.py
            $<TARGET_FILE:speed_pi_replay>
            --output-root ${CMAKE_CURRENT_BINARY_DIR}/braking-equivalence)
    set_tests_properties(speed_pi_braking_equivalence PROPERTIES LABELS "integration.logical" TIMEOUT 60)
endif()
add_executable(steering_angle_codec_test tests/unit/steering_angle_codec_test.cpp)
target_link_libraries(steering_angle_codec_test PRIVATE steering_angle_codec GTest::gtest_main)
stratadrive_quality(steering_angle_codec_test)
stratadrive_unit_test(m6_physical_response_test
    SOURCES tests/unit/m6_physical_response_test.cpp
    LIBRARIES m4_async_runtime)
stratadrive_unit_test(vehicle_energy_test
    SOURCES tests/unit/vehicle_energy_test.cpp
    LIBRARIES vehicle_ev_model)
stratadrive_unit_test(simple_vehicle_test
    SOURCES tests/unit/simple_vehicle_test.cpp
    LIBRARIES simple_vehicle torque_response brake_pressure_response)
stratadrive_unit_test(remote_leaf_test
    SOURCES tests/unit/remote_leaf_test.cpp tests/unit/remote_zone_integration_test.cpp
    LIBRARIES remote_leaf_endpoint)
stratadrive_unit_test(remote_contract_test
    SOURCES tests/unit/remote_contract_test.cpp
    LIBRARIES run_lease_issuer command_admission)
add_library(owner_contract_boundary OBJECT tests/unit/owner_contract_boundary.cpp)
target_link_libraries(owner_contract_boundary PRIVATE owner_messages session_reset)
stratadrive_quality(owner_contract_boundary)
stratadrive_unit_test(normal_drive_readiness_test
    SOURCES tests/unit/normal_drive_readiness_test.cpp
    LIBRARIES normal_drive_readiness)
stratadrive_unit_test(vehicle_management_test
    SOURCES tests/unit/vehicle_management_test.cpp
    LIBRARIES vehicle_management power_controller power_model)
stratadrive_unit_test(normal_stop_test
    SOURCES tests/unit/normal_stop_test.cpp
    LIBRARIES control_diagnostics)
stratadrive_unit_test(control_allocation_test
    SOURCES tests/unit/control_allocation_test.cpp
    LIBRARIES control_allocation speed_request command_admission torque_response brake_pressure_response steering_receiver brake_receiver drive_receiver)
stratadrive_unit_test(command_admission_test
    SOURCES tests/unit/command_admission_test.cpp
    LIBRARIES command_admission)
stratadrive_unit_test(command_gateway_test
    SOURCES tests/unit/command_gateway_test.cpp
    LIBRARIES command_gateway zone_leaf_protection front_startup_control steering_response brake_pressure_response torque_response)
stratadrive_unit_test(rear_power_gateway_test
    SOURCES tests/unit/rear_power_gateway_test.cpp
    LIBRARIES rear_power_gateway rear_power_control front_startup_control normal_stop_control vehicle_session_init zone_feedback_monitor power_model torque_response steering_response brake_pressure_response)
stratadrive_unit_test(vehicle_coordinator_test
    SOURCES tests/unit/vehicle_coordinator_test.cpp
    LIBRARIES control_diagnostics)
if(TARGET diagnostics_journal)
    stratadrive_unit_test(control_diagnostics_sil_test
        SOURCES tests/unit/control_diagnostics_sil_test.cpp
        LIBRARIES diagnostics_journal m4_async_runtime)
    stratadrive_unit_test(control_recovery_sil_test
        SOURCES tests/unit/control_recovery_sil_test.cpp tests/unit/supervised_recovery_sil_test.cpp
        LIBRARIES diagnostics_journal m4_async_runtime)
    stratadrive_unit_test(owner_diagnostics_test
        SOURCES tests/unit/owner_diagnostics_test.cpp
        LIBRARIES owner_diagnostics)
    stratadrive_unit_test(native_diagnostics_test
        SOURCES tests/unit/native_diagnostics_test.cpp
        LIBRARIES native_diagnostics power_model)
    target_include_directories(native_diagnostics_test PRIVATE simulation/runtime)
    stratadrive_unit_test(startup_diagnostics_test
        SOURCES tests/unit/startup_diagnostics_test.cpp
        LIBRARIES startup_diagnostics)
    stratadrive_unit_test(startup_diagnostics_sil_test
        SOURCES tests/unit/startup_diagnostics_sil_test.cpp
        LIBRARIES diagnostics_journal m4_async_runtime)
    stratadrive_unit_test(native_diagnostics_sil_test
        SOURCES tests/unit/native_diagnostics_sil_test.cpp
        LIBRARIES diagnostics_journal m4_async_runtime)
    stratadrive_unit_test(clock_recovery_test
        SOURCES tests/unit/clock_recovery_test.cpp
        LIBRARIES clock_recovery)
    stratadrive_unit_test(clock_recovery_vehicle_test
        SOURCES tests/unit/clock_recovery_vehicle_test.cpp
        LIBRARIES m4_async_runtime diagnostics_journal)
    stratadrive_unit_test(power_lifecycle_vehicle_test
        SOURCES tests/unit/power_lifecycle_vehicle_test.cpp
        LIBRARIES m4_async_runtime diagnostics_journal)
    stratadrive_unit_test(native_sensor_matrix_test
        SOURCES tests/unit/native_sensor_matrix_test.cpp
        LIBRARIES diagnostics_journal m4_async_runtime)
    stratadrive_unit_test(owner_diagnostics_sil_test
        SOURCES tests/unit/owner_diagnostics_sil_test.cpp
        LIBRARIES diagnostics_journal m4_async_runtime)
endif()
stratadrive_unit_test(async_owner_test
    SOURCES tests/unit/async_owner_test.cpp
    LIBRARIES async_coordinator_port async_zone_owner)
stratadrive_unit_test(m4_async_runtime_test
    SOURCES tests/unit/m4_async_runtime_test.cpp
    LIBRARIES m4_async_runtime)
stratadrive_unit_test(m4_fault_test
    SOURCES tests/unit/m4_fault_test.cpp
    LIBRARIES m4_async_runtime)
stratadrive_unit_test(zone_feedback_monitor_test
    SOURCES tests/unit/zone_feedback_monitor_test.cpp
    LIBRARIES zone_feedback_monitor)
add_executable(periodic_task_test tests/unit/periodic_task_test.cpp)
find_package(Threads REQUIRED)
stratadrive_unit_test(session_coordinator_test
    SOURCES tests/unit/session_coordinator_test.cpp
    LIBRARIES vehicle_session_init Threads::Threads)
target_link_libraries(periodic_task_test PRIVATE periodic_task Threads::Threads GTest::gtest_main)
stratadrive_quality(periodic_task_test)
stratadrive_discover_tests(periodic_task_test)
add_executable(runtime_trust_test tests/unit/runtime_trust_test.cpp)
target_include_directories(runtime_trust_test PRIVATE simulation/runtime)
target_link_libraries(runtime_trust_test PRIVATE bms_controller bms_receiver GTest::gtest_main)
if(TARGET multirate_runtime)
    target_link_libraries(runtime_trust_test PRIVATE multirate_runtime)
endif()
stratadrive_quality(runtime_trust_test)
stratadrive_discover_tests(runtime_trust_test)
# Core boundary test intentionally has no simulation include/link dependency.
stratadrive_unit_test(ecu_boundary_test
    SOURCES tests/unit/ecu_boundary_test.cpp
    LIBRARIES steering_actuator brake_actuator drive_actuator drive_controller)
stratadrive_unit_test(steering_response_test
    SOURCES tests/unit/steering_response_test.cpp
    LIBRARIES steering_response)
stratadrive_unit_test(steering_response_monitor_test
    SOURCES tests/unit/steering_response_monitor_test.cpp
    LIBRARIES steering_response_monitor)
stratadrive_unit_test(steering_actuator_test
    SOURCES tests/unit/steering_actuator_test.cpp
    LIBRARIES steering_sil)
stratadrive_unit_test(brake_pressure_response_test
    SOURCES tests/unit/brake_pressure_response_test.cpp
    LIBRARIES brake_pressure_response)
stratadrive_unit_test(brake_response_monitor_test
    SOURCES tests/unit/brake_response_monitor_test.cpp
    LIBRARIES brake_response_monitor)
stratadrive_unit_test(brake_actuator_test
    SOURCES tests/unit/brake_actuator_test.cpp
    LIBRARIES brake_sil)
stratadrive_unit_test(drive_actuator_test
    SOURCES tests/unit/drive_actuator_test.cpp
    LIBRARIES drive_sil)
stratadrive_unit_test(drive_controller_test
    SOURCES tests/unit/drive_controller_test.cpp
    LIBRARIES drive_sil)
stratadrive_unit_test(drive_energy_model_test
    SOURCES tests/unit/drive_energy_model_test.cpp
    LIBRARIES drive_energy_model drive_sil bms_controller)
stratadrive_unit_test(ev_power_model_test
    SOURCES tests/unit/ev_power_model_test.cpp
    LIBRARIES ev_power_model)
stratadrive_unit_test(battery_model_test
    SOURCES tests/unit/battery_model_test.cpp
    LIBRARIES battery_model)
stratadrive_unit_test(bms_controller_test
    SOURCES tests/unit/bms_controller_test.cpp
    LIBRARIES bms_controller battery_model bms_receiver)
stratadrive_unit_test(power_lifecycle_test
    SOURCES tests/unit/power_lifecycle_test.cpp
    LIBRARIES power_model power_controller bms_controller)
stratadrive_discover_tests(steering_angle_codec_test)
stratadrive_unit_test(steering_frame_codec_test
    SOURCES tests/unit/steering_frame_codec_test.cpp
    LIBRARIES steering_frame_codec)
stratadrive_unit_test(e2e_profile5_test
    SOURCES tests/unit/e2e_profile5_test.cpp
    LIBRARIES e2e_profile5)
stratadrive_unit_test(steering_receiver_test
    SOURCES tests/unit/steering_receiver_test.cpp
    LIBRARIES steering_receiver)
stratadrive_unit_test(brake_codec_test
    SOURCES tests/unit/brake_codec_test.cpp
    LIBRARIES brake_codec steering_frame_codec)
stratadrive_unit_test(brake_receiver_test
    SOURCES tests/unit/brake_receiver_test.cpp
    LIBRARIES brake_receiver)
stratadrive_unit_test(drive_test
    SOURCES tests/unit/drive_test.cpp
    LIBRARIES drive_receiver)
stratadrive_unit_test(bms_test
    SOURCES tests/unit/bms_test.cpp
    LIBRARIES bms_receiver)
if(TARGET actuator_socketcan)
    stratadrive_unit_test(session_test
        SOURCES tests/unit/session_test.cpp
        LIBRARIES epoch_store session_coordinator steering_receiver brake_receiver drive_receiver bms_receiver)
    stratadrive_unit_test(actuator_socketcan_test
        SOURCES tests/unit/actuator_socketcan_test.cpp
        LIBRARIES actuator_socketcan steering_receiver)
    # Requires two caller-created isolated vCAN buses; not a regular unit test.
    add_executable(zone_gateway_vcan_test tests/integration/can/zone_gateway_test.cpp)
    target_link_libraries(zone_gateway_vcan_test PRIVATE zone_socketcan_gateway rear_power_control front_startup_control steering_receiver brake_receiver drive_receiver GTest::gtest_main)
    stratadrive_quality(zone_gateway_vcan_test)
    add_executable(control_boundary_vcan_test tests/integration/can/control_boundary_vcan.cpp)
    target_link_libraries(control_boundary_vcan_test PRIVATE remote_leaf_endpoint actuator_socketcan bms_receiver GTest::gtest_main)
    stratadrive_quality(control_boundary_vcan_test)
endif()
stratadrive_unit_test(pure_pursuit_test
    SOURCES tests/unit/pure_pursuit_test.cpp
    LIBRARIES pure_pursuit)
