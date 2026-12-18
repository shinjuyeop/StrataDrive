# M1~M13 제어와 검증 도구 점검

[요구사항 추적표](requirements-traceability.md) · [시스템 요구사항](../requirements/system-requirements.md) · [타이밍 기준](../requirements/timing-requirements.md) · [현재 주행 결과](../project-status.md)

2026-12-17에 Host에서 확인했다. **BMS의 유효 수신 시각과 하위 ECU의 명령 만료 처리를 수정했다.**
기존 수신 기한과 보호 조건은 유지했다. 이 변경을 반영한 Orin NX와 CARLA 실시간 주행은 아직 검증하지 않았다.

## 제어 경로에서 재현한 문제

| 범위 | 수정 전 관찰 | 변경과 회귀시험 |
| --- | --- | --- |
| M1·M3 전력 한도 | 같은 모델 입력을 0·20·40·60·70ms에 새 프레임으로 전송하면 수신 타임아웃이 150ms까지 밀렸다. 입력 자체는 71ms에 이미 사용 불가였다. | [BMS 수신기](../../interfaces/bms/bms_receiver.cpp)는 새 모델 입력 순번이 도착한 항목만 갱신한다. 두 한도 프레임 모두 80ms 직전까지 수신 상태를 유지하고 80ms부터 타임아웃이 걸린다. |
| M1 구동 허가 | 전원 상태 순번 12를 승인한 뒤 Inhibit를 거치면 순번 11을 참조한 AllowNormal도 유효하다고 판정했다. | Inhibit는 즉시 허가를 철회한다. 같은 epoch에서 마지막 정상 허가의 전원 상태를 보존해 역행을 거부한다. [수신 시험](../../tests/unit/bms_test.cpp)은 이후 순번 13의 정상 수신도 확인한다. |
| M3 독립 감시 | 수신기가 프레임을 수락하면 모든 값이 사용 불가인 경우에도 감시 시각을 갱신했다. | [다중 주기 실행기](../../simulation/runtime/multirate_runtime.cpp)는 프레임 수락을 기록하고, 유효한 항목이 하나 이상 갱신된 경우에만 스트림 감시 시각을 갱신한다. 항목별 누락은 수신기가 따로 감시한다. |
| M4 명령 만료 | 입력 확인 뒤 또는 제어 계산 완료 시점에 명령이 만료되면 정상 조향 목표를 발행할 수 있었다. 다음 명령이 기존 기한에 도착하면 이전 만료 기록도 사라질 수 있었다. | [하위 ECU 실행기](../../simulation/runtime/async_leaf_owner.cpp)는 교체 입력을 수락하기 전과 제어 실행 전후에 원래 기한을 확인한다. [원격 하위 ECU 시험](../../tests/unit/remote_leaf_test.cpp)은 만료 1ns 전 정상 출력, 기한 도달 시 같은 호출에서 보호 선택, 새 명령의 만료 은폐 차단을 확인한다. |

관련 기준은 SYS-COM-002~004, SYS-SAFE-003과 [BMS 프레임 계약](../interfaces/bms-frame.md)이다.
M4 시험은 실제 조향 수신 경로에 논리 시계를 주입했다. 보호 선택과 물리 응답 시간은 별도로 확인해야 한다.

## 검증 도구와 시험

| 범위 | 확인한 내용 |
| --- | --- |
| M1·M2 | DBC와 Host 코덱의 12개 프레임을 대조했다. P05 순번 경계, 조향 수신의 세션 전환, 배터리 에너지 입력 반례를 추가했다. |
| M3·M4 | 실행 기록의 누락·역행, 커널 IRQ 중첩, 잘못된 추적 입력과 미실행 시험의 분류를 점검했다. |
| M5 | SOME/IP·DDS 오프라인 검사에서 만료 응답 수, 단계별 결과와 종료 상태를 확인한다. |
| M6·M7 | Host에서 EV 모델과 제어 경로를 회귀시험했다. CARLA 적용 모듈의 명령 발행 순서와 종료 시 처리에는 별도 실시간 증거가 필요하다. |
| M8 | [속도 평가](../../tests/integration/carla/m8_reference_oracle.py)와 [경로 평가](../../tests/integration/carla/m8_route_oracle.py)는 구간 선택과 오차 집계 전에 시각·속도·위치 오차가 유한한지 검사한다. 유효한 자료의 표본 주기와 수치 기준은 유지한다. |
| M9 | [진단 감사 시험](../../tests/unit/diagnostics_audit_test.py)으로 오프라인 판정의 잘못된 입력을 점검했다. 세션 전환 시 복구·해제 이력은 원래 고장과 새 증거의 관계를 보존해야 한다. |
| M10 | [수집 계획](../../tests/integration/perception/domain_plan_v1.py)과 [추가 계획](../../tests/integration/perception/domain_extension_v1.py)에서 가림 장면과 참조를 일대일로 대조한다. 날씨·대상·방향·변형 그룹과 실제 조사 도로를 확인한다. [집계](../../tests/integration/perception/domain_coverage_v1.py)에서도 누락·중복 참조를 거부한다. 중복된 시험 이름을 정리해 높이 변조 검사를 복원했다. |
| M11 | [학습 플래너 기록 분석기](../../physical_ai/learned_planner/shadow.py)는 C++ 상태 11인 Sampled를 이력 수집으로 집계하고 추론 승인율 분모에서 제외한다. 잘못된 상태 번호를 거부한다. |
| M12·M13 | 장시간 감시의 저장 방식과 보호 전환 조건을 대조했다. [저속 회차](../../deploy/m14-learned-refresh.md)의 측면 차량 추적 상실과 마지막 깊이 영상 누락은 발생 시점이 다르다. 각각 독립적으로 재현해야 한다. |

