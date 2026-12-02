# 프로젝트 상태

정리 기준·최신 검증: **2026-12-02**.
이 문서가 현재 구현·수용 범위와 다음 작업의 기준이다. 실행 중인 미기록 변경은 완료로 세지 않는다.

## 단계별 현재 판정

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
| M11 | **M11-1 CLOSED — Localization Functional Integration**, **M11-2 CLOSED — Metric World Model Functional Integration**, **M11-3 CLOSED — Classical Planner Functional Integration**, **M11-4 CLOSED — Temporal Learned Planner Functional Integration**. M11-5 **부분 완료 / OPEN**, 선행차 F04 미달 | [추정 pose 폐루프](test-plan/evidence/m11_localization_v1/README.md) · [metric scene](test-plan/evidence/m11_metric_world_v1/README.md) · [Classical 폐루프](test-plan/evidence/m11_classical_v1/README.md) · [Learned 독립 평가·shadow](test-plan/evidence/m11_learned_v1/README.md) · [Learned 권한·보호 실측](test-plan/evidence/m11_supervisor_v1/README.md) |
| M12–M13 | PLANNED / NOT RUN | [로드맵](roadmap.md) |

## 최신 M10 판단

**M10 CLOSED — Simulation-time Functional Integration.** 같은 조건의 실제 CARLA 두 실행에서 각각 2K·10Hz 영상 90장과 900개 물리 구간 및 EV 정산을 감사했다. 두 실행 모두 0.535m/s에서 보행자 정지 요청을 받아들였고 최초 영상 만료 약 10ms 후 새 영상으로 정상 제동을 확인했다. 최초 요청 뒤 약 0.728초에 물리 정차했고 60ms 확인, 원래 StopLease/ACK 인계, HV-off와 Complete를 재현했다. [독립 감사와 원본 보관](test-plan/evidence/m10_simulation_stop_v1/README.md)

