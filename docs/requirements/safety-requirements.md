# Safety requirements and behavior contract

Status: **DEFINED / Reference Baseline v0.1**. Host SIL·CARLA의 지정 고장/보호 시험은 부분 검증됐다.
현재 수용 범위는 [프로젝트 상태](../project-status.md), TC별 판정은 [추적성](../test-plan/requirements-traceability.md)을 따른다.
RG-01 후속 설계를 반영한다. SYS-SAFE-004는 v0.2, SYS-SAFE-005는 Central allocation owner를 반영한 v0.5이며 나머지 기존 요구는 v0.1이다.
SYS-SAFE-001/002/003/004/005와 SYS-CTRL-002를 구체화한다. 학습용 SIL 보호 계약이며
ISO 26262 준수, ASIL 할당, 인증, 실차 안전성이나 QNX/AUTOSAR 사용을 주장하지 않는다.

후속 기능 안전 학습은 [concept study](../safety/concept-study.md)에서 시작한다.
이 학습 초안은 아래 M0 보호 계약을 변경하거나 승인된 HARA/FSC로 대체하지 않는다.

[EV-01](../interfaces/ev-power-bms.md)의 SYS-EV-001/004와 SYS-COM-003/004 v0.3을 추가로
적용한다. BMS/power/permission의 critical 목록·freshness·고장별 physical reaction은
TBD-12/14의 Target·미결정 범위와 Host 구현을 구분하며 runtime/TC-EV 판정은 추적성을 따른다. 기존 M0 severity/recovery/Host gate를 유지한다.
[ZON-01](../architecture/README.md)에서 Central–Front/Rear 독립 link loss는 독립 monitor/local protection을
적용한다. Central 단일 coordinator 정지를 Zone heartbeat로 정상화하지 않으며 failover는 범위 밖이다.
상위 acknowledgement 없이 Leaf도 보호한다. TC-ZON-002/003의 전체 요구 충족 여부와 Host의 지정 link-loss 시험 범위는 추적성을 따른다.

## Responsibility and startup