## 기존 판정을 유지한 항목

- **M2** — 센서 표본 사이의 공백이 허용 범위를 넘으면 조향 감시기가 고장을 유지한다. [명시적 재초기화 시험](../../tests/unit/steering_response_monitor_test.cpp)과 [구동 금지 후 토크 시험](../../tests/unit/drive_controller_test.cpp)에서 수신·제어 허가·실제 응답을 구분한다.
- **M8** — [정상 정차 시험](evidence/m8_stop30/README.md)은 100Hz 원천 1,000개를 검사하고 50Hz 평가 표본 500개를 사용한다. 두 표본 사이의 순간 피크가 필요하면 별도 지표로 기록한다.
- **M10** — [인지 계약](../interfaces/perception.md)의 추적 ID 초기화 조건은 원천 간격이 100ms를 초과할 때다. 정확히 100ms에서 ID 유지가 정상이다. 준비 단계에서 보인 만료 스냅샷은 소비 단계에서 폐기됐고 만료 횟수가 증가했다.
- **M12** — 고정 감시의 [작업 스케줄](../../vecu/common/periodic_task.cpp)은 10,000건 초과를 생성 시 거부한다. [스트리밍 감시](../../simulation/runtime/native_execution_watch.hpp)는 순환 인덱스를 쓴다. 장시간 실행에서 파일이 누락된 원인을 배열 범위 초과로 확정할 근거가 없다.

## 확인 범위와 재실행

| 항목 | 결과 |
| --- | --- |
| Host Release 기본 CTest | 1,617개 통과. 단위 1,344개, 논리 통합 259개, 전송 5개, Host 실시간 9개 |
| 종방향 선택 시험 | 속도 루프 통합과 기본·구동·제동 PI 동등성 4개 통과 |
| Python | 실행 시간·미들웨어·진단·도메인·경로·플래너 시험 237개 통과 |
| ASan·UBSan | BMS 31개, 원격 하위 ECU 28개 통과. 기본 CTest와 중복되는 시험 |
| 고정 자료 | DBC 12개 프레임, 인지 프로파일 4종 통과. collection 생성 결과가 고정본과 일치 |
| M11 기록 재분석 | F01 216개와 F04 416개 기록의 결과가 기존 보고서와 일치했다. Sampled 처리는 별도 단위시험에서 검증했다. |

저장소 루트에서 새 빌드 폴더를 사용한다. 아래 구성은 기본 시험과 종방향 선택 시험을 함께 등록한다.

```bash
cmake -S . -B build/review-host -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_TESTING=ON -DSTRATADRIVE_LONGITUDINAL_EQUIVALENCE=ON
cmake --build build/review-host --parallel 4
ctest --test-dir build/review-host --output-on-failure
```

Python 검사는 NumPy가 설치된 환경에서 실행한다. DBC 검사는 cantools가 필요하다.

```bash
export PYTHONPATH="$PWD:$PWD/tests/integration/perception:$PWD/tests/integration/carla"
python3 -m unittest discover -s tests/integration/runtime -p 'test_*.py'
python3 -m unittest discover -s tests/integration/perception -p 'test_domain*_v1.py'
python3 -m unittest discover -s tests/integration/carla -p 'test_m11_learned_dataset.py'
python3 -m unittest tests/unit/{m4_kernel_trace,timing_report,speed_loop_oracle,longitudinal_equivalence,dds_lifecycle,middleware_probe,diagnostics_audit,service_response,service_validation,archive_diagnostics,reference_oracle,route_oracle,stop30_contract}_test.py
python3 tools/check_actuator_dbc.py --demo build/review-host/actuator_demo
```

## 점검 당시 후속 항목

현행 검증 순서는 [로드맵](../roadmap.md#후속-단계)에 있다.

1. 수정본으로 BMS 입력 정지와 명령 기한 직전·직후의 교체를 vCAN 및 분산 환경에서 확인한다. 수신 시각, 보호 선택, 실제 조향·토크 응답을 같은 기록에서 대조한다.
2. [20km/h 후속 검증](../../deploy/m14-1-wall-control.md)에서 `w14nf`가 10초 추종·감속·정상 정차·감시·종료를 한 회차에서 통과했다. 중복 검출과 실제 복수 차량 구분, 반복 재현은 남아 있다.
3. M5 재연결, M7 명령 적용 순서, M9 세션별 복구 증거, M11 새 정차 요구와 기존 계획의 충돌, M12 예외 종료 시 감시 기록을 개별 시험한다. 원인을 확인하기 전에는 보호나 복구 조건을 완화하지 않는다.
