# 프로젝트 상태

최신 실측 기준은 **2026-12-16**이다.
이 문서가 현재 구현·수용 범위와 다음 작업의 기준이다. 실행 중인 미기록 변경은 완료로 세지 않는다.

## 단계별 현재 판정

**M13은 부분 수용이다.** [최신 Active 검증](../deploy/m13-24-active-endurance.md)에서 Classical과 4302 모두 5분 주행을 통과했다. 아래 M13 행은 각 시점의 실측 범위를 순서대로 기록한다.

| 단계 | 판정 | 근거 |
| --- | --- | --- |
| M0 | 요구·구조 baseline 확정 | [M0 검토](archive/milestone-reviews.md#m0) |
| M1–M2 | 통신·actuator/EV component 기술 검사 완료; 학습자 review 별도 | [M2 검토](archive/milestone-reviews.md#m2) |
| M3 | Host FIFO 기준 사용; 과거 timing 예외·전체 종료 OPEN | [M3 검토](archive/milestone-reviews.md#m3) |
| M4 | Host IO/FIFO component 한정 수용; 전체 NOT CLOSED | [Host 수용](archive/milestone-reviews.md#m4-host) · [종료 검토](archive/milestone-reviews.md#m4) |
| M5 | Central↔Front/Rear 3-process SOME/IP Host FIFO 기능 한정 수용 | [실행 근거](test-plan/evidence/m5_someip_rear_adapter/README.md) |
| M6 | **Host quiet SIL/Python MIL 범위 CLOSED** | [종료 검토](archive/milestone-reviews.md#m6) · [최종 물리 응답](test-plan/evidence/m6_physical_response/README.md) |
| M7 | **시뮬레이션 시간 기능 통합 CLOSED / 실제 wall 실시간 수용 별도 OPEN** | [7개 실제 실행·독립 감사](test-plan/evidence/m7_carla_integrated/simulation-time/README.md) · [ADR-0065](archive/design-decisions.md#adr-0065) |
| M8 | **제어기·고정 fixture 기능 SIL 범위 CLOSED / 전체 Reference·wall·Target 별도 OPEN** | [종료 검토](archive/milestone-reviews.md#m8) · [마감 무결성](test-plan/evidence/m8_closeout/README.md) |
| M9 | **선언한 유한 Host·simulation10ms 기능 범위 CLOSED / wall·Target·장기 운용 별도** | [진단 계약](interfaces/diagnostics.md) · [마감 검증·원본·제한](test-plan/evidence/m9_followup/README.md) |
| M10 | **CLOSED — Simulation-time Functional Integration** · **Wall-clock Real-time Integration — Partial / OPEN, deferred to M12** | [실제 폐루프 기능 시험 2회](test-plan/evidence/m10_simulation_stop_v1/README.md) · [200ms wall-clock 실측](test-plan/evidence/m10_stop_closeout_v1/README.md) |
| M11 | **M11 CLOSED — Simulation-time Functional Integration**. M11-1~5 기능 수용 완료. | [추정 pose](test-plan/evidence/m11_localization_v1/README.md) · [metric scene](test-plan/evidence/m11_metric_world_v1/README.md) · [Classical 폐루프](test-plan/evidence/m11_classical_v1/README.md) · [Learned 독립 평가·shadow](test-plan/evidence/m11_learned_v1/README.md) · [Learned 권한·보호](test-plan/evidence/m11_supervisor_v1/README.md) · [F04 최종 판정](test-plan/evidence/m11_following_v1/README.md) |
| M12 | **부분 수용**. ARM64 native·모델, NX/Host 분산 simulation-time 주행, 실제 Actuation/Actual 및 독립 보호를 검증했다. 저속 카메라·AI Shadow에서 새 실행 연속성 기준을 비교했고, 30초 동일 조건 반복과 장시간 운용은 미수용이다. | [M12 시간 요구와 인수 결과](../deploy/m12-runtime-qualification.md) · [이전 엄격 프로파일](../deploy/m12-render-fence.md) · [RB1 비영상](../deploy/m12-runtime-rebaseline.md) · [R3 원래 판정](../deploy/m12-v3-acceptance.md) |
| M13-0 | **부분 수용**. Host 기록 구성에서 Town04 속도 변경·정차 유지·재출발 및 카메라·AI Shadow 5분 인수를 통과했다. 비영상 15분에서 목표 대역·정상 정차·EndAck를 확인했으나 종료 기록 감사에 미달했다. 영상 15분 시도는 물리 피드백 공개 지연 후 보호로 전환했다. 30분과 AI Active는 미실행이다. | [운영 Runtime](../deploy/m13-operating-runtime.md) · [장시간 검증](../deploy/m13-endurance-runtime.md) |
| M13 wall-clock 운영 | **부분 수용**. 영상 30초 정상 정차·종료와 Host Watchdog 감사를 확인했다. 영상 15·30분의 반복 운행은 미수용이다. Host 공유 영역을 메모리로 옮긴 실측에서 UE 물리 실행이 36~40ms 늦어지는 공백이 남았다. | [실측과 Host 감사](../deploy/m13-host-audit.md) · [이전 운행 결과](../deploy/m13-endurance-runtime.md) |
| M13 분산 SIL | **부분 수용**. Metric Classical 직선, Learned 곡선·선행차 추종과 감속·정지 차량 및 보행자 대응, Classical fallback 및 Learned 재개를 실제 CARLA에서 검증했다. 영상 상실, NX 프로세스 중단 및 Plant 연결 단절에서 보호 정차를 확인했다. Town04의 같은 세션 정차 유지·재출발을 확인했으며, 5분 기능 후보는 목표 속도와 GNSS 이상치 이후 권한 유지에 미달했다. | [기능 시험과 재현](../deploy/m13-functional-sil.md) |
| M13 저속 AI와 실시간 권한 | **부분 수용**. Town04 Classical 60초 기능 시험에서 0.5m/s 정속, 감속, 정차 유지와 재출발 및 20Hz GNSS를 확인했다. 동일 13초 기능 곡선의 RTF는 1.65배였다. 실시간 Classical 권한은 P05를 거쳐 최대 6개 물리 프레임에 적용됐고 연속 주행과 Learned 적용은 미수용이다. | [변경 및 미수용 범위](../deploy/m13-active-runtime.md) |
| M13 권한 인계와 저속 학습 | **부분 수용**. `aim13c7` 권한 교체를 Host와 ARM64에서 재생했다. 4302의 Town04 5분 기능 SIL과 정지 차량·보행자 정상 정차를 수용했다. 실시간 Classical의 실제 이동과 4302의 첫 Learned P05 적용은 확인했고 목표 대역 연속 주행은 미수용이다. | [재생, 실측 및 모델 manifest](../deploy/m13-active-continuity.md) |
| M13.1 실시간 Classical | **30초 반복 수용**. 직선 `s132c`·`s132d`와 곡선 `c132c`·`c132d`에서 각각 목표 대역 유지, 경로, 정상 정차·HV-off·EndAck와 양단 종료를 확인했다. 네 회차에서 보호 전환과 만료 명령 적용은 0건이다. 5분 실시간 Active, Learned 4302의 실시간 연속 이동과 이동 중 fallback은 미수용이다. | [반복 시험](../deploy/m13-1-classical-repeat.md) · [초기 실측](../deploy/m13-1-active-handoff.md) |
| M13.2 실시간 임무 | **감속·정차 유지·재출발 및 이후 30초 수용, 5분 미수용**. 최종 단기 시험에서 Classical 6,733프레임, 24.874m, 정차 유지 300프레임과 정상 종료를 확인했다. 5분 두 회차에서 재출발 후 61.70초·26.02초에 목표 대역 유지가 끝났다. 5회 전체에서 만료 명령 적용은 0건이다. | [실측과 보호 경계](../deploy/m13-2-active-mission.md) · [수치와 원본 해시](../deploy/m13-2-active-mission.json) |
| M13.3 명령 전달 | **단기 수용, 5분 미수용**. 보류한 배정 27건 모두 새 요청으로 다음 배정 시각 전에 명령을 생성하고 세 P05 부모와 물리 적용을 확인했다. 단기 30.07초 통과. 5분 시험은 재출발 후 15.64초에 Supervisor가 추적 상실에 따른 정지 범위 중첩을 확인하고 보호로 전환했다. | [측정과 원본 재생](../deploy/m13-3-active-dispatch.md) · [수치와 원본 해시](../deploy/m13-3-active-dispatch.json) |
| M13.4 측면 구조물 판정 | **원본 기반 재현·단기 수용, 5분 미수용**. 5737번의 기록된 검출과 재현 깊이에서 측면 판정을 확인했다. 실시간에서는 두 번 관측된 차량에 기존 추적 상실 판정을 유지했다. 단기 30.07초 통과. 장기 목표 대역 198.03초, Classical 23,528프레임·108.83m 이후 23998번에서 보호가 적용됐다. | [영상과 인계 분석](../deploy/m13-4-side-surface.md) · [측정값과 해시](../deploy/m13-4-side-surface.json) |
| M13.5 자세 전달 | **변경 후 30초 수용, 5분 미수용**. 먼저 계산된 자세의 물리 원본 수신부터 전송 완료까지 p95가 2.097→0.392ms로 줄었다. 30.08초와 정상 종료 통과. 장기 시험에서 측면 판정이 적용된 장면으로 6프레임을 구동했다. 재출발 후 86.28초에 새 장면이 6.794ms 늦어 보호가 적용됐다. 변경 전 단기 시험의 정차 전환 문제도 남아 있다. | [실측 보고서](../deploy/m13-5-pose-pipeline.md) · [원본 대조](../deploy/m13-5-pose-pipeline.json) |
| M13.6 물리 적용 확인 | **정차 인계 및 30초 수용, 5분 미수용**. 실제 세 P05 원천 일치 확인 후 1.032ms에 첫 StopLease를 발행했다. 재출발 후 30.07초, 정상 정차·HV-off·EndAck와 양단 종료를 확인했다. 5분 시험 최장은 197.03초였다. 마지막 시험은 22,516번의 계획 결정이 0.393ms 늦어 보호로 전환했다. 여섯 회차에서 만료 명령의 물리 적용은 없었다. | [실측 보고서](../deploy/m13-6-physical-handoff.md) · [원본 대조](../deploy/m13-6-physical-handoff.json) |
| M13.7 실시간 Classical | **30초와 5분 정상 주행 및 종료 확인**. 같은 조회에서 자세를 보내는 동안 계획을 계산하고 Host 원본 조회를 분리했다. 5분 회차의 재출발 후 목표 대역은 300.090초·150.152m였고 전체 Classical 이동은 159.724m였다. 보호 전환·만료 적용 0건, 최소 P05 여유 2.829ms, 횡오차 p95 1.72cm였다. 목표 구간 중 403프레임에서 역할별 계획 번호가 달랐다. | [실측과 한계](../deploy/m13-7-concurrent-planning.md) · [원본 대조](../deploy/m13-7-concurrent-planning.json) |
| M13.8 실시간 권한 전환 | **Classical 30초 및 주행 중 시간 초과 전환·복귀 확인, 4302 단독 연속 주행 미수용**. 재출발 3,008프레임에서 서로 다른 부모 요청 0건. 일반 주행 Learned 343/769프레임, 주입 시험 677/1,587프레임. 598번에서 Classical 전환, 631번에서 4302 복귀. 5분은 M13.7 결과이며 변경 후 재시험과 15·30분은 남아 있다. [실측과 실패 내역](../deploy/m13-8-active-handover.md) · [원본 대조](../deploy/m13-8-active-handover.json) |
| M13.9 실시간 Learned 4302 | **차량·경로·정상 정차 4회 통과, 4302 단독 12초 미수용**. 같은 장면에서 Controller 요청과 원래 계획의 여유를 확인하고 추론을 줄였다. 최고 회차의 Learned 적용은 1,742/2,085프레임, 목표 대역 단독 최장은 3.30초였다. 이동 중 Classical 전환 9회와 복귀 9회를 확인했다. 네 번째 실행기는 종료 감사 도중 중단돼 원본으로 재검사했다. | [실측과 판정](../deploy/m13-9-learned-handover.md) · [검증 기록](../deploy/m13-9-learned-handover.json) |
| M13.10 실시간 Learned 응답과 명령 인계 | **차량·정차·종료 6/7회 통과, 4302 단독 12초 미수용**. 같은 장면의 갱신으로 만료가 늘지 않아 보호 정차한 회차를 재생했다. 수정 후 물리 1342번에서 후속 계획의 세 역할을 확인했다. 최종 일반 주행은 2,000/2,203프레임 적용, 이동 중 전환·복귀 각 13회, 단독 최장 2.74초다. 주입 두 회차 모두 전환·복귀를 확인했다. ARM64 운영 진입 36/39다. [실측과 재현](../deploy/m13-10-learned-dispatch.md) |
| M13.11 실시간 Learned 대기 한도 | **4302 단독 12초 미수용**. 수신 순서를 바꾼 중간 회차는 단독 최장 4.09초였다. 최종 일반은 1,979/2,238프레임 적용, 단독 3.18초, 전환·복귀 각 14회였다. 최종 일반·주입에서 이미 대기 한도에 도달한 추론 6·9건을 제출하지 않았다. 주입 시 8.504~8.954ms에 Classical 적용과 129.982ms 후 4302 복귀를 확인했다. ARM64 운영 진입은 36/39다. [실측 및 재현](../deploy/m13-11-learned-timing.md) |
| M13.12 Learned CPU 배치 | **4302 단독 12초 미수용**. 일반 주행에서 실제 적용 2,059/2,191프레임, 93.98%, 이동 중 전환·복귀 각 7회, 단독 최장 4.30초. 시간 초과 주입 뒤 8.21~8.72ms에 Classical 물리 적용, 360.01ms 뒤 4302 복귀. 주입 회차 단독 최장 7.35초. [비교 및 원본 감사](../deploy/m13-12-learned-worker.md) |
| M13.13 Learned 연속 주행 | **4302 단독 12초 통과, 30초 미달**. 30초 재시험은 차량 30.260초, 4302 최장 15.240초, 4,255/4,266프레임 적용(99.74%), 이동 중 전환·복귀 각 1회, 보호 0건. 경로·엄격 시간·정상 종료 통과. 별도 주입 뒤 8.23~8.91ms에 Classical 적용, 약 120ms 후 복귀. [실측과 실패 경계](../deploy/m13-13-learned-continuity.md) |
| M13.14 Learned 입력 준비 | **주입 후 4302 단독 30.060초 통과, 일반 주행 30초 미달**. 주입 회차 4,191/4,203프레임(99.71%), Classical 적용 8.33~8.80ms, 120ms 후 복귀. 일반 5회 중 2회 정상 정차, 2회 추적 상실과 1회 명령 만료로 보호. 일반 주행 단독 최장 24.270초. [실측과 남은 문제](../deploy/m13-14-learned-preparation.md) |
| M13.15 Learned 명령 만료와 입력 전달 | **일반 7회 중 5회 정상 종료, 4302 단독 최장 28.020초로 30초 미달**. 마지막 일반 주행은 2,483/2,495프레임(99.52%), 단독 최장 11.600초였고 Classical 인계 중 보호로 종료했다. 별도 주입은 8.233~8.654ms에 Classical 적용, 120.013ms 후 4302 복귀, 이후 보호로 전체 실패. 8회 통틀어 만료 명령 적용 0건, 같은 계획의 역할별 부모 요청 불일치 1프레임. [실측 및 재현](../deploy/m13-15-learned-renewal.md) |
| M13.16 Classical 복귀와 측면 재검출 | **일반 3회 모두 차량 대역 30초와 정상 정차 통과, 4302 단독 30초는 1회 통과**. 첫 회차 4,246/4,246프레임, 단독 30.080초. 최종 일반 주행은 4,233/4,246프레임, 단독 26.740초. 주입 3회 모두 복귀했고 2회는 후반 보호로 실패했다. 최종 주입은 8.284~8.908ms에 Classical 적용, 120.002ms 뒤 복귀 및 정상 종료. 6회 만료 명령 적용과 역할별 부모 요청 불일치 모두 0건. [판정·재현](../deploy/m13-16-classical-recovery.md) |
| M13.17 분할 RGB 복원과 장면 공급 | **4302 단독 30초는 일반 1/4회, 주입 1/2회 통과**. 일반 b는 4,255/4,255프레임, 30.080초. 최종 주입 f는 4,202/4,214프레임, 복귀 후 30.070초. 정상 종료는 일반 3회와 주입 1회다. d는 연속 검출 후 추적 상실, e는 2284번 장면 승인 지각으로 보호 정차했다. CPU 고정은 철회했고 상단 해시 선계산은 선택 사항이다. [실측·재현](../deploy/m13-17-rgb-restore.md) |
| M13.18 연속 검출과 계획 프로세스 분리 | **4302 단독 30초는 일반 3/4회와 주입 1/1회 통과**. 최종 구성 일반 c·e는 17.240·30.070초, 주입 d는 8.438~8.836ms에 Classical 물리 적용, 120.004ms 뒤 4302 복귀 후 30.080초. 일반 e의 실제 적용은 4,226/4,238프레임. 5회 모두 보호 프레임 0개. 실시간 b에서 두 번 검출된 측면 구조물의 깊이를 재확인하고 정상 종료했다. 프로세스 분리는 선택 사항이다. [판정과 재현](../deploy/m13-18-divider-planning.md) |
| M13.19 카메라 실행 대기와 4302 반복 주행 | **최종 일반 d·e에서 4,251/4,251 및 4,258/4,258프레임 적용, 단독 30.080·30.070초**. 전체 일반 3/5회, 주입 1/1회 단독 30초 통과. 주입 g는 18.386~19.068ms에 Classical 적용, 110.014ms 후 복귀. 이후 IMU 시간 초과에서 다시 복귀했다. 엄격 시간과 정상 종료 6/6회, 정상 물리 26,798프레임 중 만료 적용 0건, 부모 요청 불일치 1건. ARM64 운영 인수 36/39. [실측·재현](../deploy/m13-19-camera-scheduling.md) |
| M13.20 Controller 요청과 UE 적용 직전 인계 | **수정 후 5회 21,185/21,185건 할당. UE 변경 후 3회 13,585개 정상 프레임에서 부모 불일치 0건.** 대기 중이던 출력을 반영해 직전 혼합 부모가 일치한 경우 27건. 여섯 시험의 차량 30초는 6/6, 4302 단독과 엄격 시간은 각각 5/6. e의 물리 주기 누락으로 경로 종합 실패. 최종 f는 4,263/4,263프레임, 30.080초. 전체 만료 적용·보호 0건. Host 1,753/1,753, ARM64 운영 38/41. [실측](../deploy/m13-20-controller-handover.md) · [원본 해시](../deploy/m13-20-controller-handover.json) |
| M13.21 영상 준비와 위치 수신 | **최종 g 차량 30.260초, 4302 단독 24.030초, 실제 적용 4,195/4,216.** 두 번 Classical 전환 후 복귀. b·e·g 엄격 시간 통과. c는 보호, d는 종료 시계 불일치로 감사 실패. 변경 후 g의 시계 936건 일치. 통합 원장이 완성된 네 회차의 정상 16,396프레임은 부모 일치, 물리 처리 중 만료 0건. Host 1,753/1,753, ARM64 운영 38/41. [실측](../deploy/m13-21-input-pipeline.md) · [원본 해시](../deploy/m13-21-input-pipeline.json) |
| M13.22 정산 자세 전달과 계획 입력 순서 | **4302 단독 30.070초·30.060초 연속 달성 후 5분 시험 실패.** 117.420초 유지 후 13444번부터 보호. Host·NX 원본 재생에서 13442 중복 해소. 수정 후 차량 30.280초, 단독 27.810초, 4,241/4,251개 적용, 정상 정차·엄격 시간 통과. 새 입력 순서 선택 조건은 실시간 재시험에서 발생하지 않음. Host 1,753/1,753, ARM64 운영 38/41. [실측](../deploy/m13-22-pose-delivery.md) · [원본 해시](../deploy/m13-22-pose-delivery.json) |
| M13.23 실제 제어 연속성과 4302 단독 운행 | **최종 수정본 30.070초 연속 제어, 단독 21.690초.** 4302 실제 적용 4,215/4,249프레임. Classical 전환·복귀 3/3, 보호와 만료 적용 0건. 경로·엄격 시간·정상 정차·종료 통과. 이전 30초 원본 여섯 건은 연속 제어 6/6, 단독 2/6. 수정 과정의 5분 세 건은 자세 중복 두 건과 장면 공급 공백 한 건으로 실패. 최종 수정본의 5분은 미검증. Host 1,753/1,753, ARM64 운영 38/41. [실측](../deploy/m13-23-active-continuity.md) · [원본 해시](../deploy/m13-23-active-continuity.json) |
| M13.24 Active 5분 | **Classical 재출발 후 300.070초, Learned 연속 제어 300.070초.** 이 5분 시험의 4302 단독 최장은 98.500초, 실제 적용은 31,163/31,246프레임, 이동 중 전환·복귀는 7/7이다. 만료 적용·보호 0건, 정상 정차·HV-off·EndAck 통과. 별도 IMU 중단과 Plant 단절에서 물리 보호 응답을 확인했다. Plant 단절은 전체 종료 증거 미달이다. [실측](../deploy/m13-24-active-endurance.md) |
| M13.24 장시간 운행 | 15분 7회 모두 미통과. 최장 497.680초, 마지막 312.440초. 1회는 보호 후 내보내기가 중단돼 물리 영수증을 진단에만 사용했다. 마지막 자세 순서 수정은 Host·Orin 위치 추정과 Host Classical 승인 재생까지 확인했다. 30분은 미검증이다. Host 1,754/1,754, 운영 ARM64 기존 38/41, 만료 경계 시험 포함 39/42다. [수치와 해시](../deploy/m13-24-active-endurance.json) |

## 최신 M10 판단

**M10 CLOSED — Simulation-time Functional Integration.** 같은 조건의 실제 CARLA 두 실행에서 각각 2K·10Hz 영상 90장과 900개 물리 구간 및 EV 정산을 감사했다. 두 실행 모두 0.535m/s에서 보행자 정지 요청을 받아들였고 최초 영상 만료 약 10ms 후 새 영상으로 정상 제동을 확인했다. 최초 요청 뒤 약 0.728초에 물리 정차했고 60ms 확인, 원래 StopLease/ACK 인계, HV-off와 Complete를 재현했다. [독립 감사와 원본 보관](test-plan/evidence/m10_simulation_stop_v1/README.md)

프로젝트 책임자는 Trial 27을 기록한 `67f31f59`에서 추가 wall-clock 최적화를 종료하고 기능 통합을 독립 판정하기로 했다. M7의 simulation-time 실행과 M8의 NormalStop을 재사용한다. [ADR-0128](archive/design-decisions.md#adr-0128) · [기능 시험](test-plan/evidence/m10_simulation_stop_v1/README.md)

**M10 Wall-clock Real-time Integration — Partial / OPEN, deferred to M12.** 기존 200ms wall-clock 장면 수명과 100ms 처리 목표를 보존한다. 실제 영상 수용과 제동 응답, Trial 21의 최초 원본 만료 뒤 새 장면의 정상 제동, 입력 상실 보호 정차, 같은 차량의 8 ACK 전역 INIT와 새 세션 입력 수용, 6개 클래스 품질, 30초·5분 및 회귀 기록을 유지한다. 같은 조건의 정상 물리 정차·인계·HV-off·Complete 재현 미달은 M12의 플랫폼 배포 및 실시간 통합에서 검증한다. [기존 실시간 시험](test-plan/evidence/m10_stop_closeout_v1/README.md) · [보호와 재가입](test-plan/evidence/m10_source_witness_v1/README.md)

### 기존 wall-clock 실측 이력

[과거 실행과 근거](archive/m10-wall-clock-history.md#기존-wall-clock-실측-이력)

### 이전 100ms 구성과 품질·동시 실행 기록

[과거 실행과 근거](archive/m10-wall-clock-history.md#이전-100ms-구성과-품질동시-실행-기록)

## 현재 구현과 수용 경계

| 영역 | 현재 범위 | 상세 근거 |
| --- | --- | --- |
| 통신·세션 | Central/Front/Rear 3-process SOME/IP, 8-role INIT/Release/RunLease, 원래 source/expiry와 새 Epoch 재가입 | [SOME/IP 계약](interfaces/someip-rear-adapter.md) |
| 모델·제어 | 독립 종방향 MIL, C++ 모델 동등성, 고정 속도·경로 fixture, 방향별 배분 포화 피드백과 정상 정지/HV-off | [M8 종료 검토](archive/milestone-reviews.md#m8) |
| CARLA | 원본 CAN/P05 Actual의 NoDrive 적용, solver work의 단일 EV 정산, simulation-time 기능 | [Plant 계약](interfaces/carla-plant-adapter.md) · [실행 안내](carla-guide.md) |
| 진단 | 원본 검출·인과 ID·보호·Actual·DTC, qualified 복구와 명시적 clear, 재기동/연속성 심사 | [진단 계약](interfaces/diagnostics.md) |
| 기록 보존 | 유한 journal, 비활성 store의 독점 잠금 archive/restore, byte 동일한 이력 복원 | [보존 계약](test-plan/diagnostic-retention-protocol.md) |
| 영상 인지 | 기존 S/640 baseline과 선택형 D-FINE-M960/2K 경계; RGB-only·영상 추적·원래 두 기한·Host 보호 검증 | [영상 계약](interfaces/perception.md) · [2K 수신·보호](interfaces/perception-native-2k-control-v1.md) |

문서 이력과 공통 진단 발행기·감사 decoder를 정리한 뒤의 동등성·회귀 검증은
[M9 이후 구조 정리 근거](test-plan/evidence/post-m9-refactor/README.md)를 따른다.

## 남은 문제와 제한

- Native 4ms와 전체 wall 실시간 성능, 장시간 영상 실행, 전체 Reference ODD·실차·Target 적합성은 미수용이다. 짧은 비영상 wall 시험과 시뮬레이션 시간의 기능 통과는 각각의 조건에 한정된다.
- UE renderer/GC·로딩 중 종료 및 일부 과거 서버 종료 실패의 근본 원인은 남아 있다. M9 지정 서버의 정상 종료가 전체 renderer 안정성을 입증하지는 않는다.
- Metric scene을 쓰는 Classical Planner·temporal learned planner와 온라인 경사/저항 추정은 후속이다. 기존 상태 기반 속도 제안·Supervisor·가용력 governor·PI 경로에는 명시적 SIL 저항값을 사용한다.
- RGB 객체와 2D track은 거리·상대 속도·risk가 아니다. 모델 후보의 개발 성능 개선과 독립 품질 수용을 구분하고 기본 S/runtime640을 유지한다. 늦은 결과·drop·exception·공급 공백은 unavailable이며 가용성 회복만으로 주행 permission을 열지 않는다.
- 기록 보존은 유한 journal·세션별 회수/이관 범위다. 단일 Epoch의 무중단 회전, 디스크 삭제/외부 보존 정책, 전체 매체·실제 전원 차단/캐시 소실 및 다른 kernel의 Clock 운영은 별도 검증 대상이다.
- 과거 M3/M4·DDS/SDK timing·sanitizer 실패와 미채택 후보는 OPEN 또는 당시 판정으로 보존한다. tracefs/perf 접근 제한으로 과거 scheduling 원인을 새로 규명한 것으로 보지 않는다. 기술 검사와 학습자 설명·최종 수용은 별도다.

상세 실패·복구·보류셋 사용 이력은 [통합 이력](archive/implementation-history.md#m10-정리-전-상세-기록),
모델 후보의 선정 근거는 [모델 선정 안내](perception-model-selection.md)를 따른다.

## M7 종료 조건

시뮬레이션 시간 기능 범위는 CLOSED다. 연속 주행·회생/제동·영상·보호와 고장7조건의
[원본 및 독립 감사](test-plan/evidence/m7_carla_integrated/simulation-time/README.md)를 기준으로 한다.
Wall/Target과 전체 renderer 안정성은 별도이며 [당시 종료 검토](archive/implementation-history.md#m7-종료-조건)에 보존한다.

## M8 종료 조건

제어기·고정 fixture 기능 SIL 범위는 CLOSED다. 모델/C++ 동등성, 속도/경로 폐루프,
고정30km/h fixture·추진 포화·정상 정지를 [종료 검토](archive/milestone-reviews.md#m8)와
[마감 무결성](test-plan/evidence/m8_closeout/README.md)으로 확인했다. 전체 Reference·wall·Target은 별도다.

## M12 이력과 M13-0 운영 검증

M13-0은 정차 인계 이후의 피드백과 종료의 최종 프레임 계약을 구현했다. 실행 연속성, 시계 인증, Plant 스트림 공급을 개별 실측으로 검증했다. Zone SDK 종료 확인을 기록 배출에서 분리했고 Rear Drive 명령과 실제 피드백 교체에 원래 권한 안에서 기다릴 수 있는 경계를 적용했다. 비영상 직선과 카메라·AI Shadow 곡선에서 각 5분의 정상 주행·정차·양단 종료를 검증했다. 영상 5분은 추론 노출 3,062쌍이 원본 물리와 일치했다. [운영 시험과 실패 경계](../deploy/m13-operating-runtime.md)

M13에서 기존 simulation-time 기능과 독립 보호의 요구사항·시험·원본 연결을 점검한다. 960×576 AI Shadow 반복 인수는 Central 권한·피드백 교체와 NX 실행 중단의 실제 기능 영향을 확인하는 별도 항목이다. 2K Reference wall-clock과 AI Active 폐루프도 각 조건에서 별도 수용한다. [후속 작업](../deploy/m12-runtime-qualification.md#수용-범위와-후속)

M12-2에서 Orin NX native·모델과 Host CARLA를 연결해 동일 2K·10Hz Reference의
F01·F04를 simulation-time에서 검증했다. M12-2B에서 CARLA의 1ms Plant
호출을 스트림으로 교체했으며, 실제 ARM64 SocketCAN을 통해 구동과 상태
피드백을 확인했다. M960 active 결과가 원래 유효기간 안에 Planner에 도달한
경로와 만료로 인한 보호를 관찰했다. Host의 독립 보호 권한으로 전체 링크
상실 뒤 실제 PhysX 제동·정차를 재현했다. M12-2R에서 NX 여덟 역할의 독립 PID와 실제 통신, Host 바퀴 관측의 NX 50Hz 계산, 분리 시험기의 2ms/4ms 실행을 확인했다. e16은 115개 물리 구간 중 정상 31개, 전진 0.02103m/s였다. 2026-12-04 후속 최종 빌드는 세 회차 모두 실제 0.493m/s와 목표 대역 유지 약 660ms를 기록했다. 두 회차는 정상 정지 인계와 HV-off·Complete를 마쳤고 세 번째는 감속 중 독립 보호로 전환했다. 2,400개 물리·EV 정산과 만료 정상 명령 적용 0건을 확인했다. R2는 PASS, R3 반복 판정은 FAIL이다. 전체 세션 재승인은 OPEN이며 당시에는 M12-3 착수가 R3·R4 통과까지 차단됐다. RB1에서 저속 개발 실측을 열었고 최종 인수는 별도다. [RB1 실측](../deploy/m12-runtime-rebaseline.md) Thor는 가용 이후 비교한다.
[M12-2B 종료 검증 실측과 재현](../deploy/m12-2b-closeout-orin-nx.md)
[200ms Host 프로파일과 실측](test-plan/evidence/m10_stop_closeout_v1/README.md)

구체 산출물과 미결정 항목은 [로드맵](roadmap.md)과 [M12 실행 안내](../deploy/README.md)를 따른다.

## M10 비동기 실행 후속

상태·인지·consumer의 독립 실행 계약은 [비동기 인지 경계](interfaces/perception-async-native-v1.md),
최신 판정은 이 문서 상단, 실행 근거는 [Host 실행 이력](archive/implementation-history.md#m10-host-실행-이력)에 모았다.

## M9 기능 범위 마감

선언한 유한 Host·simulation10ms 기능 범위만 종료했다. [마감 검증](test-plan/evidence/m9_followup/README.md)과
[상세 이력](archive/implementation-history.md#m10-정리-전-상세-기록)을 따른다.

## 이전 milestone 소프트웨어 후속

제동 피드백·저장 오류·세션 이관·실제 CARLA 복구 등 완료 경과는
[통합 이력](archive/implementation-history.md#m10-정리-전-상세-기록)에 보존했다.
