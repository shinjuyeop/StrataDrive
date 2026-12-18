# 로드맵과 미결정 항목

현재 판정은 [프로젝트 상태](project-status.md), 실행별 관측값과 재현 방법은 [시험 보고서](../deploy/README.md)에서 관리한다.

## 후속 단계

### M14-1 직선에서 장애물 대응 검증

1. [중복 검출과 누락 재생](../deploy/m14-1-wall-control.md)에서 `w14lw`의 재관측은 장면 기한보다 18.084ms 늦었다. 실제 복수 차량과 동일 차량의 중복 분류를 분리하고, 관측 근거가 부족할 때는 원래 기한과 보호 선택을 유지한다.
2. [`w14nf`의 추종을 재검증](../deploy/m14-1-wall-control.md#화각-변경-후-추종과-중복-표식)한다. `w14st`의 이전 정상 출력 여섯 개를 보존한 소실 재검사 후보로 시작한다. 실제로 다른 두 차량이 겹칠 때 보호가 유지되는지 확인하고, 10초 추종·앞차 감속·정상 정차·4ms 감시·종료를 한 회차에서 재현한 뒤 운영 채택을 검토한다.
3. [독립 전원 관측](../deploy/m14-1-link-power.md)에서 전용 연결이 끊어진 뒤에도 Orin이 최종 상태를 확인했다. 같은 네트워크를 쓰는 두 연결이 함께 끊길 때의 보호와 사후 대조를 별도로 검증한다.

### M14-2와 M14-3 속도 확대

1. [40km/h 지면 무효](../deploy/m14-2-horizon.md#지면-관측이-무효로-바뀐-회차)의 직전·당시·직후 깊이 영상을 보관한다. 지면 표본과 평면 적합 실패 위치를 확인하고 Host 소비 지연과 분리한다. [측면 재관측](../deploy/m14-2-horizon.md#측면-추적과-승인된-장면의-재계산)과 원래 명령 만료, 10초 정속·정상 제동·종료를 확인한 뒤 입력 상실과 장애물로 확대한다.
2. [60km/h 원거리 RGB 분류](../deploy/m14-foveated.md)와 [깊이 기반 보호](../deploy/m14-3-protection.md)가 입력을 공유한다. 장면 전체가 없거나 만료되면 새 계획이 거부되는 것을 재생으로 확인했다. 다음 단계는 공통 상실 때 독립 보호 선택부터 실제 정지까지의 거리를 기능 SIL에서 확인하는 것이다. 60km/h 실시간 진입에는 40km/h 실시간 통과가 필요하다.

### M13에서 이어갈 검증

1. **저속 복귀와 자세 입력** — [15분 기록](../deploy/m14-learned-refresh.md#900초-속도-대역과-정차-직전-전환을-분리한-s66w13sn)의 IMU 대기 한도와 Classical 전환을 대조한다. 마지막 전환이 정상 정차로 이어졌을 때 복귀 누락과 정차 인계 결과를 따로 기록한다. 정차를 늦추거나 늦은 자세를 소급하지 않는다.
2. **장시간 운행** — `w13sn`에서 후륜 4ms 감시 두 건이 빠진 원인을 깨우기와 실행 대기로 나눠 확인한다. 15분 목표 대역·복귀·정상 종료와 엄격한 감시를 한 회차에서 재검증한다. 30분 확대 전에는 준비 시간까지 CPU 설정과 복원을 보장할 수 있어야 한다.
3. **장애물과 추종** — [감속 후 속도 오차](../deploy/m14-learned-refresh.md#저속-장애물과-감속-후-추종)를 목표 생성과 안전 감속 제한으로 나눠 확인한다. 저속 Learned의 960×576 실시간 정지 차량·보행자 시험은 M14 Classical과 분리한다.
4. **종료와 ARM64** — Plant 단절 후 조향 채널 종료와 독립 감시 기록을 확보한다. [입력 30ms 후보](../deploy/m13-24-active-endurance.md#30ms-actual-검증을-분리한-운영-후보)의 실시간 승인 공백·보호·정상 종료를 확인한 뒤 운영 채택 여부를 정한다.

정상 운행, 유효한 대체 계획으로의 전환, 입력 상실로 인한 보호 정차를 따로 판정한다. 원래 명령의 만료 시각과 독립 감시를 유지한다. 상실 감지 100ms와 보호 선택 후 물리 응답 230ms의 측정 지점은 [시간 요구사항](requirements/timing-requirements.md)을 따른다.

<a id="m9-시작-범위"></a>

이전 계획은 [M9 착수 범위](archive/implementation-history.md#m9-이번-후속-구현), [M11 기능 검증](test-plan/m11-functional-protocol.md), [M12 배포와 실측](../deploy/README.md#m12-배포와-실측)에서 확인한다.

## Open M0 Decisions

기존 TBD ID를 유지한다. 최종 결정 책임은 학습자(project owner)에게 있고 역할 표시는 담당 분야다.
부분 결정은 해당 Host/모델 범위에만 유효하다. 후속 수치·도구·Target 선택까지 CLOSED로 올리지 않는다.

| ID | 결정할 내용 / 담당 | 결정 시점·현재 경계 |
| --- | --- | --- |
| TBD-01 | CAN layout·scaling·Data ID·sequence / 통신 | M1 Host DBC/P05 구현됨. Wire/schema 변경 시 재검증 |
| TBD-02 | 차체·차륜 geometry, 단위·부호·actuation mapping / 모델·interface | M6 모델과 M7 V1 선택됨. 실제 차량 calibration·다른 blueprint는 후속 |
| TBD-03 | actuator 응답·보호·저속 hold·물리 오차 / plant | M6 fixture·M7 가상 EV 범위 결정. OEM·전체 ODD 수용은 별도 |
| TBD-04 | clock·freshness·job/monitor deadline·측정 / timing | M7 기능은 시뮬레이션 시간에 한해 수용했다. M12 저속 실행 조건은 [ADR-0131](archive/design-decisions.md#adr-0131), M13 입력·명령 만료와 보호는 [시간 요구사항](requirements/timing-requirements.md)을 따른다. 다른 속도는 재검증한다. |
| TBD-05 | middleware·격리·bridge/discovery / 통신 | Host와 [NX 분리 ECU](../deploy/m12-2r-orin-nx.md)에서 vSomeIP 3.7.6과 CAN/P05를 검증했다. DDS 제어 경로는 닫혀 있다. 물리 CAN과 실제 차량 네트워크는 별도다. |
| TBD-06 | 배분·충돌/가용성·local protection·DEGRADED / 차량 제어 | M4 component와 M8 고정 fixture의 회생/마찰 전환·차량 응답 검증. 전체 Reference·Target envelope는 후속 |
| TBD-07 | CARLA/UE/client·map/route·tick·fidelity / simulation | 고정 CARLA 소스와 M7 V1, M8 고정 노선의 기능을 검증했다. Town04 실시간 운행은 [실측 범위](project-status.md)로 한정한다. 렌더링 안정성과 다른 노선은 미결이다. |
| TBD-08 | DTC code·debounce·persistence·clear / diagnostics | [진단 계약](interfaces/diagnostics.md)과 [M9 유한 부하 시험](test-plan/evidence/m9_followup/README.md)을 완료했다. 장기 보존·실시간·보드 검증은 별도다. |
| TBD-09 | Jetson board/RAM·platform stack·모델/workload·측정 / compute·AI | [Host 모델 기준](interfaces/perception.md)과 [Orin NX 배포 환경](../deploy/m12-1-orin-nx.md)을 고정했다. 장시간 동시 부하와 다른 보드 간 비교는 남아 있다. |
| TBD-10 | perception/planner shape·history·risk·fallback / AI·safety | [M11 Host 설계](architecture/m11-planning.md)와 [F04 기능 시험](test-plan/evidence/m11_following_v1/README.md)을 바탕으로 [저속 4302 권한과 전환](../deploy/m13-24-active-endurance.md)을 확인했다. 속도별 독립 평가와 전환 검증은 후속이다. |
| TBD-11 | compiler/CI·도구·license, 제어 tuning·transition·반복 / toolchain·control | Host core C++17, SOME/IP C++20. S03 v1 포화 실패와 v2 설정, [제동 피드백 v3 검증](test-plan/evidence/milestone-followup/README.md)을 보존한다. 온라인 저항 추정·운행 조건 확대·도구 변경은 후속이다. |
| TBD-12 | 전원 sequence·INIT/permission·shutdown/복구 / vehicle management | M6 startup/RunLease/stop/HV-off 검증. 실차 LV/충전/Target 반응은 후속 |
| TBD-13 | battery/thermal·limits·efficiency·energy 오차 / 모델 | M6 계수·M7 단일 EV work 정산 사용. Chemistry/OEM 적합성은 미결정 |
| TBD-14 | BMS/EV wire·원천/dependency·hop budget / interface·timing | Host P05·receiver·원천 전달 검증. 다른 kernel/Target clock은 후속 |
| TBD-15 | Central–Zone schema/QoS·queue·INIT/rejoin·배치 / architecture·통신 | Front/Rear, 8개 역할, owner-wire와 [NX 배포](../deploy/m12-2r-orin-nx.md) 범위에서 확인했다. 실제 차량의 재가입과 격리는 별도다. |
| TBD-16 | MBD 도구·solver/sample·공통 vector·numeric tolerance·generator / model·control | Python MIL, 수작업 C++ 동등성과 SimpleVehicle 폐루프를 검증했다. [CARLA 저속](test-plan/carla-speed-protocol.md), [30km/h 곡선](test-plan/evidence/m8_route/README.md), [S01/S03](test-plan/evidence/m8_reference/README.md)은 고정 조건이다. 전체 Reference와 코드 생성 도구는 후속이다. |

M6에서 결정된 수치·소유권과 후속 gate의 상세 구분은 [M6 검토](archive/milestone-reviews.md#m6)에 있다.
수치 변경은 이전/새 값·이유·영향 requirement/ICD/profile/test·결과를 함께 기록한다.
문서/YAML의 `TBD`·`null`을 0·default·disabled로 해석하지 않는다.
