# System requirements — Reference Baseline v0.1 + RG-01 + EV-01 + ZON-01

Status: **DEFINED**, 문서 baseline은 [M0 종료 검토](../archive/milestone-reviews.md#m0)에 따른다.
Host 통신·SIL/MIL·CARLA·제어·진단은 지정 조건에서 부분 검증됐다. 전체 시스템·Reference ODD·Target 수용은 미완료다.
요구사항별 최신 연결은 [추적성](../test-plan/requirements-traceability.md), 단계별 수용은 [프로젝트 상태](../project-status.md)를 따른다.
**StrataDrive Reference Baseline v0.1**은 학부 프로젝트의 engineering starting point다.
수치 acceptance는 양산차 요구사항, 안전 인증 기준 또는 실측 결과가 아니다.
Owner는 학습자(project owner)이며 구현 담당 역할은 traceability/component로 구분한다.

## ID, revision and status

| Prefix | 범위 |
| --- | --- |
| SYS-ARCH-xxx | architecture / 독립 배포 / 계층 경계 |
| SYS-ODD-xxx | Reference ODD |
| SYS-COM-xxx | 통신 / freshness / integrity |
| SYS-CTRL-xxx | 차량 제어 / plant loop / tracking acceptance |
| SYS-AI-xxx | AI 통합 / fallback |
| SYS-SAFE-xxx | 보호 상태 / local 동작 |
| SYS-DIAG-xxx | fault / diagnostics / DTC |
| SYS-PERF-xxx | logical timing / 측정 계약 |
| SYS-EV-xxx | Battery/BMS / power lifecycle / 차량 주행 허가 |

ID는 세 자리 증가 번호로 부여하고 삭제/대체 후 재사용하지 않는다.
M0의 23개 요구사항은 v0.1이다. 2026-10-13 [RG-01](../archive/design-decisions.md#adr-0011)
후속 설계로 **SYS-SAFE-004는 v0.2로 개정**, **SYS-CTRL-008/009와 SYS-SAFE-005는 v0.2로 추가**했다.
후속 [EV-01](../archive/design-decisions.md#adr-0014)으로 SYS-COM-003/004와 SYS-PERF-002를
**v0.3으로 개정**하고 SYS-EV-001–005를 v0.3으로 추가했다. 그 외 기존 요구는 위 revision을
유지한다. [ZON-01](../archive/design-decisions.md#adr-0015)로 **SYS-ARCH-003 v0.4**를 추가한다.
2026-10-14 [ADR-0021](../archive/design-decisions.md#adr-0021)로
SYS-ARCH-003·SYS-CTRL-008·SYS-SAFE-005·SYS-EV-003을 **v0.5로 개정**한다.
차량 전체 owner를 Front에서 Central의 별도 VCU component로 옮기고 각 Zone과 독립 통신한다.
RG-01/EV-01/ZON-01의 초기 revision 기록과 현재 실행 판정을 구분한다. Host 구현·시험은 후속으로 진행됐고 전체 수용·미결정 parameter는 추적성과 TBD 목록을 따른다.
DEFINED는 계약 정의, PLANNED는 향후 작업, TBD는 미결정 parameter,
NOT RUN은 미실행, IMPLEMENTED는 존재하는 실행 구현, MEASURED는 관측 결과 보유,
VERIFIED는 해당 revision의 전체 acceptance 검증 완료를 뜻한다.
문서 BASELINED와 runtime VERIFIED는 별개이며, 측정만으로 자동 VERIFIED가 되지 않는다.

## Reference ODD

SYS-ODD-001의 범위는 맑은 낮, 포장도로, 단일 ego vehicle, 신호등 없는 단순 route,
CARLA에서 재현 가능한 직선/완만한 곡선, 속도 **0–40 km/h**다.
복잡한 교차로와 복잡한 traffic interaction을 제외한다. 정상 S01–S03에는 다른 차량과
보행자의 상호작용을 넣지 않는다. 정지/startup은 범위에 포함하지만 parking, 후진,
급곡선, 야간/악천후, lane change, obstacle avoidance 성능은 이번 기준의 대상이 아니다.
M8의 [고정 노선 시험](../archive/milestone-reviews.md#m8)은 지정한 30km/h 조건에서 수행했다.
[M14 속도별 검증 계획](../test-plan/m14-speed-protocol.md)은 이 기준을 참조한다. 선행차·보행자
상호작용 등 확장 조건과 40km/h 초과 주행은 해당 범위의 요구사항 개정과 별도 검증이 필요하다.
M14-0 노선 검토로 기존 SYS-ODD-001이나 속도 상한은 변경하지 않는다.

### M14 기능 SIL의 추가 시험 조건

아래 조건은 CARLA의 격리된 시험 노선에 한정한다. 일반 교통, 실차, 다른 차량 모델과 실시간 주행의 수용 범위는 각각 별도 근거가 필요하다.

| 식별자 | 추가 요구사항 | 검증 |
| --- | --- | --- |
| M14-OBS-001 | 정지 차량·선행차·횡단 보행자는 지정한 시나리오에서만 한 대상씩 배치한다. 제어는 원본 RGB와 같은 시점의 깊이, 유효한 위치와 힘 한계를 사용해야 한다. 대상의 실제 위치와 속도는 평가에만 사용한다. | [대상별 관측과 간격](../test-plan/m14-speed-protocol.md#속도별-시험표) |
| M14-BRK-001 | 40km/h에서 정상 제동과 카메라 상실 시 보호 제동은 각각 허용시간 내 물리에 적용되고 1.5m/s²와 반응 0.25초로 정한 거리 안에서 정지해야 한다. 정상 주행 중 보호로 전환된 경우 정상 정차를 인정하지 않는다. | [직선과 입력 상실](../test-plan/m14-speed-protocol.md#40kmh-직선-단독-주행과-입력-상실) |
| M14-CMD-001 | 40·60km/h Host 기능 SIL에서 전방 요청 전달만 끊어도 100ms 이내에 보호를 선택하고 이후 230ms 이내에 물리 제동으로 응답해야 한다. 정상 권한을 복구하지 않고 정지거리 한도 내에 멈춰야 한다. | [명령 전달 상실](../test-plan/m14-speed-protocol.md#40kmh와-60kmh에서-전방-명령이-끊기는-경우) |
| M14-CRV-001 | 곡선에 진입하기 전에 감속해 관측 범위 안에서 계획 경로와 독립 정차 경로를 모두 확보해야 한다. 진입과 곡선 통과는 연속 물리 표본으로 입증한다. | [곡선 진입 시험](../test-plan/m14-speed-protocol.md#40kmh-직선에서-곡선으로-진입하는-경우) |
| M14-ODD-060 | 별도 CARLA 기능 SIL에만 격리 직선 0~60km/h를 허용한다. 다른 운행 조건과 Learned 제어에는 이 범위를 부여하지 않는다. | [전용 시험 조건](../test-plan/m14-speed-protocol.md#60kmh-격리-직선) |
| M14-BRK-060 | 격리 직선에서 두 시드의 정상 정차와 별도 카메라 상실에 따른 보호 정차를 확인한다. 응답 기한과 두 방식으로 측정한 정지 거리 상한을 모두 지켜야 한다. | [세 실행의 물리 응답](../../deploy/m14-3-straight60.md) |
| M14-OBS-060 | 격리 직선에서 전방의 정지 차량이 깊이 영상에 나타나면 RGB 분류와 계획 승인에 의존하지 않고 보호를 선택해야 한다. 정차 후에도 정상 명령을 다시 사용할 수 없다. | [단일 차량 보호 제동](../../deploy/m14-3-protection.md) |
| M14-RNG-060 | 최고 속도에서 카메라 기준 최소 101.96m의 정차 근거를 확보해야 한다. 전방이 측정되지 않거나 장애물로 막힌 구간을 주행 가능 거리로 간주하지 않는다. | [깊이와 위치 검증](../../deploy/m14-3-visibility.md) |

### M14 실시간 SIL의 추가 시험 조건

**M14-RT-020** — [S01 실시간 분산 시험](../test-plan/m14-speed-protocol.md#20kmh-실시간-분산-주행)은 20km/h에서 같은 요청에 연결된 조향·제동·구동 명령과 차체 속도를 10초 연속 확인해야 한다. 정상 제동과 보호 제동은 각각의 압력 기준으로 검사한다. 입력이 끊기면 정상 명령이 다시 적용되지 않아야 한다. 전원 차단과 종료 응답은 직접 관측한 범위에서만 인정한다. [선행차 감속](../../deploy/m14-1-wall-follow.md)은 실제 감속과 이후의 정상 정차까지 확인한 경우에만 수용한다. [실측과 한계](../../deploy/m14-1-wall20.md)

**M14-RT-040** — [전용 직선의 2K 시험](../../deploy/m14-2-horizon.md)에서 원본 깊이의 유효성, 두 센서와 물리 관측의 동일 시점, 계획 결정 10ms, 명령의 물리 적용 구간 전체 유효성을 확인한다. [추적 정보를 사용하는 계획](../archive/design-decisions.md#adr-0199)은 원래 추적 만료를 넘길 수 없다. 정상 정속 10초와 정차가 확인될 때까지 40km/h 실시간 운행을 수용하지 않는다.

[실시간 정지 차량 시험](../../deploy/m14-1-wall-obstacle.md)에서는 M14-OBS-001의 관측과 제동을 연결한다. 승인된 정차 요청은 원본 장면·자세·가용 힘의 유효 기한을 유지해야 한다. 근거가 사라진 경우에는 보호 경로가 우선한다. [횡단 보행자](../../deploy/m14-1-wall-crossing.md)는 현재 관측으로 위치를 확인해 제동할 수 있다. 관측과 요청이 모두 실제 횡단 중에 있었는지 사후 확인한다.

[장애물 재생](../../deploy/m14-obstacle-replay.md)으로 M14-OBS-001의 검출·거리·계획 연결을 점검할 수 있다. 한 번의 추적에 여러 차종 표시가 겹치는 현상을 정차의 전제 조건으로 삼지 않는다. 저장한 계획 결과만으로 M14-BRK-001이나 M14-RT-040을 충족했다고 판정하지 않는다.

## Normative requirements

아래 `shall`은 정의된 의무이며 구현 완료가 아니다. 수치 평가 방법과 구간은
[scenario baseline](../test-plan/scenario-baseline.md), 시간 기준은
[timing](timing-requirements.md)을 함께 적용한다.

| ID | Requirement statement | Rationale / acceptance 연결 |
| --- | --- | --- |
| SYS-ARCH-001 | The system shall deploy the same Central–Zone–Leaf architecture independently on either AGX Thor or Orin NX. | 보드별 compute budget 비교; 두 보드 결합 차량 금지; TC-ARCH-001 |
| SYS-ARCH-002 | The system shall distinguish vehicle-level command, actuator command and actual actuator feedback by producer, meaning and interface direction. | allocation 및 actuator dynamics/fault 관측; TC-CTRL-001 |
| SYS-ARCH-003 | The final Reference shall connect Front and Rear logical Zones independently to Central, place single vehicle-management, allocation, session and feedback-aggregation owners in separate Central components, preserve per-source metadata, and verify independent Zone loss and rejoin. | ZON-01/v0.5; Central 단일 VCU/session/bridge, 두 Zone scoped gateway; 독립 command/status/session schema/QoS/clock/rejoin TBD-15; TC-ZON-001/002/003 |
| SYS-ODD-001 | The reference driving scenarios shall remain within the StrataDrive Reference Baseline v0.1 ODD defined above. | 범위 밖 성능 주장 방지; TC-CTRL-002/003/004 |
| SYS-COM-001 | The Zone Controller shall detect Steering vECU feedback communication loss within 100 ms of the last valid feedback reception. | F01; timeout threshold만이 아니라 monitor 지연까지 포함; TC-COM-001 |
| SYS-COM-002 | Receivers shall reject commands with invalid application integrity, sequence or freshness and shall not refresh valid-command age from rejected frames. | CAN application CRC 필수, Host owner-wire v1 CRC32C는 route/clock/sideband 포함·인증 아님; 원래 P05/admission 유지, Target/security TBD-05; TC-COM-002 |
| SYS-COM-003 | Each receiver shall detect loss of a critical command, actual-feedback or BMS/power-status stream within 100 ms of its last valid reception, independently of Central diagnostics. | EV-01/v0.3; 기존 actuator/Central/Host 경로와 critical EV stream 목록(TBD-14)에 적용; TC-COM-001/003/004, TC-EV-002/004 |
| SYS-COM-004 | Feedback bridges shall preserve per-source time, sequence, validity and causal command or model-input identity without making cached feedback or dependent constraints fresh by republication. | EV-01/v0.3; BMS/power/Drive constraint도 Zone 원천/의존 metadata 보존; TC-COM-005, TC-EV-002 |
| SYS-CTRL-001 | The vehicle shall be actuated only through actual Steering/Brake/Drive vECU responses passed to the Plant Adapter. | sensor→Central→Zone→vECU→actual feedback→Plant 경계 필수; TC-CTRL-001 |
| SYS-CTRL-002 | The Plant Adapter shall never substitute vehicle-level or actuator commands for missing, stale or invalid actual feedback. | feedback 상실은 run gate/fault 정책 적용; TC-COM-001/005 |
| SYS-CTRL-003 | The Plant Adapter shall be the only writer applying ego actuation to CARLA. | Planner/Controller/Zone, autopilot, scenario runner의 별도 actuation 금지; TC-CTRL-001 |
| SYS-CTRL-004 | The vehicle shall maintain an absolute steady-state speed tracking error of at most 1 km/h in each eligible constant-speed window. | 평균으로 spike를 숨기지 않고 window 내 max absolute error 평가; TC-CTRL-002/003/004 |
| SYS-CTRL-005 | The vehicle shall achieve a 95th-percentile absolute lateral cross-track error of at most 0.3 m on each reference route. | ego reference point와 reference path 기준; TC-CTRL-002/003/004 |
| SYS-CTRL-006 | The vehicle shall achieve a 95th-percentile absolute heading error of at most 3 deg on each reference route. | path tangent 대비 wrapped angle; TC-CTRL-002/003/004 |
| SYS-CTRL-007 | The vehicle shall not exceed the time-aligned validated target speed by more than 10 percent while that target is positive. | S03의 감속 request와 연속 target profile 구분; TC-CTRL-002/003/004 |
| SYS-CTRL-008 | The Central control-allocation component shall allocate braking between regenerative Drive torque and friction Brake pressure within validated actuator limits, using a common wheel reference and actual-response information. | ZON-01/v0.5; RG-01 배분 원칙 유지, owner Zone→Central; capability/응답 전환/저속 hold calibration TBD-02/03/06; TC-REG-001/002/003 |
| SYS-CTRL-009 | Recovered energy shall be computed from valid actual regenerative mechanical power and bounded by mechanical energy and charge acceptance, excluding friction-brake energy. | RG-01/v0.2; 단순 모델 효율/적분 오차 TBD-02/03; TC-REG-005 |
| SYS-AI-001 | The learned planner shall provide trajectory, target speed and risk outputs through safety validation and classical control, with classical planner fallback on invalid or late AI output. | fallback 입력도 무효면 보호 상태; M11 계약, TC-AI-001 |
| SYS-SAFE-001 | The system shall transition to DEGRADED or FAIL_SAFE when a safety-critical actuator interface is unavailable. | 상태만으로 정지 보장하지 않음; fault별 정책은 safety 문서; TC-SAFE-001 |
| SYS-SAFE-002 | Components shall start in INIT, inhibit normal driving output until required input and feedback checks pass, and require explicit reinitialization before recovery to NORMAL. | 초기화/복구 gate, 자동 즉시 복귀 금지; TC-SAFE-002 |
| SYS-SAFE-003 | The Zone Controller and each vECU shall execute their local timeout protection without waiting for Central communication or diagnostic acknowledgement. | F04 및 상위 process 단절; TC-COM-004 |
| SYS-SAFE-004 | On drive-command timeout, the Drive vECU shall invalidate the old positive or negative demand and select a local zero motor torque target. | RG-01/v0.2; actual torque는 dynamics에 따라 변함; 양·음수→0 ramp/응답 deadline TBD-03; TC-COM-003 |
| SYS-SAFE-005 | The Central control-allocation component shall inhibit new regenerative demands when capability is invalid or stale, distinguish valid zero capability from critical actual loss, and report unmet braking demand with local protection outside the validated envelope. | ZON-01/v0.5; Central 배분 + Zone/Leaf 로컬 검증 유지; 마찰제동 한계/전환 budget TBD-03/06; critical loss 정책 유지; TC-REG-002/004 |
| SYS-DIAG-001 | The system shall trace monitored faults through fault events, DTC records and system state transitions. | local action과 기록 경로 분리; DTC 통합 M9, TC-DIAG-001 |
| SYS-PERF-001 | The system shall measure end-to-end control latency and report Mean/P95/P99/Max, sample count and deadline misses. | endpoint/clock/causal path는 timing 문서; M0 실측 없음; TC-PERF-001 |
| SYS-PERF-002 | The Reference Config shall define sensor/plant and planner rates of 20 Hz, controller rate of 50 Hz, and Zone and Steering/Brake/Drive vECU control rates of 100 Hz, and shall specify BMS/power task and publication rates before their execution tests. | EV-01/v0.3; 기존 수치는 유지, 새 rate/source-age ADR-0016 초안/수용 TBD-14; logical 설정과 deadline 구분; TC-PERF-002, TC-EV-002 |
| SYS-PERF-003 | Timing and timeout evidence shall identify its clock domain and distinguish simulation time from elapsed monotonic wall time. | 서로 다른 clock 직접 차감 금지, pause/reset 별도 처리; TC-PERF-001/002 |
| SYS-EV-001 | The system shall verify modeled power readiness and fresh required health before enabling normal driving, keep power lifecycle distinct from severity state, and verify actual power response during startup and shutdown. | EV-01/v0.3; 요청≠actual/READY≠NORMAL, local drive permission과 INIT gate; TBD-12; TC-EV-001/004 |
| SYS-EV-002 | The BMS vECU shall report modeled battery state, charge/discharge limits and actual power status through the Zone with source and dependency validity, time and identity; consumers shall distinguish valid zero limits from unknown or stale data. | EV-01/v0.3; schema/critical stream/rate/source age ADR-0016 초안/수용 TBD-14; TC-EV-002/003 |
| SYS-EV-003 | Drive shall enforce fresh battery charge/discharge constraints and local drive permission together with validated motor limits, while Central allocation accounts for the resulting availability and actual response. | ZON-01/v0.5; Central 배분/vehicle management, local Drive gate 유지; W/N·m 변환 명시, zero/low speed와 local response TBD-03/13; TC-EV-003, TC-REG-001/002/004 |
| SYS-EV-004 | BMS, Drive and Zone shall execute fault-specific local protection for unavailable critical EV inputs or power faults without Central diagnostic acknowledgement and shall require explicit reinitialization and power checks for recovery. | EV-01/v0.3; 고장별 reaction matrix/응답 budget TBD-12/14; 일괄 즉시 contactor open을 가정하지 않음; TC-EV-002/004 |
| SYS-EV-005 | A single battery-model owner shall update energy and SOC from valid actual model power using a declared loss/load model and simulation clock, preserve energy balance within a fixed tolerance, and expose invalid samples or limit violations. | EV-01/v0.3; command/limit 적분·마찰 회수·이중 집계 금지, capacity/sign/full/empty/오차 TBD-13; TC-EV-005, TC-REG-005 |

## Change control

수치와 logical rate는 M3 timing, M6 simple plant, M7 CARLA mapping, M8 control tuning
증거로 변경할 수 있다. 실패 결과를 그대로 보존하고 결과에 맞춰 threshold를 조용히
바꾸지 않는다. 모든 변경에 아래 행을 추가하고 requirement 문장, profile, ICD,
scenario/test, traceability를 함께 갱신한다. 이전 결과는 이전 revision에 귀속된다.

| Revision / date | 대상 | 변경 / rationale | 영향 / 근거 | Review |
| --- | --- | --- | --- | --- |
| v0.1 / 2026-09-22 | 기존 8개 및 신규 15개 requirement | 사용자 지정 ODD/rate/acceptance와 계층 분리를 M0 계약으로 확정; 기존 SYS-COM-001의 100 ms 예시를 검출 상한으로 정의 | M0 문서 검토; runtime evidence 없음; 전체 traceability/profile | M0 exit review 참조 |
| v0.2 / 2026-10-13 | SYS-SAFE-004 개정, SYS-CTRL-008/009·SYS-SAFE-005 추가 | RG-01 회생제동 포함; zero-propulsive target → 양·음수 motor torque의 zero target; 가용량 기반 배분/실제 회수 에너지 계약 추가 | Owner: project owner; 사용자 범위 결정과 ADR-0011, Result 없음(설계 단계); TC-COM-003 재시험 및 TC-REG-001–005, M1/M2/M4/M6/M7 | 포함 범위 ACCEPTED; 상세 parameter/실행 검증 후속 |
| v0.3 / 2026-10-13 | SYS-COM-003/004·SYS-PERF-002 개정, SYS-EV-001–005 추가 | EV-01 BMS/power/vehicle management 포함, actuator별 bridge → EV 원천/의존 status 보존; 기존 20/50/100 Hz는 유지하고 BMS rate를 별도 결정 | Owner: project owner; ADR-0014, Result 없음(설계 단계); TC-EV-001–005 및 기존 TC-COM/REG/PERF 영향 검토, M1–M7/M9; 당시 다중 Zone 채택은 별도 TBD-15 | 포함 범위 ACCEPTED; 상세 설계/학습자 review PENDING, runtime NOT RUN |
| v0.4 / 2026-10-13 | SYS-ARCH-003 추가; 기존 COM/SAFE/EV peer coverage 연결 | ZON-01 최종 Front/Rear Zone 및 Front 단일 coordinator 채택; 원천 freshness/독립 loss/rejoin 유지 | Owner: project owner; ADR-0015, Result 없음(설계 단계); TC-ZON-001–003, M4/M5/M6/M7/M9/M12; TBD-15 protocol은 남음 | 두 Zone·책임 배치 ACCEPTED; protocol review PENDING, runtime NOT RUN |
| v0.5 / 2026-10-14 | SYS-ARCH-003·SYS-CTRL-008·SYS-SAFE-005·SYS-EV-003 개정 | Front VCU/배분/session/집계→Central 별도 component; Central↔Front/Rear 독립 application 경로. 100 ms/freshness/actual-only/local 보호 유지 | Owner: project owner; 사용자 배치 변경 승인/ADR-0021. 새 topology runtime Result 없음; TC-ZON-001–003, TC-CTRL-001, TC-REG-001–004, TC-EV-001–004, TC-COM-001–005, TC-SAFE-001/002와 M4/M5/M6/M7/M9/M12 재검증 | 배치 ACCEPTED; protocol/학습자 review PENDING, system NOT RUN |

| v0.6 / 2026-10-20 | SYS-COM-002 interface refinement; SYS-COM-004/SYS-SAFE-002/003/ SYS-PERF-003 coverage | DDS integrity TBD→Host owner-wire v1 CRC32C/명시적 route·domain·expiry, 모든 Release ACK 뒤 별도60ms credit/30ms source age; 원래 INIT·arm·composite context·100ms loss 상한·CAN/P05 유지 | Owner: project engineering, 사용자 후속 계약 구현 요청; [ICD](../interfaces/owner-wire-v1.md), RemoteWire/PeerFixture/RemoteLeafTest; M4 Host component, M5 adapter/Target 전체 TC 재시험 필요 | 구현/자동 시험은 component evidence; 학습자·system/Target 수용 PENDING |

향후 행에는 이전 값→새 값, 실험 Result ID(없으면 그 이유), 결정 owner, rationale,
영향받는 test와 재시험 milestone을 반드시 기록한다.

[Traceability](../test-plan/requirements-traceability.md)가 Requirement → Component → Interface →
Scenario/Test → Future Result의 단일 연결점이다. 미결정 parameter는
[roadmap TBD register](../roadmap.md#open-m0-decisions)로 관리한다.

ZON-01에서 SYS-COM-003/004와 SYS-SAFE-002/003의 기존 의무를 독립 Central–Zone 경로에도
적용한다. 문장/revision은 유지하며 TC-ZON-002/003으로 추가 coverage를 연결한다.

M6 Host quiet의 SYS-SAFE-004/TBD-03 현재 모델 상세화는
[M6 physical-response-v1](../interfaces/vehicle-energy.md#physical-response-contract)을 따른다. 기존 loss 검출100ms와
zero-target 선택 요구는 유지하고 실제 토크·제동 응답 시한을 모델/운용 범위로 분리했다.
다른 profile/Target의 물리 수치를 확정하거나 과거 FAIL을 변경하는 개정은 아니다.
