# 프로젝트 상태

## M14 속도 확대

[속도별 결과와 판정](../deploy/m14-results.md) · [시험 조건](test-plan/m14-speed-protocol.md) · [개별 보고서](../deploy/README.md#m14-실측-보고서)

**Host와 Orin NX의 분산 기능 SIL은 20·40·60km/h 직선에서 통과했다.** Host에서 선행차 추종과 감속, 정지 차량, 횡단 보행자, 입력 상실과 곡선 진입을 속도별로 시험했다. 60km/h의 원거리 장애물은 깊이 영상으로 보호를 선택했다. [원거리 RGB 승용차 분류](../deploy/m14-foveated.md)는 저장 영상에서 0/60에서 6/60으로 개선됐지만 급감속 중 26장을 연속으로 놓쳤다.

[20km/h 분산 실시간 SIL](../deploy/m14-1-wall20.md)은 10.20초 정속 제어와 정상 정차, IMU와 통신 상실 후 보호 정지를 확인했다. [정지 차량](../deploy/m14-1-wall-obstacle.md) 앞에 6.15m를 남겼고 [횡단 보행자](../deploy/m14-1-wall-crossing.md)가 차로를 점유하는 동안 종방향 간격은 최소 11.41m였다. [Orin 사후 대조](../deploy/m14-1-wall20.md#통신-단절-후-orin의-사후-전원-대조)에서 Host의 접촉기 개방과 최종 전원 정산을 확인했다. 단절 후 실시간 종료 응답과 장시간 열 안정성은 미결이다.

**[선행차 추종](../deploy/m14-1-wall-tracking.md)은 기능 통과, 엄격한 실시간 판정 미통과다.** [w14lq](media/carla/README.md#20kmh-분산-실시간-주행)는 10초 추종과 정상 정차를 확인했지만 Zone 실행 기록 5건이 누락됐다. 차종 전환 후보는 Host·Orin에서 각각 39/39를 통과했다. 후속 다섯 회차에서 Zone 누락은 0건이었으나 모두 앞차 감속 전에 보호로 전환했다. [보호 전환 당시 화면](media/carla/README.md#계획-복귀와-보호-정차-비교)에서 앞차가 보이는 순간의 검출 상실을 확인할 수 있다.

[40km/h 분산 실시간 SIL](../deploy/m14-2-horizon.md#자세-이력-복사와-실행-대기)은 최고 39.29km/h였다. 계획 804건은 모두 10ms 이내였지만 원거리 보행자 후보의 추적이 끊겨 보호로 전환했다. [물리 주기 누락 2회](../deploy/m14-2-horizon.md#원래-추적-만료와-host-물리-누락의-분리-검증)는 각각 물리 처리와 결과 인코딩 중에 발생했다. [원본 재생](../deploy/m14-2-horizon.md#추적-상실-때-계획의-유효-시간)에서 정지 여유를 확인했지만 기존 명령의 유효 시간을 넘겨 제어할 근거가 없었다. 정속 10초와 정상 정차가 확인될 때까지 60km/h 실시간 주행을 보류한다.

[20·40km/h 장애물 기록 재생](../deploy/m14-obstacle-replay.md)에서 Host와 Orin의 계획 선택이 1,192건 모두 일치했다. 단일 차량 검출로 바뀌어도 급감속에 대응할 수 있도록 속도 추정 상실을 고려한 옵션을 추가했다. 새 옵션은 아직 차량 제어에 채택하지 않았다.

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

- **장시간 운행** — 15분 시험 7회 모두 보호로 전환했다. 최장은 497.680초이며 한 회차는 보호 후 기록 내보내기가 중단됐다. 30분은 미실행이다. [후속 5분 재현](../deploy/m14-learned-refresh.md#5분-재현과-보호-경계)은 영상 지연과 측면 추적 상실로 목표 대역 11.740초와 29.740초에 그쳤다. 위 성공 기록은 각 회차의 소스와 설정에만 해당한다.
- **저속 Learned 장애물과 추종** — [시뮬레이션 시간 시험](../deploy/m13-22-pose-delivery.md#m13-누적-확인-범위)에서 정지 차량·보행자 정차를 확인했다. 별도 4302 기능 시험의 실시간 배율은 0.05168이었다. [선행차 간격 p95 5.300m](../deploy/m14-learned-refresh.md#저속-장애물과-감속-후-추종)와 후기 속도 평균 절대 오차 0.290m/s는 목표 5m와 0.25m/s를 넘었다. 위 M14 Classical 결과는 저속 Learned 검증에 포함하지 않는다.
- **종료와 회귀** — Plant 단절 시험의 독립 감시 기록은 8/9개다. [M13 운영 구성 회귀](../deploy/m13-24-active-endurance.md#회귀와-운영-프로필)에서 Host CTest 1,754개는 통과했다. 기존 ARM64 운영본은 39/42다. [Actual 입력을 30ms로 제한한 격리 후보](../deploy/m13-24-active-endurance.md#30ms-actual-검증을-분리한-운영-후보)는 Host·Orin 각각 44/44를 확인했다. 시험 구성이 다르며 후보의 실시간 주행은 남아 있다.

## 다음 작업

[다음 검증 순서](roadmap.md#후속-단계)는 선행차 추적과 Zone 실행 기록, 40km/h 명령 연속성, 60km/h 관측 거리다. [실행별 자원 측정](../deploy/m14-results.md#실시간-주행의-자원-사용)을 함께 본다.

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
| M13 | [저속 실시간 제어](#m13-저속-실시간-주행)는 5분까지 확인했다. |
| M14 | [속도 확대](#m14-속도-확대)는 실시간 시험과 기능 시험의 적용 범위가 다르다. |

### M7 종료 조건

[시뮬레이션 시간 시험 7건](test-plan/evidence/m7_carla_integrated/simulation-time/README.md)에서 연속 주행·회생·제동·영상·고장 대응을 확인했다. 실시간 운용과 렌더러 안정성은 [별도 검토](archive/implementation-history.md#m7-종료-조건) 대상이다.

### M8 종료 조건

[고정 경로 제어기 시험](archive/milestone-reviews.md#m8)은 모델과 C++의 동등성, 속도·경로 추종, 추진 포화와 정상 정차를 다룬다. [30km/h 영상](media/carla/README.md#30kmh에서-정상-정차)은 이 조건의 동작 예시다.

### M9 기능 범위 마감

[진단 계약](interfaces/diagnostics.md)과 [검증 결과](test-plan/evidence/m9_followup/README.md)는 유한 부하의 Host와 10ms 시뮬레이션에 한정한다. [이후 구조 정리와 회귀](test-plan/evidence/post-m9-refactor/README.md)도 별도로 기록했다.

### 최신 M10 판단

[실제 CARLA 폐루프 2회](test-plan/evidence/m10_simulation_stop_v1/README.md)에서 보행자 정지 요청과 물리 정차를 확인했다. [200ms 장면 수명 실시간 시험](test-plan/evidence/m10_stop_closeout_v1/README.md)과 기능 시험은 [ADR-0128](archive/design-decisions.md#adr-0128)에 따라 구분한다. [M10 실시간 시험 이력](archive/m10-wall-clock-history.md)도 보존했다.