프로젝트 책임자는 Trial 27을 기록한 `67f31f59`에서 추가 wall-clock 최적화를 종료하고 기능 통합을 독립 판정하기로 했다. M7의 simulation-time 실행과 M8의 NormalStop을 재사용한다. [ADR-0128](archive/design-decisions.md#adr-0128) · [기능 시험](test-plan/evidence/m10_simulation_stop_v1/README.md)

**M10 Wall-clock Real-time Integration — Partial / OPEN, deferred to M12.** 기존 200ms wall-clock 장면 수명과 100ms 처리 목표를 보존한다. 실제 영상 수용과 제동 응답, Trial 21의 최초 원본 만료 뒤 새 장면의 정상 제동, 입력 상실 보호 정차, 같은 차량의 8 ACK 전역 INIT와 새 세션 입력 수용, 6개 클래스 품질, 30초·5분 및 회귀 기록을 유지한다. 같은 조건의 정상 물리 정차·인계·HV-off·Complete 재현 미달은 M12의 플랫폼 배포 및 실시간 통합에서 검증한다. [기존 실시간 시험](test-plan/evidence/m10_stop_closeout_v1/README.md) · [보호와 재가입](test-plan/evidence/m10_source_witness_v1/README.md)

### 기존 wall-clock 실측 이력

M10의 2K·10Hz Host SIL 전용 프로파일은 인지 처리 목표 100ms와 원본 장면의 최대 나이 200ms를 구분한다. 이전 실측의 동일한 127개 제어 주기를 재생했을 때 물리·시각 증명과 기한이 모두 유효한 주기는 100/150/200ms에서 각각 7/36/65회였다. 20ms 제어 주기의 새 정지 요청은 현재 차량 상태와 원본 장면 기한에 묶인다. 기존 NormalStop의 요청 나이 50ms·최대 수명 80ms와 별도 통신·감시·보호 계약을 적용한다. [시간 요구사항](requirements/timing-requirements.md) · [ADR-0127](archive/design-decisions.md#adr-0127--m10-host-sil-보행자-정지-의도와-원본-영상-기한)

첫 200ms 실측은 같은 차량의 두 세션에서 각각 약 0.52m/s·0.29m 주행 후 보행자를 수용했다. 각각 요청을 4회 발행했고 두 번째 세션에서는 새 노출로도 갱신했다. 연결된 정상 명령에서 나온 Actual은 토크 300Nm·압력 0Pa에 머물렀다. 두 세션 모두 보호가 토크를 0Nm로 낮추고 압력을 1MPa로 올려 정차했다. 두 번째 실측은 첫 주행부터 유효 공급을 감시했으며 다음 노출의 결과가 직전 취득 후 243.84ms에 도착해 속도 기준을 채우기 전에 보호했다. [두 세션의 인과 감사](test-plan/evidence/m10_stop_closeout_v1/trial-01/response.json) · [시험별 결과와 원본](test-plan/evidence/m10_stop_closeout_v1/README.md)

03에서 장면 취득 간격 중앙값은 100.04ms, p95는 149.98ms였다. 검출 처리 281건 중 279건이 100ms 안에 완료됐다. 실제 제어 105주기 중 77주기에서 두 장면 증명과 기한을 충족했다. 두 세션에서 직전 취득부터 다음 결과 수신까지 각각 228.85ms·219.36ms가 걸려 저속 진입 전에 보호로 전환했다. 정상 제동·정차·전원 차단·Complete와 동일 조건 재현이 미달이므로 **M10 Host SIL은 부분 완료**다. 기존 6개 클래스 품질 및 5분 측정은 해당 구성의 근거로 보존한다. [새 공급 공백 원본](test-plan/evidence/m10_stop_closeout_v1/trial-03/gaps.json) · [물리 판정](test-plan/evidence/m10_stop_closeout_v1/trial-03/physical.json)

12월 1일의 05·06은 30초 동안 두 Python 프로세스의 자동 순환 수집을 미뤄 렌더러 전송 호출→콜백의 최댓값을 152.75ms에서 9.79ms로 줄였다. 기록용 RGB 해시를 주행 후 계산한 06은 검출 처리 p95가 55.32ms에서 46.81ms로 감소했다. 원본 취득→다음 검증 결과 수신은 두 세션에서 204.04ms·208.95ms로 이어졌고, 200ms 장면 만료로 보호를 선택했다. 정상 정지 요청은 0건이었다. 정상 제동과 정차 재현은 OPEN이다. [후속 실측](test-plan/evidence/m10_stop_closeout_v1/README.md#후속-원본-진단)

08의 공통 20Hz 시각표는 실제 연속 취득 간격 p95를 06의 109.93ms에서 100.21ms로 줄였다. 같은 차량이 0.534m/s·0.297m에서 검증된 보행자를 수용하고 정지 요청을 네 번 발행했다. 새 장면은 이전 원본 만료 1.164ms 전에 수신됐고, 다음 20ms 제어 예정 시각은 만료 11.830ms 뒤였다. 기존 Drive 허가가 만료돼 보호 제동으로 정차했다. 정상 제동 Actual·정차 인계·Complete는 미달이다. 07의 최초 Rear Zone 정상 구동 명령 만료는 별도로 기록했다. [장면과 제어 갱신 실측](test-plan/evidence/m10_stop_closeout_v1/README.md#장면-조회콜백-동시-개선)

12는 0.531m/s·변위 0.294m에서 보행자를 받아들이고 정상 정지 요청 후 76.825ms에 실제 압력 50kPa와 토크 290Nm를 확인했다. 두 번째 장면으로도 요청했지만 기존 Drive 허가가 만료돼 보호 제동으로 정차했다. 13에서는 새 장면을 이전 만료 7.682ms 전에 수용하고 Vehicle Management를 그 1ms 뒤에 실행했다. 기존 BMS 전원 요청 확인의 기한이 새 Drive 허가를 제한했다. 두 실행 모두 30초 물리 6,000구간에서 감시 누락·지연 및 적용 중 권한 만료가 0건이었다. 정상 정차·인계·HV-off·Complete와 동일 조건 완주 2회는 미달이다. [12의 정상 제동](test-plan/evidence/m10_stop_closeout_v1/trial-12/response.json) · [13의 BMS 확인과 Drive 허가](test-plan/evidence/m10_stop_closeout_v1/trial-13/renewal.json) · [최신 판정](test-plan/evidence/m10_stop_closeout_v1/README.md#현재-판정)

14는 콜백의 BGRA 복사를 빼고 CARLA 원본의 수명을 추론·기록 작업이 끝날 때까지 유지했다. 콜백→추론 제출 p95는 6.42→0.12ms였다. 0.527m/s·0.290m에서 첫 요청 후 63.875ms에 48kPa·290.5Nm를 확인했다. 다음 장면은 이전 만료 10.969ms 전에 도착했으나 검출 완료가 직전 제어 예정 시각보다 3.463ms 늦었고, 다음 제어는 만료 뒤였다. 6,000 물리 구간을 감사했고 저장 영상에서 검출 299건을 다시 실행해 모두 일치했다. 첫 원본 만료를 넘긴 제동 유지와 정상 정차 완주는 여전히 미달이다. [14의 결과](test-plan/evidence/m10_stop_closeout_v1/README.md#카메라-콜백과-권한-갱신-여유)

15는 인지 조회와 차량 제어·Vehicle Management 위상을 맞추고, Power 슬롯을 관리 슬롯 3ms 뒤에 배치했다. 500µs 서비스에서 후속 Rear 명령 도착이 기존 명령의 만료보다 51.275µs 늦었다. 250µs 서비스를 사용한 16은 벽시계 실행 감시로 8개 물리 구간 뒤 중단됐다. 같은 설정의 18은 물리 6,000구간과 감시 150,920슬롯을 기록했고 누락·지연·물리 적용 중 만료는 0건이었다. Drive 허가 발행→처리 p95는 0.515→0.248ms였다. [15·16·18의 실측](test-plan/evidence/m10_stop_closeout_v1/README.md#인지제어power-위상과-메시지-전달)

18에서 최고 정상 속도는 0.491m/s였고 보행자 정지 요청은 0건이었다. 새 Drive Actual에 앞선 배분이 21.078ms 된 바퀴 관측의 30ms 기한을 받아 명령을 발행했다. 이 명령 만료로 보호를 선택할 때 상위 Drive 허가에는 12.501ms, 검증된 원본 장면에는 109.589ms가 남아 있었다. 전체 검출 299건은 제출 후 100ms 안에 완료됐고 일반 배치 재실행과 모두 일치했다. 후속 검증은 바퀴 관측과 Drive 명령 갱신의 배치를 함께 다룬다. [18의 바퀴 관측과 Drive 기한](test-plan/evidence/m10_stop_closeout_v1/README.md#18의-바퀴-관측과-drive-명령-만료)

19는 Drive 실행만 앞당겼을 때 기존 명령과 Actual로 전체 물리 구간을 덮지 못한 대기가 늘었고, HV 의존 관측의 50ms 기한을 넘겨 물리 감사에서 탈락했다. 20은 세 액추에이터의 기존 시각표를 복원하고 명령이 살아 있는 경우에만 짧게 새 바퀴 관측을 기다리는 배분 정책을 추가했다. 0.525m/s에서 첫 요청 75.412ms 뒤 정상 압력 49kPa를 확인했다. 20·21에서는 이 배분 보류가 발생하지 않았다. [19·20 원본과 회귀](test-plan/evidence/m10_stop_closeout_v1/README.md#새-바퀴-관측과-power-확인을-기다리는-배분)

21은 공통 제어 위상 4ms에서 0.532m/s·변위 0.296m로 접근 중 보행자를 수용했다. 세 원본으로 정지 요청 13건을 발행했고, 두 번째 원본의 정상 압력 49kPa·토크 290.3Nm를 첫 원본 만료 14.255ms 뒤 실제 물리 구간에 적용했다. 이후 새 영상의 검출 완료와 수신은 세 번째 원본의 만료보다 각각 0.223ms·4.347ms 늦었다. 기존 Drive 명령 만료로 보호 정차했으므로 정상 물리 정차·60ms 확인·인계·HV-off·Complete의 동일 조건 두 번 재현은 OPEN이다. 6,000개 물리 구간의 감시 누락·지연·적용 중 권한 만료는 0건이었다. [21의 정상 제동과 마지막 공급 공백](test-plan/evidence/m10_stop_closeout_v1/README.md#21의-첫-장면-만료-이후-정상-제동)

22는 21과 동일한 동결 해시에서 보행자를 수용했으며 첫 원본으로 정지 요청 두 건을 냈다. 렌더러가 예정 시각보다 117.253ms 늦게 다음 장면을 받아 연속 원본 취득 간격이 195.100ms로 벌어졌다. 새 검출은 이전 만료 79.025ms 뒤에 완료됐다. 정상 압력 증가가 나오기 전에 보호가 선택됐고 899.825ms 뒤 정차했다. 첫 원본 만료 후 정상 제동의 실측은 21의 한 번이며, 22에서는 재현하지 못했다. [22의 장면 공백과 보호](test-plan/evidence/m10_stop_closeout_v1/README.md#22의-동일-설정-재시험)

23~26에서는 렌더러의 잠금 대기, 카메라 시작 위상, 배분 시각표, 메일박스 대기를 차례로 바꿨다. 24의 검출 299건 모두 지정된 카메라 예정 슬롯에 연결됐다. 25에서 배분 슬롯이 관리 슬롯과 같아졌고, 허가 발행이 슬롯보다 앞섰다는 거부는 0건이었다. 26의 초기 검출 영상 7장에서 장면 제공→사용 중앙값은 25의 49.479ms에서 0.426ms로 줄었다. 0.524m/s에서 첫 정상 압력 49kPa가 요청 63.477ms 뒤 물리에 적용됐다. 후속 Front 명령 처리는 기존 명령 만료보다 16.055µs 늦었다. [23~26 시간과 원본](test-plan/evidence/m10_stop_closeout_v1/README.md#렌더러-시작-위상과-10ms-배분-시각표)

27의 125µs 메시지 서비스에서는 Drive 허가 발행→Leaf 처리 p95가 0.124ms였다. 이 실행의 다음 장면은 전체 및 영역 검출 시간이 길어져 기존 원본 만료 8.189ms 뒤에 완료됐다. 새 장면으로 갱신된 요청은 0건이고 차량은 보호 정차했다. 물리 6,000구간과 감시 150,870슬롯에서 누락·지연·적용 중 권한 만료는 0건이다. 동일 조건의 정상 정차·인계·HV-off·Complete 완주 두 번은 OPEN이다. [27의 메시지 전달과 마지막 검출](test-plan/evidence/m10_stop_closeout_v1/README.md#27의-125µs-메시지-전달과-남은-공급-기한)

### 이전 100ms 구성과 품질·동시 실행 기록

2560×1536·10Hz 목표 Host SIL에서 같은 차량의 주행 제어기가 보행자 정지 요청을 두 세션에서 수용했다. 05 시험의 취득 후 수용 확인 시각은 91.938ms와 96.413ms였다. 첫 입력이 만료돼 정지한 뒤 같은 actor·물리 세대에서 8개 ACK로 새 전역 INIT를 마쳤고, 정상 구동 토크 135Nm와 속도 0.0508m/s를 기록한 뒤 새 보행자 결과를 수용했다. 두 정지는 보호 제동으로 확인했다. 두 세션 모두 원본 기한 안에 해당 정상 정지 명령에서 유래한 물리 Actual은 0건이었다. 30초 물리 6,000구간과 native 서비스 60,004회를 정확히 재생했다. [양쪽 세션의 수용과 반응](test-plan/evidence/m10_witnessed_stop_v1/trial-05/response.json) · [등록 조건과 실패 이력](test-plan/evidence/m10_witnessed_stop_v1/README.md)

렌더러 상한만 120에서 240으로 올린 06 시험에서는 기한 내 보행자 결과 257건이 도착했다. 유효한 장면을 보유한 제어 주기에는 아직 정상 주행 권한이 없었고, 1.171초에 별도 제어 보호가 동작해 정상 정지 수용은 0건이었다. 실제 제어·재가입 근거는 05의 상한 120 조건에 둔다. [06 제어 주기](test-plan/evidence/m10_witnessed_stop_v1/trial-06/releases.json) · [물리 감사](test-plan/evidence/m10_witnessed_stop_v1/trial-06/physical.json)

기준 커밋 `3c960318`에서는 2K 영상의 보행자 검출 결과를 5ms마다 읽고 원래 물리 장면과 대조했다. 30초 동안 기한 내 도착한 결과는 261건이었다. 상세 장면 대조를 추가한 별도 실행에서는 260건이 제때 도착했고, 실제 20ms 제어 주기 4회에서 원래 장면·골격·재질·등화가 일치하고 100ms 기한도 남아 있었다. 정상 주행 제어 입력으로 수용한 결과는 0건이다. 주행 중 원본 확인 채널을 끊은 실행에서는 2.16ms 후 실제 제어기가 보호를 선택하고 0.97초 후 차량이 정지했다. [실제 수신과 제어 주기](test-plan/evidence/m10_source_witness_v1/README.md) · [보호 시험](test-plan/evidence/m10_source_witness_v1/source-loss/protection.json)

2K 카메라 목표를 20Hz로 높인 두 후보도 비교했다. 첫 후보의 기록 대기열 포화와 CUDA 충돌을 고친 후 실제 17.40Hz로 영상을 수신했고, 검출 465회를 모두 실행했다. 30초 제어 구간에 도착한 결과 463건 중 100ms 안에 도착한 보행자 검출은 4건이고, 실제 주행 제어 시점에 유효한 결과는 0건이었다. 같은 지표에서 10Hz 목표는 실제 9.27Hz, 기한 내 수신 260건, 실제 주행 제어 시점에 유효한 결과 4회였다. 후속 실시간 제어 작업은 2K·10Hz 목표를 사용한다. [카메라·검출·전달 구간 비교](test-plan/evidence/m10_source_witness_v1/README.md#2k-카메라-20hz-비교)

2K Host SIL에서 화면 가장자리에 몸 일부만 보이는 보행자를 검출하도록 후처리를 수정했다. 새 30초 실행의 같은 원본 278장에 대해 이전 검출기는 37장이 비었고 8장에는 박스가 두 개였다. 수정본은 277장에서 한 박스씩 검출했고 한 장에서 놓쳤다. 복구 36장 중 9장은 100ms 안에 실제 native에 도착했다. 전체 기한 내 보행자 수신은 113건이고 제어 수용은 0건이다. 관전자 화면만 끈 앞선 두 실행의 기한 내 보행자 수신은 188건과 122건이었다. [원본 대조·실수신·남은 지연](test-plan/evidence/m10_sensor_viewport_v1/README.md)

30초 Host SIL에서 실제 검출 박스를 native 프로세스에 전달했다. 물리 상태 취득부터 100ms 안에 60건을 읽었고, 이 중 59건에 보행자 박스가 있었다. 상세 계측한 16장 중 한 장은 같은 노출의 골격·재질·등화 대조와 기한 내 수신을 모두 확인했다. 216건은 수신 시점에 만료됐고 실제 차량 제어 수용은 0건이다. 물리 6,000구간의 보호 진입과 슬롯 누락은 0건이었다. [검출 영상·실수신 시각](test-plan/evidence/m10_native_boxes_v1/README.md)

NVIDIA 인터럽트가 처리되는 CPU 9와 제어 CPU 6·14를 분리한 배치에서 **CPU 상한 70% 고정 30초 물리 시험을 통과했다.** 물리 기록 6,000개와 감시 슬롯 150,000개에서 누락·지연·보호 진입이 0건이었다. 렌더러에 연결된 영상 278장 모두 원본 물리 프레임의 네 바퀴 자세와 일치했다. 실제 인지 발행·수용은 0건이다. 장면 취득부터 검출까지 중앙값 91.08ms, 검출 후 첫 제어 조회까지 포함한 p95는 119.47ms였다. [30초 고정 전원 검증과 인지 지연](test-plan/evidence/m10_wall_wheels_v1/README.md#고정-전원에서의-30초-재시험)

2K 센서의 렌더 틱 응답부터 Python 콜백까지는 중앙값 31.11ms였다. 읽기 시작 전 10.54ms, RHI 플러시 3.71ms, GPU 쿼리 대기 6.58ms, 송신 요청 후 콜백까지 8.14ms였다. 기본 창의 30초 물리 기록 6,000개가 정확히 재생됐다. 관찰 창을 줄인 후보는 콜백 중앙값 30.98ms였고, 7.234초에 native 작업이 주기를 놓쳐 보호에 진입했다. 이 누락을 계기로 기본 창에서 제어 대기 시간과 인터럽트 배치를 비교했다. [카메라 구간과 감시기 재현](test-plan/evidence/m10_camera_phases_v1/README.md)

2K 카메라와 RTX 3090을 사용한 30초 동시 실행에서, 장면 취득부터 최종 검출까지 100ms 미만인 영상은 기존 63/278장, 렌더러 상한 120에서 90/278장, 같은 상한에서 중복 영역 재사용을 적용하면 127/279장, 6개 영역 배치 엔진까지 적용하면 144/278장이었다. 배치 실행의 중앙값은 99.2ms, p95는 108.4ms였다. 실제 조회 시각에 전송 지연을 0으로 가정한 유효 조회는 각각 14, 27, 55, 69회(각 1,500회)였다. 배치의 첫 조회까지 p95는 119.5ms다. 세 비교 시험 모두 관측 모드였고 인지 결과 발행과 실제 제어기 수용은 0회였다. [조건별 동시 실행](test-plan/evidence/m10_quality_pipeline_v4/README.md)

기존 평가 장소 11곳의 891장에서 6개 영역 배치 후보는 정검출 1,879건, 오검출 117건, 미검출 77건이었다. 정밀도 94.14%, 재현율 96.06%로 모든 장소의 기준을 통과했다. Town06 도로 13의 버스는 15/15였다. 단일 입력 6개 영역 후보와 비교해 정검출 수는 같고 오검출은 3건 적었다. [배치 후보 품질](test-plan/evidence/m10_quality_pipeline_v4/batch-quality.json) · [기존 6개 영역 평가](test-plan/evidence/m10_quality_views_v3/README.md) · [최초 보류 평가](test-plan/evidence/m10_bus_support_v1/README.md)

[0.5ms 통신 처리 후보](test-plan/evidence/m10_service_half_v1/README.md)가
30초·5분의 실제 동시 실행, 원본 전체 검증, 추가 감사기 8개 재현을 통과했다.
5분의 물리 기록 60000개와 native 호출 599963개가 정확히 재생됐고, 보호 진입·물리 중 만료가
없었다. 독립 watch 1500000 슬롯의 누락·지연은 0이다. 모델 시간 300초에 실제 시간
300.00098초가 걸렸다. 유한 가감속 뒤 대부분 정지 유지한 조건의 결과다.
이전 [HV50/cache V2](test-plan/evidence/m10_hv50_cache_v2/README.md)의 실패는 그대로 보존한다.

| 확인한 문제 | 현재 판단 |
| --- | --- |
| 반복 sudo 입력 | 설치한 전용 70%·30분 자동 복원 도구로 무인 실행 가능 |
| 시작 전 자산 읽기·모델 준비 지연 | 별도 빈 서버 준비, 동일 CUDA 라이브러리 준비, 원본을 보존한 NVMe 자산 배치 구현 |
| 기록 캐시와 GC 중 디스크 읽기 | 닫힌 raw shard를 sync한 뒤 캐시 해제. V2의 GC 4회는 major fault 증가 0, 약 13~17ms. 다른 부하까지 해결됐다는 뜻은 아님 |
| HV 의존 입력 30ms 만료 | 기존 ADR-0066의 명시적 HV50 프로필을 endurance/replay에 연결. source·wheel·Actual·명령 기한은 그대로. 과거 HV30 실패는 그대로 보존 |
| 새 후륜 명령 전달 지연 | 원래 1ms polling의 145770ns 지각을 확인. 0.5ms 후보의 실제 30초·5분은 기존 만료·순차 ACK를 유지한 채 PASS |
| 배포용 영상 서버 비교 | 중앙 장면 지연 약 496ms로 부적합. 기존 source editor 영상 서버로 복귀 |

같은 모델과 원본 픽셀을 유지한 GPU 전처리로 30초·5분 동시 실행을 마쳤다. 5분 동안
물리 기록 60,000개와 native 호출 599,962개가 원본과 일치했다. 관측 슬롯의 누락·지연은
0건이었다. 30초·5분 모두 원본 영상과 추가 검사 8개를 보관본에서 재검증했다.
[GPU 실행 및 판정](test-plan/evidence/m10_cuda_resize_v1/README.md)

원본 보관·검증의 중복 읽기를 줄인 [검증기](test-plan/evidence/m10_archive_stream_v1/README.md)도
전체 파일·영상 해시와 원래 판정을 유지하면서 검증했다.

기존 5분 시험은 owner 4코어/native 1코어/영상 2코어/관측 1코어, 2560×1536,
D-FINE-M960 CUDA, 카메라 목표 10Hz·렌더러 조회 20Hz·MaxFPS60을 사용했다. 최신 30초 시험은 같은 역할별 코어 수에서 배치를 바꾸고 MaxFPS120과 6개 영역 배치를 사용했다.
20Hz 카메라 달성 자체는 종료 기준이 아니다. 원래 100ms 기한과 실제 wall 시간에서의
가용성을 측정한다. 유한 가감속 뒤 정지 유지 시나리오이며 연속 경로 주행 수용이 아니다.

5분 영상 결과의 장면 기준 지연 중앙값은 CPU 전처리 93.97ms에서 GPU 전처리
76.42ms로, p95는 104.12ms에서 84.15ms로 줄었다. 100ms 이상 걸린 결과는
321/2,772개에서 9/2,769개로 줄었다. 다만 새 결과가 그 기한 안에 존재한 시간은
5분의 최대 21.09%였고 최대 공백은 633ms였다. 실제 인지 제어 입력 수용은 0건이다.
[기존 5분 원본 집계](test-plan/evidence/m10_service_half_v1/latency-300s-audited.json) · [GPU 5분 원본 집계](test-plan/evidence/m10_cuda_resize_v1/latency-300s.json)

정지 상태의 두 서버에서 차량 2대와 보행자 1대를 각각 16프레임 관측했다.
뼈대 80개와 재질 슬롯 59개를 포함한 측정값이 일치했고, 실제 카메라 원본 8장의
프레임·시각·픽셀 해시를 확인했다. [정지 장면 비교](test-plan/evidence/m10_visual_inspect_v1/README.md)

움직이는 차량의 물리 처리·정산 400회를 확인했다. 16개 원본 물리 프레임에서 차량은
1.85m 이동했고, 별도 렌더러가 만든 2K 영상 16장을 원본과 연결했다. 완료된 애니메이션 값을
재현했을 때 바퀴 각도 차이는 최대 0.000033°였다. [움직이는 장면 비교](test-plan/evidence/m10_visual_inspect_v1/moving-comparison-03.json)

물리 시뮬레이션에서 주행 중 실제 인지 IPC 연결을 끊으면 네이티브 수신기가 단절을 감지하고
다음 10ms 물리 프레임에서 보호 제동을 적용했다. 두 번째 시험에서 0.429m/s였던 차량과 네 바퀴는
시뮬레이션 시간 0.80초 뒤 정지했고 400회 정산이 완료됐다.
[단절 시험](test-plan/evidence/m10_visual_inspect_v1/transport-loss-02/physical-response.json)

개발·보류 준비는 각 99장 통과했다. 개발 평가 81장에서 D-FINE-M960은 정밀도 82.69%,
재현율 59.93%로 절대 기준 85%·80%에 미달했다. 배경 차량 세 대가 차량 누락 205건을 차지한다.
이 초기 모델은 개발 단계에서 탈락했다. 후속 보행자 정지 입력의 수용·만료·재가입 결과는 위의 최신 M10 판단에 반영했다.
[개발 점수와 비교 실험](test-plan/evidence/m10_fresh_quality_2k_v1/results.md) Jetson별 배포는 M12에서
수행한다. 이 초기 모델 검증의 FAIL을 유지한다.
다른 도로에서 RGB·마스크 432쌍을 새로 수집했다. 기존 학습 전용 자료를 합쳐 D-FINE을 학습하고
독립 검증 자료 315장으로 후보를 선택했다. 개발 영상에서 디코더 학습은 정밀도 98.83%·재현율 63.11%,
승용차 분류층 추가 학습은 83.26%·72.66%였다. 검증 자료로 신뢰도·중복 억제를 선택한 후보는
64.48%·80.90%였다. 이 세 후보는 두 절대 기준을 동시에 충족하지 못했다. [학습·오검출 판정](test-plan/evidence/m10_occlusion_transfer_v1/README.md)

독립 지도에서 학습 264장·검증 384장을 추가했다. 승용차 박스·가림 보정과 버스·트럭 중복 처리 후
개발 장소 90에서 432개 정검출·10개 오검출·102개 누락으로 정밀도 97.74%, 재현율 80.90%를 기록했다.
CUDA ONNX와 PyTorch의 81장 판정이 일치했고, 개발 절대 기준과 YOLOX-S 대비 상대 기준을 모두 통과했다.
독립 검증 두 집단에서도 정밀도 85%·재현율 80%를 넘었다. [개발 후보 및 고정 기록](test-plan/evidence/m10_parking_verifier_v1/README.md)

고정 후보를 보류 장소 101의 81장에서 한 번 평가했다. 정답 129개 중 106개를 맞히고 오검출 2건으로 정밀도 98.15%·재현율 82.17%를 기록했다. YOLOX-S 대비 상대 기준 여섯 항목은 통과했지만 사람 재현율 26/42(61.90%)가 클래스별 최소 70%에 미달해 전체 판정은 FAIL이다. 승용차는 33/33, 근거리 보행자는 3/3이었다. 실시간 제어 수용과 Jetson 성능은 미검증이다. [보류 점수·마스크 재검산](test-plan/evidence/m10_parking_holdout_v1/README.md)

별도 검증 699장에서 놓친 보행자 5건은 모두 가림 장면이었다. 4건은 위치가 맞는 박스의 사람 점수가 낮았고 1건은 박스 위치가 빗나갔다. 점수 기준을 0.60에서 0.35로 낮추면 보행자 1건을 회복하고 사람 오검출이 7건 늘었다. 검증 자료의 30m 이상 보행자는 0건이다. [학습·검증 진단](test-plan/evidence/m10_person_diagnosis_v1/README.md)

원거리·부분 가림 개발 영상을 학습·검증 각 120장 추가했다. 새 검증에서 단독 보행자 14/14를 찾았지만 같은 보행자가 이륜차 뒤에 서면 4/14였다. 사람 점수 보정으로 전체 보행자 검출은 30/46에서 31/46, 사람 오검출은 3건에서 15건이 되어 후보를 기각했다. [짝지은 장면과 개선 후보 평가](test-plan/evidence/m10_person_pairs_v1/README.md)

일대일 대응 후보는 Town02에서 보행자·탑승자 동시 검출이 기존과 같은 3/14여서 기각했다. 별도 Town01 학습 실험에서 원본 영상의 이륜차 주변을 확대하면 동시 검출이 1/14에서 10/14로 늘었다. 확대 후 엄격한 오검출 6건은 모두 평가 크기에 미달한 실제 사람 마스크와 겹쳤다. [후보 검증 및 확대 진단](test-plan/evidence/m10_person_assignment_v1/README.md)

이륜차 중심 확대는 Town02에서 두 사람 동시 검출을 3/14에서 11/14로 늘렸다. 엄격한 사람 오검출이 3건에서 9건으로 늘어 개발 기준을 통과하지 못했고, 9건 모두 최소 폭에 미달한 작은 사람 정답과 일치했다. RTX 3090의 2K 전체 프레임 처리 P95는 42.3ms에서 72.1ms가 됐다. [확대 검증 및 지연](test-plan/evidence/m10_person_zoom_v1/README.md)

이전 실패와 원본은 각 evidence와 [Host 실행 이력](archive/implementation-history.md#m10-host-실행-이력)에 보존한다.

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

## 다음 작업

1. F04 선행차 추종의 감속 요청과 실제 속도 응답을 함께 검증한다. 기준 GRU 4202는 두 seed에서 가용 정지 여유가 부족해 기존 보호를 선택했다. 시험 revision 4203의 관측 기반 디코더도 F04 기준에 미달했다. [실측·원본](test-plan/evidence/m11_supervisor_v1/README.md) · [계획 계약](interfaces/learned-planner.md)
2. M12에서 Orin NX 단독에 동일 Reference를 우선 배포·측정한다. 2K·10Hz 인지에 연결된 wall-clock 정상 물리 정차·인계·HV-off·Complete를 반복 검증한다. Thor 독립 배포와 비교는 장비 사용 가능 이후 수행한다. [200ms Host 프로파일과 실측](test-plan/evidence/m10_stop_closeout_v1/README.md)

구체 산출물과 미결정 항목은 [로드맵](roadmap.md)을 따른다.

## M10 비동기 실행 후속

상태·인지·consumer의 독립 실행 계약은 [비동기 인지 경계](interfaces/perception-async-native-v1.md),
최신 판정은 이 문서 상단, 실행 근거는 [Host 실행 이력](archive/implementation-history.md#m10-host-실행-이력)에 모았다.

## M9 기능 범위 마감

선언한 유한 Host·simulation10ms 기능 범위만 종료했다. [마감 검증](test-plan/evidence/m9_followup/README.md)과
[상세 이력](archive/implementation-history.md#m10-정리-전-상세-기록)을 따른다.

## 이전 milestone 소프트웨어 후속

제동 피드백·저장 오류·세션 이관·실제 CARLA 복구 등 완료 경과는
[통합 이력](archive/implementation-history.md#m10-정리-전-상세-기록)에 보존했다.
