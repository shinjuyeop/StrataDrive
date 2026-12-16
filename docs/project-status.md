# 프로젝트 상태

**M14-3에서 [60km/h 단독 주행과 카메라 상실](../deploy/m14-3-straight60.md)을 Host 기능 SIL로 검증했다.** 전용 직선에서 두 시드의 최고 속도는 59.44km/h였다. 정상 제동으로 69.75m, 입력 상실 후 보호 제동으로 81.42m를 이동해 멈췄다. [정지 차량과 급감속 선행차](../deploy/m14-3-protection.md)를 깊이 영상으로 확인하고 각각 35.72m와 36.62m 앞에서 멈췄다. 기존 운행 범위는 유지한다.

**M14-2 Host 기능 SIL에서 40km/h 직선 주행과 곡선 진입을 확인했다.** [직선 두 시드](../deploy/m14-2-straight40.md)의 최고 속도는 약 39.65km/h였다. 정상 정차에 32.10m, 카메라 상실 후 보호 정차에 37.29m가 필요했다. [정지 차량과 급감속 선행차](../deploy/m14-2-interactions.md) 뒤에 각각 26.46m와 22.30m를 남기고 멈췄고, 곡선에는 8.60km/h로 진입했다.

**M14-1의 20km/h 직선 기능 SIL과 10.8km/h 곡선 시험을 통과했다.** Host에서 정지 차량과 횡단 보행자 앞에 멈췄고, 두 시드에서 선행차를 따라가다 앞차가 감속하자 5.51~5.52m 뒤에 정차했다. 카메라와 전방 명령을 각각 누락시켰을 때는 보호 제동으로 정지했다.

