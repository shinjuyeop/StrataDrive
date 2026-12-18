# 프로젝트 상태

[단계별 판정](#단계별-현재-판정) · [실시간 추종](#m14-속도-확대) · [저속 장시간 주행](#m13-저속-실시간-주행) · [후속 검증](roadmap.md#후속-단계)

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
| M13 | [저속 실시간 제어](#m13-저속-실시간-주행)는 5분까지 엄격 판정을 통과했다. 15분은 기능·bounded-v1 통과, 복귀·엄격 판정 실패다. |
| M14 | [속도 확대](#m14-속도-확대)는 실시간 시험과 기능 시험의 적용 범위가 다르다. |

## M14 속도 확대

[속도별 결과와 판정](../deploy/m14-results.md) · [시험 조건](test-plan/m14-speed-protocol.md) · [개별 보고서](../deploy/README.md#m14-실측-보고서)

**Host와 Orin NX의 분산 기능 SIL은 20·40·60km/h 직선에서 통과했다.** Host에서 선행차 추종과 감속, 정지 차량, 횡단 보행자, 입력 상실과 곡선 진입을 속도별로 시험했다. 60km/h의 원거리 장애물은 깊이 영상으로 보호를 선택했다. [원거리 RGB 승용차 분류](../deploy/m14-foveated.md)는 저장 영상에서 0/60에서 6/60으로 개선됐지만 급감속 중 26장을 연속으로 놓쳤다.

[20km/h 분산 실시간 SIL](../deploy/m14-1-wall20.md)은 10.20초 정속 제어와 정상 정차, IMU와 통신 상실 후 보호 정지를 확인했다. [정지 차량](../deploy/m14-1-wall-obstacle.md) 앞에 6.15m를 남겼고 [횡단 보행자](../deploy/m14-1-wall-crossing.md)가 차로를 점유하는 동안 종방향 간격은 최소 11.41m였다. [전용 연결 단절 후 독립 관측](../deploy/m14-1-link-power.md)에서 Orin이 실시간 전원 표본과 최종 저장 완료를 확인했다. 원래 연결의 EndAck는 없었다. 네트워크 전체 상실과 장시간 열 안정성은 별도 과제다.

**[20km/h 선행차 추종](../deploy/m14-1-wall-control.md)에서 `w14nf` 한 회차가 기능·bounded-v1·엄격 판정을 통과했다.** [같은 회차의 화면과 그래프](media/carla/README.md#20kmh-분산-실시간-주행)에서 12.96km/h로 달리던 앞차를 10초간 추종하고 감속 후 8.347m를 남겨 정상 정차했다. [후속 두 회차](../deploy/m14-1-wall-control.md#화각-변경-후-추종과-중복-표식)는 보호로 끝났다. 재검출 후보는 원본 계획 8건 재생과 양쪽 77개 시험에서만 확인했다. 운영 채택은 보류한다. [이전 영상](media/carla/README.md#감시-기록이-빠진-비교-영상)은 [Zone 기록 5건이 빠진 w14lq](../deploy/m14-1-wall-tracking.md)에서 얻었다.

[40km/h 분산 실시간 SIL](../deploy/m14-2-horizon.md#지면-관측이-무효로-바뀐-회차)은 미수용이다. 최고 39.582km/h를 기록한 `w14sq`에는 물리 예약 누락 한 건이 있었다. `w14sr`와 `w14su`는 누락과 만료가 없었지만 각각 측면 추적 만료와 전방 지면 무효 후 보호로 전환했다. [보호 제동 기록](media/carla/README.md#권한-상실-뒤-보호-제동)과 정상 제동은 별도로 판정한다. 정속 10초와 정상 정차·종료를 확인할 때까지 60km/h 실시간 주행을 보류한다.

[20·40km/h 장애물 기록 재생](../deploy/m14-obstacle-replay.md)에서 Host와 Orin의 계획 선택이 1,192건 모두 일치했다. 단일 차량 검출로 바뀌어도 급감속에 대응할 수 있도록 속도 추정 상실을 고려한 옵션을 추가했다. 새 옵션은 아직 차량 제어에 채택하지 않았다.

## M13 저속 실시간 주행

**M13은 부분 수용이다.** Host와 Orin NX를 연결한 [5분 시험 `w13nd`](../deploy/m14-learned-refresh.md#실측-수신-시각과-5분-제어)에서는 70ms 카메라와 네이티브 수신기를 사용했다. 0.5m/s Learned 제어를 300.080초 유지하고 정상 정차했다. 기능·bounded-v1·엄격 판정을 모두 통과했다. 별도 [15분 시험](../deploy/m14-learned-refresh.md#900초-속도-대역과-정차-직전-전환을-분리한-s66w13sn)에서는 Learned와 Classical을 함께 적용해 900.070초 동안 목표 속도를 유지했다. 정상 정차, 기능과 bounded-v1을 통과했으며 엄격 판정과 이동 중 복귀 검사는 실패했다.

[실측 보고서](../deploy/m13-24-active-endurance.md) · [수치와 해시](../deploy/m13-24-active-endurance.json) · [주제별 검증 기록](../deploy/README.md#m13-실측-보고서)

### 실시간 주행에서 확인한 것

Town04_Opt 곡선, 960×576 RGB·Depth, 10ms 물리 주기, 100Hz 제어기 조건이다. 주행 시간은 차량 모델이 목표 속도 대역을 연속으로 유지한 구간만 집계했다. 가속과 정차는 제외했다.

| 시험 | 결과 | 해석 |
| --- | --- | --- |
| Classical | [30.070초](../deploy/m13-8-active-handover.md) 및 300.070초 통과 | 감속·정차 유지·재출발 후 5분간 150.143m를 주행했다. |
| Learned 4302 | 30.080초 및 300.070초 통과 | 30초는 전 구간 Learned를 적용했다. 5분 시험에서는 이동 중 7번 Classical로 전환했고 매번 Learned로 복귀했다. |
| 공통 IMU 입력 상실 | 첫 누락 후 31.161ms에 보호 선택 | 선택 후 206.645ms에 제동압 1MPa에 도달했다. |
| Plant 연결 단절 | 0.063ms에 단절 검출 | 보호 선택 후 208.351ms에 제동압 1MPa에 도달했다. 물리 정차를 확인했으나 종료 기록은 미완이다. |

**위 표의 300.070초는 계획 전환을 포함한 제어 시간이다.** 이 시험에서 Learned를 단독으로 유지한 최장 구간은 98.500초였다. 이 회차의 전체 계획 적용 프레임 중 31,163/31,246개(99.73%)에 Learned를 적용했다. 표의 두 5분 성공 회차 모두 만료 명령 적용과 보호 전환이 없었고, 정상 정차·고전압 차단·종료 확인(EndAck)을 마쳤다. [계획 전환 장면과 속도](media/carla/README.md#실시간-주행-중-계획-전환)

### 남은 문제와 제한

- **장시간 운행** — 초기 15분 시험 7회는 모두 보호로 전환했다. 이후 격리 시험 `w13sn`에서 물리 91,738회 중 누락·만료·보호는 없었다. Learned 단독 최장은 44.410초다. 이동 중 대체 1,371회 중 1,370회 복귀했고 마지막 한 건은 세 프레임 뒤 정상 정차로 인계했다. 후륜 4ms 감시에서 두 칸이 비었다. 30분은 미실행이다.
- **저속 Learned 장애물과 추종** — [시뮬레이션 시간 시험](../deploy/m13-22-pose-delivery.md#m13-누적-확인-범위)에서 정지 차량·보행자 정차를 확인했다. 별도 4302 기능 시험의 실시간 배율은 0.05168이었다. [선행차 간격 p95 5.300m](../deploy/m14-learned-refresh.md#저속-장애물과-감속-후-추종)와 후기 속도 평균 절대 오차 0.290m/s는 목표 5m와 0.25m/s를 넘었다. 위 M14 Classical 결과는 저속 Learned 검증에 포함하지 않는다.
- **종료와 회귀** — Plant 단절 시험의 독립 감시 기록은 8/9개다. [M13 운영 구성 회귀](../deploy/m13-24-active-endurance.md#회귀와-운영-프로필)에서 Host CTest 1,754개는 통과했다. 기존 ARM64 운영본은 39/42다. [Actual 입력을 30ms로 제한한 격리 후보](../deploy/m13-24-active-endurance.md#30ms-actual-검증을-분리한-운영-후보)는 Host·Orin 각각 44/44를 확인했다. 시험 구성이 다르며 후보의 실시간 주행은 남아 있다.

## 다음 작업

[후속 시험과 남은 조건](roadmap.md#후속-단계)은 로드맵에서 관리한다. [실행별 자원과 지연](../deploy/m14-results.md#실시간-주행의-자원-사용)을 함께 본다.

## 이전 단계의 검증 근거

### M7 종료 조건

[시뮬레이션 시간 시험 7건](test-plan/evidence/m7_carla_integrated/simulation-time/README.md)에서 연속 주행·회생·제동·영상·고장 대응을 확인했다. 실시간 운용과 렌더러 안정성은 [별도 검토](archive/implementation-history.md#m7-종료-조건) 대상이다.

### M8 종료 조건

[고정 경로 제어기 시험](archive/milestone-reviews.md#m8)은 모델과 C++의 동등성, 속도·경로 추종, 추진 포화와 정상 정차를 다룬다. [30km/h 영상](media/carla/README.md#30kmh에서-정상-정차)은 이 조건의 동작 예시다.

### M9 기능 범위 마감

[진단 계약](interfaces/diagnostics.md)과 [검증 결과](test-plan/evidence/m9_followup/README.md)는 유한 부하의 Host와 10ms 시뮬레이션에 한정한다. [이후 구조 정리와 회귀](test-plan/evidence/post-m9-refactor/README.md)도 별도로 기록했다.

### 최신 M10 판단

[실제 CARLA 폐루프 2회](test-plan/evidence/m10_simulation_stop_v1/README.md)에서 보행자 정지 요청과 물리 정차를 확인했다. [200ms 장면 수명 실시간 시험](test-plan/evidence/m10_stop_closeout_v1/README.md)과 기능 시험은 [ADR-0128](archive/design-decisions.md#adr-0128)에 따라 구분한다. [M10 실시간 시험 이력](archive/m10-wall-clock-history.md)도 보존했다.
