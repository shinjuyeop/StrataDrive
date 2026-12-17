# Only for a fresh, isolated SIL build. Leave the original coordinator target intact.
function(stratadrive_add_receipt_check)
    file(READ "${CMAKE_SOURCE_DIR}/tests/integration/someip/front_adapter.cpp" adapter)
    string(FIND "${adapter}" "const auto receipt=now();
                        const auto received=core.receive_vehicle(result->request,receipt,result->input);" index)
    if(index EQUAL -1)
        message(FATAL_ERROR "Expected the isolated coordinator receipt profile")
    endif()
    add_executable(check_coordinator_receipt "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/check_coordinator_receipt.cpp")
    target_include_directories(check_coordinator_receipt PRIVATE "${CMAKE_SOURCE_DIR}")
    target_link_libraries(check_coordinator_receipt PRIVATE control_diagnostics GTest::gtest_main)
    stratadrive_quality(check_coordinator_receipt)
endfunction()
cmake_language(DEFER CALL stratadrive_add_receipt_check)