Safety Supervisor는 trajectory의 freshness, finite values, range, feasibility와
health/state를 검사한다. Classical Controller는 bounded vehicle-level command를 생성한다.
Zone Controller는 age/integrity/mode/range와 actuator availability를 독립 검증한다.
각 vECU는 담당 입력의 시간 초과와 작업 실행을 감시하고 로컬 보호를 결정한다.
Steering·Brake·Drive는 센서로 확인한 응답을 보고하고 BMS와 Power는 각각 전력 한도와 고전압 상태를 관리한다.
[Host SIL의 물리 모델](../architecture/README.md#ecu와-물리-모델의-실행-경계)이 액추에이터, 배터리와 전원 회로를 진행한다.
상위 검증 성공이 하위 검증 생략의 근거가 되지 않는다.

모든 component는 INIT에서 시작한다. 요구 input/command/actual feedback의 validity,
run epoch, sequence와 local health가 확인되기 전 정상 주행을 허용하지 않는다.
INIT에서 Drive의 motor torque target은 0이며 actuator 초기값/brake hold 수치는 TBD-03다.
초기 actual feedback은 vECU model의 초기 state로 생성할 수 있으나 command echo로
만들지 않는다. INIT용 non-driving handshake는 NORMAL 요구와 구분한다(TBD-01/02).
Plant Adapter는 초기 valid actual set이 준비될 때까지 driving tick을 허용하지 않는다.
Sensor/state 초기 수집과 vECU 초기 actual 발행은 NORMAL command의 도착을 기다리지
않는다. 필요한 INIT용 수집 tick도 Plant Adapter의 유효 초기 actual/비주행 gate를 거치며,
전 component가 서로의 NORMAL을 기다리는 순환 startup 조건을 만들지 않는다.
정확한 handshake/tick 순서는 TBD-01/07에서 정한다.

## Minimum protection policy

| Trigger | Detection owner / local state | 정의된 최소 동작 | 후속 상세 결정 |
| --- | --- | --- | --- |
| F01 Steering feedback loss | Zone의 steering last-valid age → FAIL_SAFE; Host도 각 actual stream 감시 | steering unavailable 표시, normal route 수행 중단, 가용 Drive에 zero motor torque target 요청; raw steering command를 feedback으로 대체 금지 | brake/steering 물리 동작과 반응 budget TBD-03/06 |
| F02 Invalid/stale actuator command | 수신 vECU validation; Zone도 DDS command를 독립 검사 | reject, 유효 snapshot/last-valid RX 보존; timeout 전 마지막 valid demand는 age 한계 안에서만 사용, timeout 후 local FAIL_SAFE | CRC/sequence/freshness/재동기화 encoding TBD-01 |
| F03 Drive command loss | Drive vECU 자체 timeout → FAIL_SAFE | 이전 양수·음수 demand 무효화, local zero motor torque target 선택; actual torque는 model response로 feedback; 이전 구동/회생 demand 무기한 유지 금지 | 양·음수 torque의 0 접근 ramp/기한 TBD-03, M2 test 전 결정 |
| F04 Central/Zone command loss | Zone local timeout → FAIL_SAFE | Central diagnostics 응답 없이 normal dispatch 중단, 담당 actuator의 local protection 요청/수행; 이 경로도 끊기면 각 vECU timeout 동작 | allocation/brake conflict policy TBD-06; local mechanism M2/M4 |
| Brake/Drive feedback loss | Zone의 actuator별 age → FAIL_SAFE; Host 독립 감시 | 가용성 제거, normal driving 중단; brake unavailable에서 braking stop 보장 금지 | actuator별 reaction matrix TBD-03/06 |
| Valid regen capability 감소/0; actual feedback 유효 | Drive local limit + Central allocation | 회생 제한과 마찰제동 재배분, 실제 부족분 기록; capability 0만으로 ECU loss로 취급하지 않음 | 전환/압력 한계/저속 hold TBD-03/06 |
| Regen capability invalid/stale; torque actual 유효 | Central allocation + Zone local capability validation | 새 회생 demand 0, 마찰제동 가용성/요구 미충족 재검증; 허용 envelope 밖은 local protection | capability age와 제한 envelope TBD-01/02/06 |
| EV-01 HV not ready / missing required health / charging connected | Central vehicle management + Drive local permission/input validation | normal motor demand 금지, 전원/주행 준비 조건 재검증; READY와 NORMAL 구분 | sequence/handshake와 gate TBD-12/14 |
| EV-01 BMS constraint unknown/stale / critical status loss | BMS/Zone/Drive 각 로컬 input monitor | 새 normal motor demand 금지, <=100 ms critical loss 검출, 고장별 local reaction; cached 입력 재발행으로 복구 금지 | charge/discharge cap/물리 반응 및 INIT 복구 TBD-12/13/14 |
| EV-01 power/sensor fault | BMS local protection + Central vehicle management | fault-specific torque/power 대응, actual/evidence 기록; 모든 fault에서 즉시 컨택터 open을 가정하지 않음 | threshold/dwell/LV/interlock/response matrix TBD-12/13 |
| ZON-01 Central–Zone command/status loss / Zone 정지 | Central와 해당 Zone의 방향별/per-source monitor + 각 Leaf local timeout | critical loss <=100 ms, FAIL_SAFE/정상 배분 중단·고장별 local protection; cached source/상위 expiry 보존, 명시적 INIT/rejoin | protocol/budget TBD-15, 물리 반응 TBD-03/12 |
| Any stale/invalid/missing actual feedback at Plant Adapter | Host local validation/age monitor → FAIL_SAFE run gate | 마지막 actual을 새 sample처럼 재발행 금지, 명령 대체 금지; 유효 actual set 없는 다음 plant apply/tick을 차단 | mapping/skew 검증 TBD-02/07 |
| Optional feature unavailable, critical paths healthy | 해당 monitor → DEGRADED | 사전에 검증된 제한 envelope 안에서만 기능 축소 허용 | envelope TBD-06/10; M0에서 critical fault의 계속 주행 허용 없음 |
| AI timeout / invalid output | Central Safety Supervisor | 유효 Classical Planner fallback; fallback도 무효면 FAIL_SAFE | 전환/연속성/threshold TBD-10, M11 |
| Task overrun / compute overload | 각 task monitor/watchdog; Central health | 필수 경로의 계약 위반 기록 및 local protection; optional workload 축소 후보 | budget/threshold/monitor 독립성 TBD-04/06 |

100 ms는 [timing 계약](timing-requirements.md)의 **검출 상한**이다. Local output 선택,
physical ramp, 정지 완료의 공통 100 ms 요구가 아니다. Protection request도 actuator
command이므로 actual actuator feedback과 혼동하지 않는다. FAIL_SAFE 상태 이름만으로
정지 성공/안전 보장을 주장하지 않는다. 가용 actuator와 plant response를 별도 검증한다.

[RG-01](../interfaces/regenerative-braking.md)의 capability와 torque actual 유효성은 별개다.
회생 한계가 0인 경우에도 실제 Drive/Brake feedback은 필수다. 마찰제동은 압력/응답 한계가
있으므로 회생 상실을 항상 즉시 보충한다고 가정하지 않는다. Capability 회복이 latched
FAIL_SAFE를 해제하지 않으며 fault 해소 후에도 아래 INIT 절차를 적용한다.

## Plant Adapter feedback-loss policy

Reference v0.1은 synchronous CARLA + 단일 Host tick owner를 사용한다.
Actual feedback이 invalid로 확인되거나 age limit을 넘으면 Plant Adapter는 driving input
적용을 중단하고 Host tick owner에 gate를 걸어 **다음 simulation tick을 보류**한다.
직전 fresh actual은 유효 기간 안에서만 sample-and-hold 가능하다. 유효 기간이 끝나면
hold를 연장하거나 raw command/임의 brake 값으로 주행을 계속하지 않는다.

이는 시험 환경의 명시적인 run containment이며 차량이 물리적으로 안전하게 정지했다는
뜻이 아니다. Fault test에서는 gate/검출/기록을 판정하고, 정상 scenario에서는 gate 발생이
FAIL이다. Host wall-time logger/timeout monitor는 계속 동작한다. Adapter/process 자체
정지에도 tick owner가 유효 apply acknowledgement 없이는 tick을 진행하지 않는 계약이다.
구현은 M6/M7이며 asynchronous simulator 모드는 이 baseline의 범위 밖이다.

## Recovery

Top-level state는 INIT / NORMAL / DEGRADED / FAIL_SAFE 네 개만 사용한다.
Recovery는 별도 상태를 늘리지 않고 **명시적 reinitialize 요청 → INIT → NORMAL**
절차로 정의한다. Fault clear, 필요한 stream 재확인, epoch/sequence 재동기화, local
health 확인 전 NORMAL로 돌아갈 수 없다. Timeout이 해제되거나 새 frame 하나가
도착했다는 이유로 FAIL_SAFE→NORMAL 자동 전환을 허용하지 않는다.
Dwell/재연결 handshake의 정확한 값은 M1/M2/M4(TBD-01/03/06)에서 정한다.

[Fault architecture](../architecture/README.md),
[fault scenarios](../test-plan/scenario-baseline.md),
[TBD register](../roadmap.md#open-m0-decisions)를 함께 적용한다.

## M6 SIL의 보호 목표와 실제 도달 (2026-10-22)

SYS-SAFE-004의 원래 양수/음수 demand 무효화와 zero-target 선택은 유지한다.
현재 M6 Host quiet 모델은 [별도 물리 응답 계약](../interfaces/vehicle-energy.md#physical-response-contract)에서
검출100ms, 로컬 보호 선택4ms, 실제 토크·압력 도달230ms를 구분한다.
TBD-03의 **현재 SIL 설정** 범위만 결정한 것이며 OEM/Target/다른 모델의 미결정 값은 유지한다.
목표 선택/SDK send/ACK만으로 실제 물리 완료나 정지 성공을 인정하지 않는다.
