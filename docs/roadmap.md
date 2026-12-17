# 로드맵과 미결정 항목

현재 판정은 [프로젝트 상태](project-status.md), 실행별 관측값과 재현 방법은 [시험 보고서](../deploy/README.md)에서 관리한다.

## 후속 단계

### M14-1 직선에서 장애물 대응 검증

Host 기능 SIL에서 20km/h로 주행하다가 [정해진 시각에 정차](../deploy/m14-1-straight20.md)하거나 [정지 차량](../deploy/m14-1-stopped-car.md)과 [횡단 보행자](../deploy/m14-1-crossing.md)를 인식해 정차하는 동작을 각각 확인했다. 보행자 시험은 가림이 없는 한 방향 횡단에 한정했다. [정속 선행차 추종](../deploy/m14-1-follow.md)은 앞차 속도에 맞춰 10초간 간격을 유지한 뒤 예약 시각에 정차하는 조건으로 확인했다.

[선행차 감속](../deploy/m14-1-braking.md)에서는 앞차가 멈추자 자차도 정상 정차했다. 두 시드 모두 5.5m 이상 거리를 남겼다.

[카메라 입력과 전방 명령 상실](../deploy/m14-1-protection.md)에서는 보호 선택까지 각각 52.001ms와 1ms가 걸렸다. [Town04 곡선](../deploy/m14-1-curve.md)에서는 10.8km/h를 유지한 뒤 정상 정차했다. [Host와 Orin NX](../deploy/m14-1-distributed.md)로 분산한 직선 주행은 기능 조건을 충족했다. 동기식 실행 배율은 0.063이었다. [별도 실시간 시험](../deploy/m14-1-wall20.md)에서 10초 정속 제어와 정상 정차, IMU 상실과 전용 연결 단절 시 보호 정지를 확인했다. [정지 차량 앞 정상 정차](../deploy/m14-1-wall-obstacle.md)도 확인했다. [횡단 보행자 시험](../deploy/m14-1-wall-crossing.md)에서는 정상 제동과 종료를 확인했다. 감속 선행차 추종, 장시간 열 안정성, 통신 단절 후 최종 전원 확인이 남았다.

### M14-2와 M14-3 속도 확대

1. **40km/h 기능 시험** — [긴 직선의 정상 정차와 카메라 상실](../deploy/m14-2-straight40.md)을 확인했다. [정지 차량과 급감속, 곡선 진입 감속](../deploy/m14-2-interactions.md)도 시드 11에서 통과했다. [앞차 속도를 잃을 경우의 정차 여유](../deploy/m14-obstacle-replay.md)는 저장 입력에서만 확인했다. 다음 폐루프 시험에서 급감속과 정속 선행차를 함께 비교해 불필요한 정차 여부를 확인한다. 가림 후 재관측은 별도 조건이다.
2. **분산 실시간 시험** — [40km/h 자세 이력 처리](../deploy/m14-2-horizon.md#자세-이력-복사와-실행-대기)에서 입력 복사 비용이 줄었다. [상실 전후 재생](../deploy/m14-2-horizon.md#추적-상실-때-계획의-유효-시간)에서 정지 여유는 충분했지만 원래 추적 만료 전에 갱신할 독립 관측이 필요했다. 다음은 연속 노출에서의 재검출과 Host 물리 갱신 사이 21.08ms 공백의 원인을 확인한다. 10초 정속과 정상 제동을 확인한 뒤 입력 상실과 장애물 시험으로 확대한다.
3. **60km/h 기능 시험** — [1km 직선과 120m 깊이 관측](../deploy/m14-3-visibility.md)을 이용해 [단독 주행 두 시드와 카메라 상실](../deploy/m14-3-straight60.md)을 검증했다. [정지 차량과 급감속 선행차에 대한 보호 제동](../deploy/m14-3-protection.md)을 확인했다. [보호 제동 중 횡오차](../deploy/m14-3-protection.md#보호-제동-중-횡오차)를 줄이고 급감속 조건을 두 시드로 검증했다. 다음 과제는 [원거리 RGB 오분류](../deploy/m14-foveated.md)를 줄이면서 저속 검출을 유지하는 것이다. 40km/h 실시간 검증 뒤에 실시간 주행을 확대한다.

### M13에서 이어갈 검증

1. **저속 복귀와 자세 입력** — [새 갱신 조건](../deploy/m14-learned-refresh.md)에서 Classical 복귀 중 자세 결합 지연과 계획 입력 지연을 분리해 줄인다. 늦은 자세를 소급하지 않고 5분 제어와 정상 정차를 다시 검증한다.
2. **장시간 운행** — [약 250m 지점의 Host 물리 지연](../deploy/m13-24-active-endurance.md#경로의-첫-노출과-반복-노출)과 [NX에서 자세를 읽고 전달하는 지연](../deploy/m13-24-active-endurance.md#q의-빈-주기와-classical-복귀)을 분리해 측정한다. 준비 촬영의 효과는 해당 위치까지 도달한 실행끼리 비교한다. 15분 연속 주행과 정상 종료를 확인한 뒤 30분으로 늘린다.
3. **장애물과 추종** — [누락·중복 검출과 갱신 지연](../deploy/m14-1-wall-follow.md)을 현재 깊이와 명령 기한에 맞춰 처리하고, [출발 시점을 맞춘 추종 구간](../deploy/m14-1-wall-follow.md#감속-중-정상-제동-판단)에서 간격과 속도 오차, 감속 후 정상 정차를 확인한다.
4. **종료와 ARM64** — Plant 단절 후 조향 채널 종료와 독립 감시 기록을 확보한다. [ARM64 운영 시험](../deploy/m13-24-active-endurance.md#회귀와-운영-프로필)은 실제 입력이 오래된 경우와 대기 단축을 관찰할 표본이 없던 경우를 구분해 확인한다.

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
