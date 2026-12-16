# M11 Classical Planner와 공통 계획 검증

## 입력과 소유권

`central/planning/classical_planner.hpp`의 `PlanningInput`은 현재와 촬영 시각의
`LocalizationSnapshot`, `MetricScene`, 현재 `AvailableForce`의 읽기 전용 참조를
받는다. `PlanningRoute`는 정해진 경로, revision, 속도 상한, 축거와 차량 외곽을 보유한다.
Planner 입력은 센서 기반 추정·고정 지도·가용력으로 제한한다. 액추에이터 명령과
주행 권한은 기존 Controller 이후의 소유자가 발행한다.

CARLA 10ms barrier에 원본 GNSS/IMU/Wheel을 반영하고, 40ms 전의 2K RGB와 같은 frame의
원본 BGRA Depth를 `MetricWorldModel::ingest`에 넘긴다. Native2kReceiver와 촬영 시각 EKF
pose를 거친 scene은 입력의 원래 barrier 이후에만 공개한다. 장면 변경은 앞선 여러 Native
시간 슬롯에 소급되지 않는다. 영상 추론의 벽시계 소요는 별도로 기록한다.

## 후보와 승인

20Hz `ClassicalPlanner::plan`은 후륜 축 pose를 고정 경로에 투영한다. 곡률·경로 상한과
가용력으로 속도 제약을 계산하고 0.25m 간격으로 제동 상한을 역전파한다. 시간 0~2.0초를
100ms 간격으로 적분해 anchor ego 좌표의 `[x, y, yaw, v]` 21점을 만든다. 타깃은 0.2초의
샘플이다. 위험도는 보수적 정지 요구 거리를 현재 보장 거리와 비교한 0~1 지표다.

원본 track의 가시면을 상대 pose로 조회하고 횡방향 extent, 2σ 위치 불확실성과 가시면에서
외곽까지의 여유를 적용한다. 속도가 검증되지 않은 track에는 class별 속도 한계와 원천 나이를
적용한다. 닫힌 시험 배치에서 현재 Depth 가시면에 완전히 겹치는 단절 검출은 같은 가림으로
묶고 현재 장애물의 경계와 불확실성을 유지한다. 별도 표면 또는 미확인 통로에 해당하는
단절 객체는 보수적 이동 범위를 적용한다. 주행 간격 기준은 1.0m + 현재 속도에 해당하는 1초 거리다. 감속 거리는 0.25초
반응과 원래 scene age 동안의 진행, 현재 보장 감속도에서의 제동 거리를 합한다. Depth가
가려졌으면 최초 미지원 또는 장애물 셀에서 통로를 끊는다. 시간에 따라 외삽한 객체 상태는
측정 범위를 연장하지 않는다.

명목 MKZ 외곽은 후륜 축 기준 앞 3.86m, 뒤 1.20m, 좌우 0.94m다. Depth 관측 범위는
후륜 축 앞 약 4.99m부터이며 기본 지원 폭은 좌우 1.25m다. 등록된 F02 평탄 곡선과 M14-1 직선은
±1.39m의 Depth 지면 표본 두 열을 더해 좌우 1.45m를 확인한다. 추가 열에 지면 증거가 없으면
해당 셀부터 전방 지원을 끊는다. 차량 외곽과 앞쪽 1m 예약 공간은 촬영 시각
ego 좌표에서 검증한다. 정지 거리를 따라 같은 검증을 수행한다. 근거리 사각 적용은
[M11](../../profiles/m11-classical-v1.json)과 [M14-1](../../profiles/m14-straight20-v1.json)의 고정 배치에만 의존한다. 이 경계가
없거나 관측된 범위로 주행과 제동을 입증할 수 없으면 후보를 거절한다.

`central/safety/plan_gate.hpp`의 `PlanGate`는 원본 epoch·clock·frame·시각·sequence,
카메라와 ego ID, 경로·보정·feature revision, anchor 값, current force identity를 다시
검사한다. 속도·가속도·변위·방향, 장면 관측과 차량 외곽의 충돌 여유를 검사한 뒤에만
`ValidatedPlan`을 발행한다. Controller는 원본 scene 만료와 release + 80ms 중 작은 값이
남아 있고 다음 10ms 배분 슬롯을 덮는 승인 계획만 읽는다. 50Hz force governor와 Power
dependency에는 현재의 원본 wheel·BMS/Actual이 계속 필요하다.

## S01 직선의 속도 설정

기본 계획 속도 상한은 2m/s다. Host 기능 시험의 revision `1401`은 Town06_Opt S01의 721개 지점과 1,696kg 차량, 근거리 사각이 비어 있는 고정 배치, [추가 지면 관측](metric-world-model.md)을 요구한다. 이 설정의 목표 상한은 20km/h다. 자세 추정 속도 22km/h는 입력 거부 경계다. Learned 후보는 이 버전의 권한을 받을 수 없다.

제어기는 [정해진 가속 입력](../test-plan/m14-speed-protocol.md#20kmh-직선의-첫-기준-입력)을 상한으로 사용한다. 장애물이 없고 유효한 계획의 첫 1초가 감속하지 않으며 최신 관측 범위 안에 있으면 1초 뒤 속도까지 참조할 수 있다. 가용력에 따른 속도 제한은 계속 적용한다. 승인 시에는 정차 예상 지점과 직진 제동 경로의 차체 외곽을 함께 확인한다. 예약 정차는 단독 주행에만 적용한다. [정지 차량](../../profiles/m14-stopped-car20-v1.json)과 [횡단 보행자](../../profiles/m14-crossing20-v1.json)는 승인된 계획에 `normal_stop`이 있어야 첫 정상 정차 요청을 보낸다. 차량은 네 번 이상 관측하고 속도를 추정해야 정지 대상으로 판단한다. 보행자는 진행 경로에 걸리고 유효한 거리를 얻으면 첫 관측부터 정차할 수 있다.

## 소비와 재사용

승인 궤적의 앞쪽 점을 world 좌표로 복원하여 기존 Pure Pursuit로 전달하며 조향 한계 ±0.3rad와
20ms마다 0.02rad slew를 유지한다. 현재 plan age + 0.1초 샘플과 0.2초 타깃 중 작은 값을
기존 force governor와 SpeedPI에 전달한다. 요청 만료는 계획·scene·현재 의존 입력의 기한을
함께 반영한다. 위험 구간은 기존 NormalStop을 호출한다. StopLease/ACK 이후에는 기존 정차
권한으로 유지하며, Drive 허용을 다시 부여하려면 새 세션이 필요하다.

M11-4는 동일한 원본 입력 경계에서 `m11_classical_replay`를 호출할 수 있다. Online release
기록의 경로와 센서 시각으로 teacher를 재생성하고 `ego[1,12,10]`, `route[1,12,8,4]`,
`objects[1,12,8,18]`과 mask를 만든다. `PositionOnly`에는 속도 mask가 없다. 미래 GT는
별도 평가 로그를 episode/frame으로 join한다. M11-5에서는 Learned 후보도 독립적으로 같은
gate에 제출할 수 있다. 같은 세션의 연속성 검사는 후보 스트림별 gate 상태로 유지한다.