Host와 Orin NX의 직선 분산 기능 SIL은 [20km/h](../deploy/m14-1-distributed.md), [40km/h](../deploy/m14-2-distributed.md), [60km/h](../deploy/m14-3-distributed.md)에서 통과했다. 시뮬레이션 시간은 실제 경과 시간의 각각 0.063배, 0.069배, 0.081배였다. 60km/h는 [조향 변경 후 정상 정차](../deploy/m14-3-straight60.md#조향-변경-후-정상-정차-확인)를 재검증한 수치다. 이 동기식 시험에서는 실시간 주행을 판정하지 않는다.

**별도 [20km/h 분산 실시간 시험](../deploy/m14-1-wall20.md)에서 10.20초 정속 제어와 정상 정차를 확인했다.** 촬영부터 첫 물리 적용까지 p95는 149.20ms였다. IMU 상실과 Plant 통신 단절에 대한 보호 정지를 확인했다. IMU 상실 후에는 마지막 전원 차단과 종료 응답까지 확인했다. 통신 단절 후 상대방의 최종 확인, 실시간 장애물 주행과 40·60km/h 실시간 주행은 남아 있다.

[40·60km/h 명령 상실](../deploy/m14-command-loss.md) · [보호 제동](../deploy/m14-1-protection.md) · [곡선과 회귀](../deploy/m14-1-curve.md) · [선행차 감속](../deploy/m14-1-braking.md) · [정속 선행차](../deploy/m14-1-follow.md) · [횡단 보행자](../deploy/m14-1-crossing.md) · [정지 차량](../deploy/m14-1-stopped-car.md) · [직선 주행](../deploy/m14-1-straight20.md) · [시험 계획](test-plan/m14-speed-protocol.md) · [노선과 거리 계산](../deploy/m14-0-route-study.md) · [다음 작업](#다음-작업)

## M13 저속 실시간 주행

**M13은 부분 수용이다.** Host PC와 Jetson Orin NX를 연결한 CARLA에서 0.5m/s 실시간 주행을 5분간 유지했다. 15분 연속 운행은 통과하지 못했다. [계획 갱신을 앞당긴 구성](../deploy/m14-learned-refresh.md)은 30초를 통과했지만 5분 시험 두 건은 보호 전환으로 실패했다.

[실측 보고서](../deploy/m13-24-active-endurance.md) · [수치와 해시](../deploy/m13-24-active-endurance.json) · [주제별 검증 기록](../deploy/README.md#m13-실측-보고서)

### 실시간 주행에서 확인한 것

Town04_Opt 곡선, 960×576 RGB·Depth, 10ms 물리 주기, 100Hz 제어기 조건이다. 주행 시간은 차량 모델이 목표 속도 대역을 연속으로 유지한 구간만 집계했다. 가속과 정차는 제외했다.

| 시험 | 결과 | 해석 |
| --- | --- | --- |
| Classical | [30.070초](../deploy/m13-8-active-handover.md) 및 300.070초 통과 | 감속·정차 유지·재출발 후 5분간 150.143m를 주행했다. |
| Learned 4302 | 30.080초 및 300.070초 통과 | 30초는 전 구간 Learned를 적용했다. 5분 시험에서는 이동 중 7번 Classical로 전환했고 매번 Learned로 복귀했다. |
| 공통 IMU 입력 상실 | 첫 누락 후 31.161ms에 보호 선택 | 선택 후 206.645ms에 제동압 1MPa에 도달했다. |
| Plant 연결 단절 | 0.063ms에 단절 검출 | 보호 선택 후 208.351ms에 제동압 1MPa에 도달했다. 물리 정차를 확인했으나 종료 기록은 미완이다. |

**5분은 제어가 이어진 시간이다.** 해당 시험에서 Learned를 단독으로 유지한 최장 구간은 98.500초였다. 전체 계획 적용 프레임 중 31,163/31,246개(99.73%)에 Learned를 적용했다. 두 5분 성공 회차 모두 만료 명령 적용과 보호 전환이 없었고, 정상 정차·고전압 차단·종료 확인(EndAck)을 마쳤다. [계획 전환 장면과 속도](media/carla/README.md#실시간-주행-중-계획-전환)

### 남은 문제와 제한

- **장시간 운행** — 15분 시험 7회 모두 보호로 전환했다. 최장은 497.680초이며 한 회차는 보호 후 기록 내보내기가 중단됐다. 30분은 미실행이다. 마지막 [자세 입력 순서 수정](archive/design-decisions.md#adr-0168)은 원본 재생과 단위 시험까지 확인했다. 위 성공 기록은 각 회차의 소스와 설정에만 해당한다.
- **장애물과 추종** — [시뮬레이션 시간 시험](../deploy/m13-22-pose-delivery.md#m13-누적-확인-범위)에서 정지 차량·보행자 정차를 확인했다. 별도 4302 기능 시험에서 시뮬레이션 시간 5분의 실시간 배율(RTF)은 0.05168이었다. 960×576 실시간 장애물 대응은 미검증이다. 선행차 간격 p95 5.300m와 후기 속도 평균 절대 오차 0.290m/s는 목표 5m와 0.25m/s를 넘었다.
- **종료와 회귀** — Plant 단절 시험의 독립 감시 기록은 8/9개다. [M13 운영 구성 회귀](../deploy/m13-24-active-endurance.md#회귀와-운영-프로필)에서 Host CTest 1,754개는 통과했다. ARM64는 만료 경계 시험을 포함해 39/42개로, 기존 실패 3건이 남았다.

## 다음 작업

[속도 확대](roadmap.md#후속-단계)의 다음 과제는 영상 처리와 물리 응답 대기를 줄이는 것이다. 20km/h 실시간 장애물 시험과 장거리 영상의 관측 범위 및 전달 시한을 먼저 검증한다. 60km/h에서 움직이는 대상과 센서가 공통으로 끊기는 상황은 별도로 확인한다.

## 단계별 현재 판정

이전 단계는 각 시험이 다룬 조건에 한해 판정한다. 세부 결과는 [검증 안내](test-plan/README.md)와 [단계별 검토](archive/milestone-reviews.md)에 있다.

| 단계 | 수용 범위와 근거 |
| --- | --- |
| M0–M2 | [요구·구조 기준](archive/milestone-reviews.md#m0)과 [통신·액추에이터·EV 구성요소](archive/milestone-reviews.md#m2)의 기술 검사를 마쳤다. 학습자 검토는 별도다. |
| M3–M5 | [M3 시간 예외](archive/milestone-reviews.md#m3)와 [M4 전체 종료](archive/milestone-reviews.md#m4)는 미결이다. [M4 Host IO](archive/milestone-reviews.md#m4-host)와 [M5 SOME/IP 3개 프로세스](test-plan/evidence/m5_someip_rear_adapter/README.md)는 Host FIFO 조건에 한해 수용했다. |
| M6 | [Host quiet SIL과 Python 모델 시험](archive/milestone-reviews.md#m6)을 마쳤다. [최종 물리 응답](test-plan/evidence/m6_physical_response/README.md)을 확인했다. |
| M7–M9 | [CARLA 기능 통합](#m7-종료-조건), [제어기](#m8-종료-조건), [진단](#m9-기능-범위-마감)을 지정한 시뮬레이션 조건에서 마쳤다. |
| M10 | [영상 인지와 정차](#최신-m10-판단)의 기능 통합을 마쳤다. 실시간 통합은 부분 수용이다. |
| M11 | [위치 추정부터 계획·제어까지](test-plan/m11-functional-protocol.md) 시뮬레이션 시간 기능 통합을 마쳤다. [Learned 권한·보호](test-plan/evidence/m11_supervisor_v1/README.md)와 [F04 추종](test-plan/evidence/m11_following_v1/README.md)을 포함한다. |
| M12 | [Orin NX 분산 실행과 보호](../deploy/m12-runtime-qualification.md)를 부분 수용했다. 해당 구성의 실시간 반복·장기 운용은 미수용이다. |

### M7 종료 조건

[시뮬레이션 시간 시험 7건](test-plan/evidence/m7_carla_integrated/simulation-time/README.md)에서 연속 주행·회생·제동·영상·고장 대응을 확인했다. 실시간 운용과 렌더러 안정성은 [별도 검토](archive/implementation-history.md#m7-종료-조건) 대상이다.

### M8 종료 조건

[고정 경로 제어기 시험](archive/milestone-reviews.md#m8)은 모델과 C++의 동등성, 속도·경로 추종, 추진 포화와 정상 정차를 다룬다. [30km/h 영상](media/carla/README.md#30kmh에서-정상-정차)은 이 조건의 동작 예시다.

### M9 기능 범위 마감

[진단 계약](interfaces/diagnostics.md)과 [검증 결과](test-plan/evidence/m9_followup/README.md)는 유한 부하의 Host와 10ms 시뮬레이션에 한정한다. [이후 구조 정리와 회귀](test-plan/evidence/post-m9-refactor/README.md)도 별도로 기록했다.

### 최신 M10 판단

[실제 CARLA 폐루프 2회](test-plan/evidence/m10_simulation_stop_v1/README.md)에서 보행자 정지 요청과 물리 정차를 확인했다. [200ms 장면 수명 실시간 시험](test-plan/evidence/m10_stop_closeout_v1/README.md)과 기능 시험은 [ADR-0128](archive/design-decisions.md#adr-0128)에 따라 구분한다. [M10 실시간 시험 이력](archive/m10-wall-clock-history.md)도 보존했다.
