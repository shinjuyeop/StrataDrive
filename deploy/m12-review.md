# M12 독립 엔지니어링 리뷰

2026-12-07 KST · 검토 기준 `8245fca0ead9866f08d209480bd8cf3c60aa1fad` · 프로젝트 책임자 결정안

**제한된 M12-3 성능 실측을 먼저 승인할 것을 권한다.** Orin NX의 여덟 ECU가 실제 통신으로 Host CARLA를 구동하고, 실제 바퀴 피드백으로 정속·경로 추종·정차·전원 종료까지 한 증거가 있다. 12월 13일 목표에 가장 큰 위험은 제어기 이득보다 **정상 권한의 연속 공급, 기록 writer가 운행을 중단시키는 결합, 검증된 속도 밖의 정차 예산, NX 영상의 지연과 품질을 함께 만족하는 경로의 부재**다. 이 문제를 측정할 개발 시험과 최종 합격에 같은 진입 조건을 적용하면 원인 간 비교도 할 수 없다. 원래 M12-0도 시간 목표에 미달한 측정의 산출물을 M12-3에서 받도록 했다. [최초 단계 정의](m12-0-orin-nx.md) · [현재 차단 조건](../docs/project-status.md) · [최종 인수](m12-v3-acceptance.md)

**권고하는 마감 범위**는 Orin NX 저속 비영상 wall 주행·독립 보호의 재현과, 같은 프로젝트의 2K 영상·Localization·World Model·Planner·Controller 분산 simulation-time 기능 증거를 함께 제시하는 것이다. 두 결과에는 각각의 시계, 배치와 권한을 표시한다. 2K 전체 stack 실시간 수용, 동일 actor 재승인, 300초를 포함한 원래 R3/R4의 미충족 조건은 별도 행으로 공개한다. 책임자가 범위 개정을 승인하고 새 필수 시험까지 통과해야 한정 범위의 완료를 선언할 수 있다. [M12-2B 분산 결과](m12-2b-closeout-orin-nx.md) · [R4 보호·재가입](m12-r3-stabilization.md) · [현행 로드맵](../docs/roadmap.md)

장기 목표는 CARLA에서 최고 60km/h의 Host–NX 실시간 자율주행이다. 12월 13일 저속 M13 마감과 분리해, 20·40·60km/h에서 어떤 증거가 있어야 다음 속도로 넘어갈 수 있는지를 [M14 확장 검토](#m14)에 제안한다.

## A. 실제 구현과 검증 수준

검토 시작 시 로컬 main과 origin/main은 기준 커밋과 일치했다. 미커밋 파일은 `docs/test-plan/artifact-storage.md`, `tests/integration/someip/front_adapter.cpp`, `tools/m10_quality_shadow_trial.py` 세 개였다. 특히 main의 fixture 대기는 2.5초, v3에서 사용한 NX 실행물과 로컬 소스는 7.5초다. 실행한 바이너리와 Git 트리의 차이를 반영해 판독했다. 원본 근거의 우선순위는 동일 실행물의 실제 회차, 그 회차의 독립 감사, 단계 보고서 순이다. 12월 4일 상태표의 과거 R3 진행 수치보다 12월 7일 v3 집계를 사용했다. 이 리뷰에서는 보존 파일을 읽고 계산했으며 차량 실행·빌드·학습·판정 변경은 수행하지 않았다. [봉인 해시·fixture 패치 위치·보존 안내](m12-v3-acceptance.md)

| 실증한 경계 | 도달한 결과 | 남은 경계 |
|---|---|---|
| Reference 기능 | M10 Host는 2K 영상으로 보행자 정지·원래 lease 인계·HV-off를 simulation-time 두 회 재현. M11은 EKF, metric scene, Classical/학습 계획, 감독 전환과 보호를 포함한 기능 범위 CLOSED | 장면 200ms wall 유효기간 안에서 같은 기능을 반복하는 NX 전체 스택 |
| NX 분산 기능 | M12-2B A3 실제 F01/F04 각 seed 11·29. 회차별 물리/정산 1,300/1,300 또는 2,300/2,300, sim/wall 0.0485–0.0500배. 이 배치에서는 여러 ECU 역할이 한 프로세스에 있었다 | 동기 barrier의 대기 시간을 wall-time 여유로 전용할 수 없음 |
| NX 분산 wall 제어 | M12-2R R2 PASS. Central·Front·Rear·Steering·Brake·Drive·BMS·Power 각 PID, 별도 NX Plant, Host 단일 물리 writer. R3의 비영상 SpeedPI·Pure Pursuit 경로에서 실측 | v3 전체 R3 FAIL. GPU/영상·F01–F07 동시 실시간 운행 및 열부하 인수 미확립 |
| 고장·복구 | 이전 R4 빌드에서 실제 구동 중 고장 14/14 보호·물리 정차. 별도 NX SimpleVehicle에서 Central/두 Zone/다섯 Leaf 교체와 새 epoch 확인 | 같은 CARLA actor에서 보호 후 새 application·8-role 재승인·재주행은 OPEN. 최종 v3의 신규 14회 결과로 합산할 수 없음 |

근거는 [M10 정차](../docs/test-plan/evidence/m10_simulation_stop_v1/README.md), [M11 최종 F04](../docs/test-plan/evidence/m11_following_v1/README.md), [M12-2B 실행 배치와 수치](m12-2b-closeout-orin-nx.md), [R2 실제 경로](m12-2r-orin-nx.md), [R4 고장별 실측](m12-r3-stabilization.md)에 있다.

### v3 회차별 첫 사건과 실패 분류

분류 번호는 ① 확인된 소프트웨어 결함 ② 실행 환경·자원 한계 ③ 요구 근거 부족 ④ 시험·계측 간섭 ⑤ 범위·선행 조건 ⑥ 원인 미확정이다. 한 회차에 서로 다른 증거가 있으면 함께 표기했다. 첫 오류 이후의 보호·종료 오류만으로 최초 원인을 정하지 않았다.

| 회차 / 기존 판정 | 확인된 사건 | 공학적 판단 |
|---|---|---|
| 최소 lifecycle 20/20, A4 PASS, 8초 직선 3/3 PASS | 최종 Low + NullRHI + EarlyZPass=2로 Town03_Opt 최소 시작·종료 20회. A4 400 물리/solver/EV, actor 제거·설정 복원. short 각각 800프레임·0.610초 대역·정상 인계·모든 프로세스 0 | 최소 lifecycle, 물리 정산, 비영상 단기 주행을 각각 재사용. Low 우회보다 앞선 GC/종료 충돌의 근본 수정이나 영상 renderer 검증은 포함하지 않는다 |
| 30초 직선 long01 FAIL | 11.090초 대역. Rear 슬롯 7490 미실행, 직전 경과 4.136ms / CPU 0.075ms, 감시가 기한 14.3µs 뒤 검출. Host 보호는 검출 후 3.445–3.780ms | 정상 가용성 위반 확인. ② 후보·⑥. CPU 미실행 간격만으로 IRQ, I/O, 특정 writer를 지목할 수 없다. 독립 감시는 작동 |
| long02 PASS / long03 FAIL → **1/3** | long02 30.180초, 정차·HV-off·EndAck 및 durable frame 5363. long03 19.930초 뒤 Central `carla-speed-input`, watchdog fault 기록 0 | long03은 ⑥, 진단 분기가 두 실패를 합치는 것은 ① 관측성 결함. 생성 실패/수용 거부, wheel·parent age·결정 사유를 분리할 대상 |
| 0.5m/s 곡선 curve01 FAIL | 274프레임에 Host `proof publication writer full`, WAL 2/64. 동시간 raw 매체에 외부 삭제 작업 | ④ 직접·② 가능·⑥ stall 원인. publication CSV의 포화가 운행 경로를 닫았다. 삭제가 일으킨 지연량은 미측정 |
| curve02 FAIL / curve03 PASS → **1/3** | curve02 30.180초 대역 및 Complete 후 Power 슬롯 20044 누락, EndAck 미완료. curve03 30.180초 대역·횡 p95 0.0029m·방향 p95 0.093°·완전 종료 | curve02의 경로 추종과 전원 종료 실적은 유효. terminal guard 책임이 끝난 시각까지 검사해야 한다. ⑥, ② 후보. 종료 중 실제 miss를 분모에서 사후 제외할 수 없다 |
| 1.0m/s 직선 FAIL | 30.180초 대역·정상 정차·종료 0/0/0. 추가 감사 오류는 2,897.200ms > 2,500ms 한 건 | ③과 ⑤. 기능 완료와 현재 총시간 성능 미달을 함께 기록. 아래의 단계별 원본 비교 참조 |
| 1.0m/s 곡선·2.0m/s 직선 FAIL | 대역 각각 0초·1.330초. Host `Plant wire writer full`, EndAck 미완료, 보호 tail 포함 각 4,900구간 | ④·②. 해당 writer의 유한 수용 실패는 확정. 속도 자체, WAL 또는 디스크 단독의 결함이라는 근거는 부족 |
| 2.0m/s 곡선 FAIL | 11.151초 대역, 마지막 정상 frame 3871. 기존 권한은 선택 0.318ms 전 만료, 3872에서 보호. Drive fault는 Host 보호보다 18.533–19.174ms 뒤 | 원래 만료에 따른 보호는 요구 동작. 정상 명령 공급 여유 소진은 실제 가용성 문제. ⑥, 후속 Drive HV를 최초 원인으로 볼 수 없음 |
| 300초 최종 NOT RUN | v3 30초 직선·곡선 각 1/3으로 선행 조건 미충족. 이전 후보 endurance31은 정상 대역 56.970초 후 보호, 32,200 정산에도 기존 인수 FAIL | v3는 ⑤. 이전 후보의 측정·실패 및 다른 빌드의 30초 성공을 최종 v3 분자에 넣을 수 없음 |
| 회귀 | native 1,711/1,711, wire 4/4, WAL 6/6, M4 15/16 | M4 논리 trace 회귀는 ① 검사 불일치, 물리 영향 원인은 별도. 전체 green 선언 불가 |

직접 대조한 보존 루트는 `/e/stratadrive-m12-2r-review/final-r3-v3`다. 아래에서 `raw/`, `acceptance/`, `retained/`는 이 루트 기준이다. `acceptance/{short,long,curve}-final.json`, 속도별 `*-final.json`, `m12v3-curve201-interruption.json`, `raw/m12v3-*/trial/native.stderr`, `acceptance/regression/m4.log`에서 회차와 원인을 찾을 수 있다. [v3 판정과 재현 경로](m12-v3-acceptance.md) · [이전 300초 및 종료 사건](m12-lifecycle-endurance.md)

## B. 요구사항 변경 제안표

MUST는 권고한 핵심 범위의 완료 조건, SHOULD는 신뢰성·성능 향상, COULD는 선택 연구다. OUT OF SCOPE는 이번 마감 범위 기준이다. 아래 동사는 **승인 후 적용할 제안**이며 기존 SYS/TC revision과 공식 Result는 유효하다.

| 항목/ID | 기존 기준 | 최초 도입 근거 | 현재 문제 | 제안 | 기대 효과 | 위험 및 영향 | 필요한 검증 | 우선순위 |
|---|---|---|---|---|---|---|---|---|
| M12-3 진입 | R3·R4 전체 통과 | M12-0은 실측→최적화→인수, 2R에서 정상 운행 선행 요구 | 원인 측정도 차단 | **SPLIT** 제한 개발 시험과 M12-5 인수 | 최초 병목을 먼저 비교 | 단기 결과의 과대 해석 | 실행 목적·권한·중단 조건·분모 별도 표기 | MUST |
| SYS-ARCH-002/003, CTRL-001–003 | 독립 Zone·Leaf, 단일 writer, Actual | M0, ZON-01·ADR-0021 단일 차량 배분 | adapter가 원본 metadata 재구성 | **KEEP** 권한과 통신, 변환만 단순화 | 분산 경험·인과성 보전 | 중복 제거 때 stale 부활 | 원본 P05·양단 replay·fault/rejoin | MUST |
| SYS-COM-001–004, SAFE-001–005 | last-valid RX→검출 ≤100ms, 무효 거부·local 보호·INIT | M0 F01–04·RG-01·EV-01 | 감시/물리 정지/로그 시한 혼용 | **KEEP** endpoint별 판정 | 보호 의미 검증 가능 | 보호 선택만 확인하면 제동 미검출 | 실제 토크·압력·차체·재승인 감사 | MUST |
| PERF-002 / 2ms 기회·4ms 감시 | owner별 release+4ms 완료, 독립 감시 | ADR-0033/0034의 Host 실험→0039 감시→R3 확대 | 비필수 출력까지 critical turn을 중단 | **SPLIT** 필수 작업은 2/4 유지, 상세 기록·관리 집계 이관 | miss 원인 분리 | 필수 작업을 빈 heartbeat로 대체할 위험 | 실제 필수 body 완료·누락·직후 보호·전후 CPU | MUST |
| Planner·Controller·Zone·Leaf | M0의 20/50/100Hz, R3 다중 rate | Reference 비교, wheel·actuator·권한 공급 | wake와 제어·발행 횟수 혼동 | **KEEP** 현재 주기, 실제 dispatch·age 명시 | 주기 재조정에 따른 검증 회피 | 같은 주기에도 위상·tail 상이 | 실취득→명령→Actual→apply 연쇄 | MUST |
| HV / EV-002–004 | 취득 30ms·선행 dependency 30ms | EV critical input, M7 fixture, ADR-0066 대안 | 서로 다른 원천에 같은 예산 | **REVISE** 조건부 CARLA 비교 후보만 30/50ms | 파생 지연의 독립 영향 분리 | 최장 20ms 더 낡은 의존 입력 | silent/stale/경계·실제 보호/거리 대조 | COULD |
| grant·부모·2ms reserve·clock / PERF-003 | 원래 expiry, 10+2ms prospective, 50ms 재측정 | R3→clock contract의 교차 장비 유효성 | 다단 전송이 여유 소비 | **KEEP** 먼저 wire→UE 대기와 parent 선택 개선 | 만료 명령 재사용 방지 | 위상 변경도 보호 타이밍에 영향 | 원래 시계 replay·PrePhysics·EndAck | MUST |
| CTRL-008/009·EV-005 / solver | 10ms world·320분할·1ms 적분·단일 EV | M7-1o의 저속 진동, M7-1r work 보존 | per-bin 생산·중복 export | **SPLIT** Reference 320, Runtime 기록부터 축소. 160은 조건부 실험 | 물리 동등성 비용 절약 | signed work·제동·SOC 왜곡 | 동일 Actual로 160/320/640 대조 | MUST 정산 / COULD solver |
| NormalStop / SAFE-002·EV-001 | fixture/인수 2.5초, 제동 5초·확인 60ms·shutdown 2초 | 3-process Host fixture `1145720a`, M8 정차 모델 | 속도·제동거리·종료 단계를 총시간으로 압축 | **SPLIT** 속도별 제동과 인계·HV-off, fixture 생존 상한 | 기능·성능·관찰 실패를 판별 | 관찰 시간만 늘리면 느린 제동 은폐 | 단계별 물리거리·시간·ACK loss·기존 감사 병기 | MUST |
| DIAG-001 / wire·spool·WAL | full wire, per-frame receipt·solver, FULL commit | M9 유한 보존, 2R EndAck·원본 대조 | optional writer full이 Plant를 종료 | **SPLIT** 필수 원장·실시간 proof와 선택 계측 | 정상 가용성·비용 개선 | 누락시 독립 재해석 범위 축소 | 누락 강제·crash prefix·offline full 대조 | MUST |
| 물리 디스크 3개 | v3 WAL/NVMe, wire+spool, raw 보관 분리 | v2 WAL 64/64 | 특정 개발 PC 토폴로지에 종속 | **REMOVE** 디스크 대수를 운영의 필수 요건에서 제외하는 안 | 다른 장비에서 재현 | 경합·writeback 지연 | 동일 부하 1매체/분리 비교, 용량·durable lag·누락 | SHOULD |
| AI-001·PERF-001/002 | 2K RGB+Depth·10Hz·M960, 처리 100ms·전달 40ms·장면 200ms | M10 품질·M11 기능 비교·M12-0 전달 위상 | 1GbE·NX 계산·품질 동시 미달 | **SPLIT** Reference 비교와 NX 후보. 승인 전 shadow | 미달 단계도 계측 | 오검출·거리 누락으로 정지 지연 | 독립 품질·metric 오차·실제 F01/F04/보행자·고장 | MUST 기능 / SHOULD wall AI |
| M4 trace·SDK | 논리/계측/실시간을 함께 인용 | M4 authority 회귀·M5 SDK·M9 split-v1 | 이력 예외와 현재 회귀가 섞임 | **SPLIT** 현재 trace 불일치 조사, Release와 sanitizer별 판정 | 실결함에 집중 | 라이브러리 race 누락 | 변조 가능한 replay와 계측 정상/재시작 | MUST |
| SYS-ARCH-001·PERF·ODD / 확장 | NX·Thor 독립 배포, S01–03, 0–40km/h, 15–20km/h 후속 | M0 보드 비교·M12-0 확장 순서 | 저속 NX 마감과 다른 과제 | **DEFER** Thor·PREEMPT_RT·고속·전체 ODD. 미채택 DDS 내부 qualification은 **OUT OF SCOPE** | NX 결과를 먼저 출고 | 원래 TC-ARCH/ODD 전체는 미검증 | 범위 revision과 잔여 TC 공개 | SHOULD 저속 반복 / COULD 고속 |
| 검증 전략·장기 | 정상 반복·보호·300초·종료 모두 만족 | 지속 운용의 tail·복구·자원 검증 | 일부 성공을 버리거나 보호 tail을 정상으로 셀 위험 | **SIMPLIFY** 한 회차에서 분야별 판정 재사용, 내구성은 별도 | 반복 비용·해석 오류 감소 | 작은 표본으로 희귀 miss를 놓침 | 최종 조합 다회, 300초는 자체 조건에서만 판정 | MUST 유한 반복 / SHOULD 300초 |

도입 근거는 [시스템 요구 개정 이력](../docs/requirements/system-requirements.md), [안전 책임](../docs/requirements/safety-requirements.md), [시간 요구와 ADR](../docs/requirements/timing-requirements.md), [M7 solver 비교](../docs/test-plan/evidence/m7_carla_1o/README.md), [M8 정차 예산](../docs/test-plan/normal-stop-30-contract-review.md), [M12-0](m12-0-orin-nx.md), [R3 시간 계약](m12-r3-timing.md), [clock contract](m12-clock-contract.md)에 연결된다.

### 작업별 시간 계약과 변경 영향

| Owner / 경계 | 필요한 반응과 실제 실행 | 비용·판단 |
|---|---|---|
| NX ECU 8개·Plant | 2ms마다 실행 기회, 해당 release에서 +4ms 완료 시한, 별도 monitor가 결손 검출. 내부 service wake 200µs. 최초 miss 시각·검출·Host 선택·실제 적용을 각각 기록 | M3 최초 Steering body 10ms/완료 5ms, RX 2ms/완료 3ms, BMS 20ms/8ms와 다른 계약이다. R3는 9프로세스 × owner/monitor × 약 500슬롯/s. 매번 제어 출력 갱신을 요구하는 뜻이 아니다 |
| Central·Front/Rear | VM·allocation 각 10ms, permission support 18ms. Zone은 원래 수신·결과·보호를 service turn에서 전달. 정상 motion 배분 기준 100Hz, 매 Zone turn에서 새 명령이 생기지는 않는다 | `long02` 정차 요청 6~5초 전 1초의 NX 원본에서 Central speed 요청 50, Front/Rear command dispatch 100/101, Front Steering의 CAN 명령 수신 100, output publish 300. 이벤트 추가 실행·복수 채널이 만드는 차이이므로 설계 주기와 측정 분모를 별도 보고 |
| Steering·Brake·Drive / Power·BMS | R3 motion body 기본 5ms + 새 명령/센서 이벤트(최소 body 간격 조건), Power 10ms, BMS 20ms. 각 body가 검증된 실제 센서로 Actual 발행. 원래 Reference motion·Zone 10ms. BMS ICD의 request/limit 20ms, power status/permission 10ms, battery state 100ms | 실제 service·P05·제어와 요약 상태 집계를 구분. expiry/보호·전원 게이트는 service마다 검사하고 SOC 표시·진단 export는 비동기로. publish 횟수로 원천 age를 줄일 수 없다 |
| Planner·Controller | Reference Planner 20Hz(50ms)와 Supervisor, Controller 50Hz(20ms). R3 기본은 영상/계획 없이 wheel 기반 SpeedPI, 경로 시험은 NX pose 기반 Pure Pursuit | 목표·곡률 생성과 각 apply의 안전 판단은 별개. Controller wheel age ≤60ms도 최종 바퀴/Actual ≤30ms를 대신하지 않는다. 50Hz/20Hz 변경 근거 없음 |
| Host 물리·actuator·solver | 단일 10ms 절대 격자에서 1ms 응답 적분, 320개 내부 work bin. actuator 지연·slew는 모델 특성. 유효한 P05 Actual·solver 관측을 다음 물리에 결속 | 측정은 시작 간격·skip·apply→취득·active sim/wall·종료 포함 시간을 나눈다. long02 active 1.00006배, 간격 p99 11.384ms, 최대 12.004ms, apply→취득 끝 p99 0.986ms. 320 solver가 writer 포화의 주원인이라는 증거는 없다 |
| 원천·parent·허가 | RX 마지막 유효→loss 검출 ≤100ms. R3 proof age ≤4ms, 3 Actual skew ≤10ms, Actual/wheel·Leaf/parent source ≤30ms, oldest command input ≤70ms, exclusive parent/Leaf expiry. AllowNormal grant/parent source ≤50ms·input ≤70ms, Drive capability source ≤30ms·input ≤70ms. 8 release ACK, 7 endpoint의 같은 60ms credit·10ms 갱신 | 유효 0·unknown·stale 분리. 가장 이른 원천/부모/grant/credit 한계 지배. 새 전송이나 ACK로 만료를 연장하면 입력 상실에 정상 토크를 더 오래 유지할 수 있다 |
| Host–NX clock·staging | 4 timestamp, 양 끝 monotonic, 세대별 ±1,200ppm 가정·50ms 갱신(명목 한쪽 성장 60µs). 폭 ≤4ms·최종 성공 후 1초 미만. 이전 기한의 최초 Host cap은 단축만. Host staging에서 다음 10ms 전체+2ms와 불확실도, PrePhysics에서 실제 exclusive expiry 재검사 | 고정 offset은 drift에서 갱신이 거부돼 실제 1초 만료. 독립 330.002s/305.001s 및 50ms 자료, long02 968/968·최소 선택 여유 1.983ms. 실제 1초 gap·모순이면 새 세션. p99 RTT·평균 offset을 보장으로 사용할 수 없다 |

구현은 [Central/Zone service·배분·RunLease](../tests/integration/someip/front_adapter.cpp), [AsyncLeafOwner 실행·출력](../simulation/runtime/async_leaf_owner.cpp), [BMS frame별 주기](../docs/interfaces/bms-frame.md), [R3의 age·grant·prospective 조건](m12-r3-timing.md), [시계 자격](m12-clock-stabilization.md)에 있다. 직접 집계한 원본은 `raw/m12v3-long02/nx/{central-1.events,front-1.transport,rear-1.transport,front-1-steering.transport}.csv`와 `journal-audit.json`이다.

**감시와 보호의 최악 조건.** 슬롯 자체가 실패하면 기준은 release+4ms이며 실제 검출은 monitor dispatch만큼 더 늦을 수 있다. 임의 시점 정지가 다음 2ms 슬롯에서 처음 드러나는 경우에는 격자 위상까지 최대 약 2ms가 더해진다. 이는 monitor가 실행될 때의 예산이며 Linux stall의 상한은 미확립이다. 입력 상실은 마지막 유효 RX + threshold + polling/dispatch/jitter ≤100ms로 평가한다. M6 quiet SIL은 검출→선택 ACK ≤4ms, 선택→양쪽 적용 ≤4ms, 선택→실제 토크 절댓값≤1Nm 및 압력≥1MPa ≤230ms이다. R4 실구동 중 14개 주입의 검출 상한 관측값은 0.046–15.233ms, 정지 상한 관측값은 615.442–629.311ms 범위다. 시작점도 차량 상태도 다르다. 필수 body를 외부 스케줄러로 이동하거나 4ms 자체를 늘릴 근거는 아직 없다. [원래 시간 예산](../docs/requirements/timing-requirements.md) · [주입별 R4 표](m12-r3-stabilization.md)

**HV 예산 후보의 반증 시험.** M7 run11에서 HV 취득 age 12.531311ms였지만 선행 입력은 30.010378ms였다. e16에서도 18.267+11.819=30.086ms였다. ADR-0066의 `wall5-hv50-v1`은 같은 원천 30ms에 파생 예산만 50ms로 두어 Controller 한 주기(20ms)를 허용했다. Host 비영상 5ms의 4.5초 정상 2·보호 2회 통과. M10 HV50/cache v1은 기동 전 실패, v2의 30초 유한 진단은 통과했지만 300초 시험은 60.086초에 Rear 명령 만료(대체 전달 145.770µs 늦음)로 실패했다. 후속 Host 0.5ms 통신 service 후보는 원래 만료를 보존하고 30초·5분을 통과했다. 5분은 유한 가감속 뒤 대부분 정지 유지한 workload였다. M12-2R의 별도 5ms 연구 회차에서는 900구간에 244 skip도 있었다. NX v3 적용 자격은 없다. [ADR-0066](../docs/archive/design-decisions.md#adr-0066) · [4회 원본](../docs/test-plan/evidence/m7_carla_wall_guard/carla-runtime/hv-budget-v1/README.md) · [M10 V1](../docs/test-plan/evidence/m10_hv50_cache_v1/README.md) · [M10 V2](../docs/test-plan/evidence/m10_hv50_cache_v2/README.md) · [후속 5분 자료](../docs/test-plan/evidence/m10_service_half_v1/README.md) · [NX 관련 별도 시험](m12-2r-orin-nx.md)

30/50 후보의 영향은 **파생 입력 하나가 유일한 제한일 때** 그 고장에 대한 차단이 최장 20ms 늦어지는 것이다. 취득 상실·다른 parent 만료의 한도는 그대로다. 2m/s 등속이면 추가 노출 거리만 약 0.04m이며 실제 토크·압력 ramp와 정지거리 변화는 실측 대상이다. 동일 자료에서 어느 limit가 먼저 끝나는지 replay하고, 후보 전용 fixture에서 30/50ms 경계 직전·동일·직후, HV 저하·coil/관측 동결·손실, 정상/보호 거리와 dwell을 대조할 때만 검토한다. **먼저 선택할 대안**은 30/30 유지와 센서→소비 위상 정렬이다. 2ms reserve를 0.5ms로 줄인 e18도 정상 2구간·최대 토크 0이었다. reserve를 줄이면 advance 준비 여유가 1.5ms 작아져 실제 적용 직전 거부가 늘 수 있다. 2ms 유지와 grant 직렬 대기·Host 수신→UE stage 단축이 우선이다. [실행 후보 e16–26](m12-2r-orin-nx.md) · [parent·grant 원본 시간축](m12-r3-stabilization.md)

### 물리·제어와 NormalStop의 판정 기준

SpeedPI의 50Hz 적분과 Pure Pursuit가 현재 실패를 설명하는지도 살폈다. 이전 직선·곡선의 약 17.6% 과속은 감속 P항을 이긴 양의 적분항과 잔여 실제 토크에서 관측됐다. wall 전용 Kp/Ki 1.4/0.08(Reference 1.0/0.2), 기존 20ms 표본과 slew를 쓴 뒤 v3 long02 과속은 4.930%, curve03은 4.932%였다. Pure Pursuit는 원본 pose의 순서·30ms 나이, 진행 방향과 조향 한계를 검사하고 제한된 진행 구간을 투영한다. v3 성공 곡선 오차와 기본 PI의 산술 비용을 보면 저속 시험에 더 복잡한 제어기를 도입할 근거가 약하다. 경로 길이·속도·곡률이 바뀌면 경로 검색 시간과 lookahead, actuator 포화를 별도로 확인한다. 목표 대역 0.5초를 포함한 8초 성공은 연속 30초 성능과 별개다. 보호 전 일부 표본의 작은 횡오차도 미완주를 상쇄하지 않는다. [이득 변경 전후의 원본](m12-curve-endurance.md) · [경로 제어 구현](../central/lateral/pure_pursuit.cpp) · [최종 속도별 실제 결과](m12-v3-acceptance.md)

**320을 먼저 줄일 근거는 약하다.** NoDrive V1은 검증된 조향 Actual을 앞바퀴 조향각에, 실제 구동 토크를 후륜에, 실제 마찰 압력을 네 바퀴 제동 토크에 매핑한다. API 보정 wheel 값과 PhysX 직접 solver 각속도는 저속에서 다를 수 있다. 10ms world에서 20/40/80분할은 출발 후륜 음수 회전을 재현했고 40/80은 각각 35/14 frame이었다. 동일 stress에서 160/320/640의 공개 10ms 표본은 0/1,621 음수였으나 국소 비진동 추정은 dt≤약 34µs, 160과 320의 dt는 각각 62.5µs와 31.25µs다. 320↔640 최대 차이는 wheel 0.0038002rad/s, 전진 속도 0.0013287m/s, 위치 0.002012m였다. 이 수치는 후보 비교용 관측값이다. [원인·원본·민감도](../docs/test-plan/evidence/m7_carla_1o/README.md) · [NoDrive와 signed work 계약](../docs/interfaces/carla-plant-adapter.md)

Runtime도 우선 320·10ms·1ms를 유지한다. EV는 원래 frame/ticket·토크·solver signed work를 1ms 전기 구간에 정산하는 단일 owner다. 마찰에너지 제외, 유효 0과 unknown 구분, charge/discharge cap·SOC·효율/손실·보조부하·컨택터/HV actual을 유지한다. Battery 등가 모델, BMS 한계·permission, Power precharge·fault lifecycle은 서로 다른 질문에 답한다. 셀별 열화·밸런싱·정밀 전기화학을 추가할 필요는 없다. solver CPU와 raw 직렬화 시간을 따로 측정해 계산이 실제 병목일 때만 160 고정 후보를 시험한다. 수치 완화 없는 대안은 320 work 보존, 같은 데이터를 JSON/양단 파일로 중복 export하는 비용 제거다. [EV/BMS 역할](../docs/interfaces/ev-power-bms.md) · [정산과 compact journal](../docs/interfaces/carla-plant-adapter.md) · [실측 solver/EV](m12-v3-acceptance.md)

160 후보는 같은 버전·차량·질량·노면·seed·초기 SOC·입력 P05·1ms Actual로 320 기준과 먼저 짝지어 재생한다. 출발/저속 타이어 진동, 직진·곡선, 회생→마찰·저속 hold, saturation·보호 정차에서 wheel 부호와 최대 차, 최초 토크/압력, 정지시간·거리, 속도·횡/방향·과속, frame별 signed J·최종 SOC·일회 정산을 비교한다. 같은 입력의 수치 민감도와 별도로 **실제 feedback 폐루프**에서 계획/보호 상태·정차·Handoff까지 비교한다. 기존 정산 balance 0.00072J와 적용되는 제어/응답 게이트 유지. 추가 동등성 허용치는 독립 320 반복 분산, 320↔640 민감도, 센서 양자화와 남은 제어 여유로 시험 전 고정한다. 160은 내부 계산 횟수만 절반이고 E2E 지연 감소량·물리 반응 최악 편차는 미측정이다. 반응/에너지 위반 또는 유의한 CPU 이득 부재 시 320 사용. [M7 work 원본](../docs/test-plan/evidence/m7_carla_1r/README.md) · [속도 PI](../central/longitudinal/speed_pi.cpp) · [Pure Pursuit](../central/lateral/pure_pursuit.cpp)

**2.897초를 분해하면 제동과 종료의 차이가 보인다.** 원래 2.5초 예외는 3-process Host 시험기 커밋 `1145720a`의 “normal stop completion missing”에서 추적된다. 차속·질량·노면으로 도출한 프로젝트 공통 stopping distance 근거는 찾지 못했다. `NormalStop::begin/tick/acknowledge_handoff`는 (1) 원래 요청 수용·fresh 정상 제동 Actual, (2) 차체/바퀴 물리 정차, (3) 저속·토크·standing-hold 압력 안정 원천 표본 60ms, (4) HandoffPending과 원본 StopLease/일치 ACK, (5) PowerDown에서 세 접촉기 open·BMS Off·HV≤30V·관리 확인, (6) Complete로 이어진다. 5초는 Braking 진입에서 정지 확인까지, handoff는 자기 lease 만료, 2초는 ACK 뒤 PowerDown 시점부터다. 이후 fixture는 End/EndAck·durable frame과 실제 프로세스 종료까지 관찰한다. 두 timeout의 단순 합도 보장된 총시간은 아니다. [상태 전이 구현](../central/vehicle_management/normal_stop.cpp) · [기본 설정](../central/vehicle_management/normal_stop.hpp) · [fixture 및 최종 감사의 차이](m12-v3-acceptance.md)

| 보존 회차 | 요청 직후 첫 물리 표본 | 차체·네 바퀴 정지의 첫 표본 | 그 사이 수평 이동 거리 | Central 요청→Complete |
|---|---|---|---:|---:|
| long02, 0.5m/s | frame 3846, 0.506m/s | 3960, 요청 후 약 1.14초 | 0.308m | 1.877400초 |
| straight101, 1.0m/s | frame 3904, 1.012m/s | 4121, 요청 후 약 2.17초 | 1.136m | 2.897200초 |

리뷰에서 각 `raw/m12v3-<회차>/nx/central-1.json`의 `normal_stop_started/complete`와 `trial/trace.jsonl`을 다시 읽었다. 시작은 receipt의 `nx_apply_earliest_ns`가 요청 이상인 첫 frame, 끝은 그 뒤 차체 전진속도 절댓값≤0.001m/s이고 네 `solver_omega_rad_s`가 0인 첫 frame이다. 시간은 해당 물리 구간 apply 하한을 사용한 약값, 거리는 그 두 frame의 post-physics XY 사이 경로길이 합이다. 요청 직후 약 1 tick의 이동은 이 거리에서 빠질 수 있다. 60ms dwell이나 ACK는 이 표본과 별도로 판정한다. 1m/s에서 물리 정차 후 Complete까지 약 0.72초가 더 필요했다. 기존 최종 FAIL은 타당하고, 유일하게 초과한 2.5초를 기능 결함의 근거로 쓰기는 어렵다. 7.5초는 후보 fixture의 관찰 여유일 뿐 새 인수값으로 채택할 근거도 없다. [v3 원본 위치와 추가 감사](m12-v3-acceptance.md)

**후속 정차 시험안.** 기존 0.5m/s의 성공 시간과 2.5초 성능 비교를 유지하면서, 1.0/2.0m/s는 경로별 **요청 당시 실제 속도**로 평가한다. 후보 상한은 `T물리 ≤ L + v/a_min`, `D물리 ≤ v·L + v²/(2·a_min) + ε거리`다. L은 요청→제동 형성 지연, a_min은 ramp 뒤 확보한 최소 유효 감속, ε는 위치·프레임 양자화와 측정 불확실도다. 경사·허용 SOC·속도 범위에서 가속 잔류가 있으면 L 동안의 최악 속도와 이동량으로 바꿔야 한다. M10 첫 제동 ≤230ms는 첫 Actual의 상한이므로 제동력이 충분히 형성되는 L과 별도다. 기본 감속 **요청** 1m/s²의 1m/s 이상값은 1초·0.5m인데 실제 1.0m/s 회차는 약 2.17초·1.14m였다. 명령값을 보장 감속으로 쓰지 않는다. 신규 시험 전 M6/M8 응답 모델·독립 Reference 감속 로그에서 속도별 L·a_min·거리 여유를 정하고, 0.5/1.0/2.0의 직선·곡선 공통 안전한계와 각 구간 목표를 서명한 뒤 새 회차에서 확인한다. 후보 한계가 현 제동 5초/lease/ACK 후 2초 또는 시험로의 가용 거리와 양립할 수 없으면 해당 속도를 제외한다. fixture timeout은 단계별 고장과 보호가 기록될 만큼의 관찰 시간 + 명시적 drain 예산으로 산정한다. 수치가 고정되기 전에는 2.5초 기준과 기존 FAIL을 그대로 비교값으로 쓴다. [M8 모델 식과 29.953km/h 실제 정차 8.478초·Complete 9.278초](../docs/test-plan/normal-stop-30-contract-review.md)

거리 예산의 크기는 V1 모델로도 점검할 수 있다. 1,696kg, 바퀴 반경 0.355m, 해당 저속 정상 제동에서 관측한 0.30MPa × 0.001Nm/Pa = 총 300Nm라면 평지·무슬립·마찰제동만의 준정적 감속은 약 0.50m/s²다. 1m/s에서 약 2초·1m의 크기가 나온다. **새 평지 개발 fixture에서만** 비교할 후보로, 이 값의 80%인 0.40m/s²와 L=0.25초를 가정하면 0.5/1.0/2.0m/s의 물리 정지 상한 후보는 각각 1.50/2.75/5.25초, 거리 후보는 0.44/1.50/5.50m + ε거리다. 0.25초는 제동 형성 전체의 검증 후보이고, 80%도 보장 계수가 아니다. 실제 압력 ramp·잔여 추진력·곡선 하중·위치 오차를 독립 입력에서 확인해 고정해야 한다. **2.0m/s 후보는 확인 dwell 이전에 이미 5초와 양립하지 않으므로 현재 예산으로 필수 속도에 넣지 않는다.** 검출 시한·보호 정차 성능에는 이 정상 제동식을 적용하지 않는다. [V1 질량·토크·압력 매핑](../docs/interfaces/carla-plant-adapter.md) · [실제 저속 제동 압력·토크](m12-r3-timing.md)

### 32개 시스템 요구와 29개 시스템 시험의 적용 범위

M0의 최초 23개에서 RG-01, EV-01, ZON-01을 거쳐 32개가 됐다. 아래 SYS/TC는 각각 동일 prefix 안의 번호다. 그룹 간 TC 중복은 여러 요구를 한 시나리오에서 입증하기 때문이다. 새 저속 시험은 원래 30km/h S01/S02·30→20 S03의 Result를 발급하지 않는다. 추적표의 전체 system/Target은 NOT RUN이고 AI 행에는 지정 simulation-time 기능 수용, DIAG 행에는 유한 M9 근거가 따로 명시돼 있다. 그룹 전체를 한 번에 VERIFIED로 올릴 근거는 없다. [32개 정의](../docs/requirements/system-requirements.md) · [29개 TC 원문](../docs/test-plan/verification-strategy.md) · [요구–TC 매핑](../docs/test-plan/requirements-traceability.md) · [component별 실행 출처](../docs/test-plan/component-traceability.csv)

| SYS 범위 | 관련 시스템 TC | 부분 근거와 다음 판정 |
|---|---|---|
| ARCH-001, 002, 003 | ARCH-001, CTRL-001, ZON-001–003 | 독립 NX 배포·단일 배분/두 Zone·실제 transport 실증. 코드/실행 topology를 대조하고 새 epoch 시험. Thor 독립 배포와 동일 actor 재가입은 각각 잔여 |
| ODD-001, CTRL-004–007 | CTRL-002–004 | M8 고정 노선·v3 저속 일부의 plateau/횡·방향/과속 근거. Reference 창마다 max 속도 오차 ≤1km/h, 횡 p95≤0.3m, 방향 p95≤3°, 양의 정렬 target 대비 과속≤10%. 일부 완주·낮은 평균으로 전체 S01–03 수용 불가 |
| COM-001–004 | COM-001–005, ZON-002/003, SAFE-001, EV-002/004 | Steering loss, invalid CRC/replay, Drive 양·음 demand loss, Central 단절, cached Actual/의존성의 다섯 TC. 실제 SocketCAN·R4·M6 일부 확보. 선택한 최종 profile의 수신점별 last-valid와 fault→Actual 재검증 |
| CTRL-001–003 | CTRL-001, COM-001/005 | Actual 변화→NoDrive·단일 writer, stale/missing gate. R2/A4·M7 증거. writer·mapping 변경 시 perturbation과 단절 재시험 |
| CTRL-008/009 | REG-001–005, EV-003/005 | 회생+마찰 배분, cap 하락·0·unknown, 저속 hold·재출발, torque feedback 상실, actual energy 수지. M6/8·A4/장부는 지정 조건. NX 한계 전환 전체 matrix는 별도 |
| AI-001 | AI-001 | M11 F01–F07 simulation-time, M12-2B의 F01/F04. 실제 Learned 사용/늦은 출력·NaN/불가 경로 거부, Classical과 양쪽 불가 보호의 NX wall evidence 별도 |
| SAFE-001–005 | SAFE-001/002, COM-002–004, ZON-002/003, REG-002/004 | startup gate·fault별 가용 actuator·zero demand·valid zero·local 보호. R4 14회의 주입 조건 재사용, 새 build와 권한 변경은 영향 시험. 과거 epoch의 자동 회복 금지 |
| DIAG-001 | DIAG-001 | M9 fault→event→DTC→qualified 복구/clear, 유한 archive/restore. 새 Runtime 최소 기록에서 같은 원인과 보호를 복원해야 함 |
| PERF-001–003 | PERF-001/002, EV-002 | 실측 통계/분모·multirate·clock 식별. M3 부분·v3 실제 watch/clock·여유가 있으나 영상 포함 NX E2E·thermal/GUI 비교는 미완 |
| EV-001–005 | EV-001–005, REG-001/002/004/005 | 실제 power readiness/종료, 상태·제약·freshness, Drive 제한, 로컬 고장 반응, 단일 SOC/energy. M2/6/7과 최종 receipt의 범위 구분. 배터리 조건/부하나 solver 변경 시 EV matrix 재실행 |

## C. 기술 부채와 과거 미결 항목

| 단계·문제 | 현재 분류와 근거 | 처리 순서 / 닫을 조건 |
|---|---|---|
| M0, M1, M2 | M0는 요구/구조 문서 심사. M1 codec/P05·M2 Steering/Brake response(OPEN-M2-01/02) 구현 공백은 후속 모델·sensor 검증으로 해소. OPEN-M2-03 학습자 설명 및 Target/실제 전기 CAN 검증은 별도 | M13에서 직접 한 계보와 고장/복구를 설명. wire 의미가 같으면 golden 재사용. 실제 CAN 하드웨어는 후속. [M0/M2 검토](../docs/archive/milestone-reviews.md#m2) |
| M3-01/02/03·M4-TIM-01 | OTHER sanitizer 과거 2회 4 skip, 원인 미확정. M4 새 cohort 42/48, FIFO 24/24, loaded OTHER 6 FAIL. 과거 FIFO slot281 및 일부 physical pause/수집 유실은 미해결. 일부 OTHER contention trace는 유효하고 과거 FIFO에 대한 인과성은 없다 | 역사적 원인 소급 규명 우선도 낮음. NX long01/curve02는 **현재** 재검증. 같은 역할·격자에서 Release body CPU/wall·wake·감시·보호를 연결. tracefs/perf 또는 Daybreak 접근이 필요한 조사 범위는 기존 자료의 한계로 표기. [M3·M4 예외와 한정 수용](../docs/archive/milestone-reviews.md#m4-host) |
| M4 논리 trace 15/16 | **재현되는 실제 불일치.** 원본·traced 양쪽의 물리 응답을 비교한 뒤 operation 3의 각 `central-enqueued`를 epoch+token으로 join하여 sent/source/inner deadline/deadline을 비교한다. v3 로그의 81/82행 actual source 2791000000 vs 1941000000, 일부 deadline 0. 이 자료만으로 통신 권한 훼손은 입증되지 않았다 | 우선 동일 epoch/token의 stage·peer·operation·방향·원래 source 충돌과 producer 초기화 검사. serializer/producer 결함이면 수정, join 범위 결함이면 독립 negative control로 검사 복구. 원래 물리 동등성·실제 deadline 변조 거부·16/16 또는 정확한 미결 범위 제출. [시험 코드](../tests/unit/m4_async_runtime_test.cpp) · [양 기준 빌드의 동일 실패](../docs/test-plan/pre-m12-readiness.md) |
| M4-TSAN-01 | 과거 native CommandDelivery 원본에 거래별 trace 부재. 후속 full trace native/TSan 40/40 및 경합 경고 0, 최초 원인 미확정. 독립적으로 확인된 pending 충돌은 ADR-0059에서 수정 | 과거 예외를 제한 범위에 보존. 현재 변경한 queue/소유권의 동시성 재검증. 같은 이름의 현재 trace 회귀와 독립 관리. [M4 검토](../docs/archive/milestone-reviews.md#m4) |
| M5 DDS / Zenoh·Daybreak | 미채택. DDS qualification 42회 23 PASS/19 FAIL, close·20ms delivery·TSan bucket/WHC/remote object 경로 OPEN. 이후 조건부 close 성공에도 TSan 64 경고 잔존. Daybreak 인증 요구로 추가 조사 보류. Zenoh 후보도 현재 제어 경로 밖 | 해당 SDK를 다시 채택할 때만 gate 재개. 계측 공백 근거가 있는 일부 handoff로 다른 race를 면제하지 않는다. [DDS 원본](../docs/test-plan/evidence/m5_dds_qualification/README.md) · [후속 및 접근 제한](../docs/archive/milestone-reviews.md#m4) |
| M5 채택 vSomeIP·M6-ENERGY-02 | 실제 3-process normal FIFO·부하 각 2/2, ASan+UBSan 정상/재시작 2/2, TSan normal 0/1(32 batches 후 만료), restart 1/1, 관측 경고 0. 이전 wrapper quiescence 결함은 수정. M6 instrumented SDK wall·송수신/SDK 오류·기능 미완은 별도 OPEN | 계측 중 timing 목표는 계측 환경 한정, 불명 SDK 오류·메모리/UB/race는 개별 조사. 최신 채택 경로의 경계·재시작·shutdown은 sanitizer, 동일 무계측 Release에서 실제 기한·부하 검증. [M5 실행표](../docs/test-plan/evidence/m5_someip_rear_adapter/README.md) · [M6 제한](../docs/archive/milestone-reviews.md#m6) |
| M6-ENERGY-01·물리 반응 | quiet SIL/MIL CLOSED. 과거 100ms로 1MPa 도달 요구한 모델 불일치 해소. 실제 command loss에서 RX→검출 24.195ms, 선택→완료 200.925ms. observer 수정 전 1 FAIL·수정 후 command loss 및 nominal 근거 | 물리/감시 계약, 모델·부하·clock 동일 범위에서 재사용. Host quiet→NX wall 물리·계측 부하에는 재실측. [response 원본](../docs/test-plan/evidence/m6_physical_response/README.md) |
| M7 CARLA lifecycle | simulation-time 기능 CLOSED. actor 제거 관측·route 없는 probe 초기화는 후속 수정. NullRHI/Low의 EarlyZPass 전이 회피는 profile 한정 20/20. 과거 GC pin·thread pool 등 SIGSEGV의 발단은 모두 확정되지 않음 | 현 빌드의 최소 기동을 매 시험마다 20회 반복할 필요는 낮다. 실제 차량 종료는 매회 기록. 엔진·plugin·RHI/지도/quality·spool 종료 변경 때만 해당 lifecycle 및 A4 재검증. [수명주기 원본](m12-lifecycle-endurance.md) · [최종 조건](m12-v3-acceptance.md) |
| M8 차량 성능 | 고정 fixture 기능 CLOSED, S03 startup10s 실패·20s v2와 포화 feedback, 30km/h 정차용 별도 10s profile 검증. 전체 Reference ODD·wall·Target LIMITED/OPEN | 제한 속도·노면/노선별 envelope를 명시. 과거 30km/h simulated 성공을 NX 속도 확장 근거로 전용하지 않는다. [M8 마감](../docs/archive/milestone-reviews.md#m8) |
| M9 진단·복구 | 유한 Host 및 simulation10ms CLOSED. soak 7/7, 서비스 18/18에는 고장 거부도 포함. 이전 loaded 6/7 보존. 단일 epoch 무한 회전·전원 차단 매체·native 4ms·Target 보장 미검증 | 재사용할 것은 fault ID, 독립 보호, 명시적 clear 및 archive/restore 계약. Runtime 최소 원장 crash/복구·disk full은 영향 검증. [M9 증거](../docs/test-plan/evidence/m9_followup/README.md) · [이관 경계](../docs/interfaces/epoch-retention.md) |
| M10·M11 AI와 Target | M10 simulation-time 2회 완료, wall normal stop Partial/OPEN, Trial 27 이후 M12 이관. M11 F04 이전 rev 추종 실패는 4204 범위에서 해소. 미사용 독립 평가 및 Host 기능 CLOSED. NX 동시 wall 제한은 여전히 현재 문제 | 동일 모델·decoder·calibration·clock의 기능 근거 재사용. 장면 공급 공백·실제 권한·보행자 정차와 fallback은 NX에서 별도. [M10 wall 종료](../docs/test-plan/evidence/m10_stop_closeout_v1/README.md) · [M11 rev 4204](../docs/test-plan/evidence/m11_following_v1/README.md) |
| M12 현재 결함·미실증 | wire/publication 포화로 주행 중단, 모호한 `carla-speed-input`, 2회 실제 감시 슬롯 누락, 고속 곡선의 정상 권한 공급 소진. terminal/rejoin은 고장 보호와 다른 검증 범위 | 먼저 writer 결합·최초 거부 이유, 이후 NX/Host timeline·입력 위상. R4 동일 actor는 현재 application 고정과 Host trip latch를 넘는 신규 세션 설계/검증이 필요. 새 actor/명시적 INIT를 마감 경계로 정하면 동일 actor는 OPEN으로 이관. [v3](m12-v3-acceptance.md) · [R4 바인딩 한계](m12-r3-stabilization.md) |

## D. 권장 운영 아키텍처와 프로파일

**최소 충분한 차량 경로.** Host CARLA가 센서/바퀴를 취득 → bounded clock을 쓰는 Plant 링크 → NX Central의 차량 제어·배분 → 실제 vSomeIP로 Front/Rear → SocketCAN FD/P05로 담당 Leaf → Actual·원천/부모·허가 증명 → Host 단일 NoDrive writer의 staging/PrePhysics → 물리 receipt·단일 EV 정산. NX의 인지·EKF·metric World Model·Classical/GRU·Supervisor는 검증된 Reference에서 이 제어기의 상류에 있다. R3 비영상 fixture는 그 경계에 지정 목표·경로를 공급한다. Host 독립 보호는 링크 상실 때도 바퀴·압력과 차체를 실제로 멈추게 한다. NX의 application/epoch, owner별 RunGate, local fault latch, 부팅/재승인 ACK는 이 책임 분리를 구현한다. [실제 launcher와 터널](m12_2r/run_integrated.sh) · [8-role 배치](m12-2r-orin-nx.md) · [Reference 계획 구조](../docs/architecture/m11-planning.md)

SOME/IP의 송신 lane·수신 dispatch, CAN의 원본 P05, 보조 seqpacket의 envelope/ACK·credit, Host–NX Plant 터널, UE 공유 proof와 단일 writer는 각각 수신 책임이나 clock/프로세스 경계를 넘는다. 한 프로세스나 공용 queue로 합치면 독립 고장 시험의 의미가 바뀐다. 개선 대상은 **같은 경계 안에서** 같은 Actual을 매 proof turn마다 decode/encode하고 외부 형식으로 중복 직렬화하는 작업이다. 이미 적용한 32개 ingress 위치의 immutable Actual metadata 캐시와 command→credit 발행 순서를 출발점으로 삼는다. 같은 parent의 Front→Rear 결과 의존, critical/보호 우선 lane, cross-clock 보수 변환과 recheck는 유지한다. Python Reference의 solver checkpoint/replay·동기 barrier, SimpleVehicle, 과거 wheel-only observer·DDS probe·fixed clock은 각각 원래 fixture로 재현하는 경로다. wall launcher의 정상 fallback으로 호출하지 않는다. 임의의 새 transport 도입이나 전면적인 상태기계 재작성보다 입력 경계·선택 사유·종료 시점의 공통 필드 정의가 작고 검증 가능하다. [원본 전달·캐시 개선](m12-normal-runtime.md) · [Host/NX wire](m12_2r/plant_link.hpp) · [Reference와 wall의 차이](m12-2b-closeout-orin-nx.md)

### 기록 경로와 매체

아래 long02 실측은 4,900구간·49초 물리(정속 대역 30.180초)를 분모로 한다. 파일 크기는 논리적 보존 바이트이며 장치 write amplification·동시 I/O와 구분한다. 모든 행을 서로 더하면 같은 사실의 복사본과 사후 export도 중복 계산된다. [실행물·저장 배치](m12-v3-acceptance.md)

| 경로 | 생산자·빈도 / 실제량 | 결합 및 권고 |
|---|---|---|
| SQLite WAL / EV | Host `WallJournal` 생산, 64-slot 단일 생산자·단일 소비자 FIFO와 전용 writer. receipt+settlement 2개/tick, 9,800 offered=committed, 최종 DB 약 68MiB. FULL sync, frame/ticket 유일, settlement COMMIT 뒤 durable frame 전진 | 필수. 선택된 권한·Actual 원본, solver work와 손실 항목·SOC·최종 frame/count의 독립 대조 유지. 빠른 모델 정산과 디스크 commit은 시점이 다름. 끝에서 drain·EndAck |
| 양단 native wire | Host `WireLog::add`와 NX 링크의 기본 운영 증거, 패킷마다 시각·원본 bytes, streaming queue 512. long02 각 314,464,998B(각각 물리 초당 약 6.42MB) | Audit에서 양단으로 독립 clock/order/proof replay. Runtime은 사용한 원본·교환·거부 원인과 sequence를 필수로 정하고, 모든 미선택 후보의 양단 복제는 선택. **실제 통신 패킷·수신 검증은 유지** |
| Engine spool / 물리 receipt / solver work / EV settlement | UE `OrderedSpool` 채널별 256-slot writer. long02 보존 data 파일은 ingress 53.26MB, receipt 78.23MB, solver 175.89MB, settlement 1.93MB(별도 idx). tick당 receipt·solver·정산 각 1, solver 320 bin/tick, ingress는 이벤트별 | WAL과 겹쳐도 독립 solver oracle과 실제 적용 시각의 출처. 먼저 동일 원본을 한 번 보존하고 frame/offset/hash로 참조하는 후보를 비교. 두 독립 관측을 한 값의 복제로 바꾸면 정확성 검증이 약해진다 |
| Proof publication·brake·EV provenance | Host 공유 proof 게시 직후 별도 CSV append. `AsyncEvidence` 기본 1,024 row. long02 publication 81,643행/5.95MB(약 1,666행/물리 초), EV source 4,900행, 보호 brake CSV는 헤더만 | 선택된 proof·실제 보호/EV 계보는 필수. 게시마다 작성하는 CSV는 부가 관측. queue full 시 예외로 주행 루프가 끝나는 현 구현이 curve01에서 발현 |
| Watchdog·wake·SDK·diagnostics | NX 9개 owner/독립 감시 슬롯당 기록, long02의 `*.watch.csv` 합 42.09MB. 원래 감시 채널·인덱스와 wake/SDK/pcap도 있음. M9 event/DTC는 사건·상태 전이별 유한 journal | 감시는 즉시 독립 실행. 필수는 기대/완료 분모, 최초 결손 슬롯·시각·검출·보호·원인 ID·복구/clear. 자세한 scheduler/SDK/pcap은 trigger 전후 창, full은 Audit. 정상 운영 중 상세 export 지연 분리 |
| Python 감사 원본과 파생물 | probe가 보존한 long02 `trial/trace.jsonl` 648.30MB, 약 132kB/구간. 원본 engine/receipt와 비교하는 `audit_integrated`, `audit_stability`, `audit_route` 등이 종료 뒤 읽음 | Python 요약만 보존하면 독립 검사가 불가능. 필수 데이터와 schema·audit revision을 고정하고 무손실 사후 export/압축 가능 여부를 검증. 판정 JSON에는 원본 hash·coverage·누락 사유 포함 |

직접 센 값은 `retained/{spool,wire,wal}/m12v3-long02/`, `raw/m12v3-long02/{trial,nx}/`이며 이관 복사본을 생산량에 다시 더하지 않았다. 구현과 실패 전파는 [WAL queue·FULL commit](../tests/integration/carla/m7_1g/wall_journal.cpp), [Host proof 발행·terminal drain](../tests/integration/carla/m7_1g/remote_wall_plant.cpp), [비동기 writer](../interfaces/common/async_evidence.hpp), [UE spool](../tools/carla/m7_nodrive/ordered_spool.hpp), [독립 감사](m12_2r/audit_integrated.py)에 있다.

v2는 WAL 최고치 64/64, 가장 긴 배치 170.069/222.825ms였다. v3가 WAL을 NVMe에 두고 wire/spool을 다른 디스크로 나눈 뒤 long01/02/03 최고치는 4/6/2, long02 최장 배치는 19.994ms였다. WAL 경합을 줄인 실증이며 wire·publication writer까지 해결하지는 못했다. 장치 누적 write_ms, 특정 1초 구간 전체 쓰기, 단일 fsync stall은 다른 양이다. 개인 프로젝트의 제품 요구로 디스크 세 개를 고정할 근거는 약하다. Audit은 공간/속도에 따라 분리 사용, Runtime은 **최소 데이터가 한 목표 매체에서 감당되는지** 동일 입력·정속/보호 tail로 측정한다. bytes/s·free space·고수위·pickup/commit p95/p99/max·durable lag·종료를 분리하며 매체별 생산률>소비률의 지속 상태를 queue 확대로 해결할 수 없다. [v2/v3 원본 비교](m12-v3-acceptance.md)

| 프로파일 | 매번 필요한 데이터와 목적 | 포화·손실 시 의미 |
|---|---|---|
| Reference/Audit | 고정 온전한 모델·권한·clock 원본, 전체 양단 wire·solver 원본·독립 receipt/에너지·watch, 진단 및 원본 영상/GT(해당 fixture). simulation-time과 wall audit는 별도 manifest | 필수 누락/overflow·dirty drain은 감사 실패. 실제 차량/보호·프로세스 종료 코드는 별도 보존 |
| Runtime 후보 | 실제 wire 검증과 독립 감시 수행. run/프로파일·bin identity, 원래 취득·인과·expiry·clock generation/cap, 선택된 P05/명령·보호, 각 frame/ticket/work·EV·fault·DTC·마지막 frame/count·durable frame·EndAck, 누락 카운터. 같은 형식의 최소 원본으로 승인된 주장만 재검증 | 필수 원장 손실·순서 오류면 세션 실패/정상 권한 차단 및 가능한 독립 보호. 승인된 선택 trace의 누락만 운행과 분리하고 누락 개수·범위·full audit 불가를 결과에 명시 |
| Debug 후보 | Runtime 위에 issue별 고정 길이 전후 ring을 붙인다. 예를 들어 Rear wake와 ingress/SDK grant 또는 UE stage와 publication만 선택. trigger·길이·오버런·계측 CPU를 manifest에 기록 | 창 밖 상세 분석은 미관측. 원인 불명은 그대로 기록. 같은 조건의 무계측 Release 대조 필요 |

기존 durability 의미는 settlement commit까지의 **연속 prefix**다. 강제 종료 후 RAM에만 있던 tail을 재생성하거나 자동 재주행할 수 있다고 간주하지 않는다. 최소 기록을 바꾸려면 동일 run에 대해 full과 최소 독립 decoder가 선택/보호·원본 나이·에너지 수지를 동일하게 재구성하는지 확인하고, 누락·중복·out-of-order·디스크 정지·프로세스 중단을 넣어 잘못된 완료를 거절해야 한다. full-only 주장(예: 모든 미선택 후보의 지연 분포)은 Runtime 결과에서 판정 불가다. [WAL 수명·복구 계약](m12-2r-orin-nx.md) · [진단 보존](../docs/test-plan/diagnostic-retention-protocol.md)

### Orin NX 영상·계획 프로파일의 성립 조건

동일 Reference의 비교 가치를 가장 크게 훼손하는 일은 빠른 모델로 바꾼 뒤 동일 시험이라고 부르는 것이다. RGB/Depth 원본이 각각 4B/pixel인 2560×1536 한 쌍은 31.457MB다. 10Hz payload만 2.517Gb/s, 930.79Mb/s 실측 goodput에서 압축·복원 없는 40ms 전송 예산은 약 4.65MB/쌍이다. 여기에 inference와 제어 release 대기가 추가된다. 원래 100ms는 처리 목표, 40ms는 영상 전달 목표, 200ms는 **취득부터 실제 사용까지**의 장면 유효기간이다. 운영 가능 여부는 다음 유효 장면이 오기까지의 공백과 사용 시점의 잔여 수명을 함께 봐야 한다. [링크·입력 계산](m12-0-orin-nx.md) · [실제 센서·전송·독립 품질 실측](m12-1c-orin-nx.md)

| 후보 | 기존 측정과 해석 | 다음 용도 |
|---|---|---|
| 2K·M960, CUDA FP32 | A0 단독 처리 p95 192.35ms(5.21Hz), 2K raw 전달 p95 308.51ms, 가역 C2도 187.64ms. 독립 891장 단일 뷰 P/R 84.98/82.16%. M10 6-region 94.14/96.06%는 다른 구성 | 모델·shape·calibration·seed 고정 Reference 기능 및 wall 미달 비교. 이 1GbE에서 전체 스택 동시 목표 충족 근거 없음 |
| 해상도/shape만 축소 | 1280×768·M960(A1) 189.86ms로 모델 계산 우세. M640(A2–A4) 102.12–105.01ms, 독립 recall 71.57–72.55%. 1280 C1 전달 57.49ms | native 센서 시야/광학과 작은 표적, RGB/Depth 경계 정합 영향 검증. 단순 downsample 품질을 신규 native 품질로 승격 불가 |
| A5-S / A6-N + C2 | Small640@1280 단독 62.33ms·recall 67.69%. Nano640@960×576 단독 36.43ms, C2 전달 34.30ms, 실제 warm tick→결과 ACK p95 88.91ms(30쌍), 독립 recall 58.08%·보행자 29.22%·원거리 38.38%. 두 cold 시험은 100ms 초과 | A6-N은 네트워크/계산 부하용 shadow. GRU 20Hz+NX 입력 주입 600/600은 실제 센서·EKF·World Model·안전 판단·제동까지의 600회가 아니다. 경량 후보의 품질 FAIL 유지 |
| TensorRT·정밀도 | TRT FP32는 일부 confidence/box 동등성 실패, FP16 엔진 확보 실패, 혼합은 독립 48장 중 35장 불일치. ORT CUDA FP32를 비교 원점으로 확보 | 새 backend/정밀도는 별도 hash·동등성·새 독립 품질 선행. INT8도 승인 표본·calibration과 범위별 품질 검증 전에는 연구 후보 |
| 전달 표현·ROI·주기 | RGB/Depth 동일 frame·extrinsic, Depth 무손실 유지. 압축은 크기와 Host/NX CPU·복원 지연을 함께 변경. ROI는 배경 계산을 줄일 수 있으나 crop 밖 보행자·가림·가장자리 depth가 취약 | 먼저 기존 가역 전송과 복사/대기 겹치기를 비교. ROI는 전체 시야 재탐색과 object/ground-truth coverage를 검증. ROI 미포함·오래된 장면은 unavailable |
| 카메라 공급과 비영상 작업 분리 | 현재 영상 10Hz, 계획 20Hz·제어 50Hz. 영상 5Hz라면 이상적 노출 간격만 200ms로 다음 유효 결과 전 공백이 생긴다. 2m/s에서 10→5Hz 위상 차이 최대 약 0.2m 추가 이동(등속·처리 지연 제외) | 장면 TTL을 연장하지 말고 10Hz를 우선. 저속·정지 shadow에서만 cadence를 달리해 공백/보호를 측정. 제어·권한 감시·물리 주기는 그대로 |

수치 출처는 [M12-1B TensorRT·단일 뷰와 6-region 비교](m12-1b-orin-nx.md), [M12-1C 해상도별 측정과 품질 판정](m12-1c-orin-nx.md)이다. 신규 운영 후보의 순서는 ① 의미가 같은 무손실 codec·전처리/queue 대조 ② 독립 native 이미지·장면에서 클래스별 precision/recall, 특히 근거리 보행자·자전거·원거리 소형 객체·깊이/상대속도·추종 간격 검증 ③ 수용한 모델만 shadow→Supervisor 권한 연결 ④ 실제 취득→사용 age, drop/miss/긴 공백, 첫 정상 제동·거리·stop/ACK/HV-off, fallback/양 후보 만료를 같은 조건에서 재현하는 것이다. 미사용 데이터/기존 품질 게이트를 고정하고 비교에 소비된 holdout으로 재선정하지 않는다. M12-3에서 품질 미달 모델은 실제 제어 권한을 받지 않는다. 품질과 wall 기한을 함께 입증한 NX 전용 영상 Runtime은 현재 **미선정**이다. [M11 계획·감독 계약](../docs/test-plan/m11-functional-protocol.md) · [M10 실제 정차 수용 경계](../docs/requirements/timing-requirements.md)

## E. 권장 구현 변경 순서와 재검증 비용

작업량은 1인, 기존 보드·엔진·원본이 가용할 때의 **개발 추정치**다. 반복 시험에서 새 결함이 나오면 늘어난다. 1~4가 우선이며 5~7을 모두 마감 주간에 넣을 필요는 없다.

| 순서 | 의존성과 작업 | 작업량 추정 | 영향 확인 / 채택 조건 |
|---|---|---:|---|
| 1 | 책임자가 개발/최종 gate와 범위 승인. 기존 monitor·physics·durability 고정, 릴리스 manifest에 evidence profile·source/binary/실행 옵션·dirty diff·독립 세션 명시. 기존 원본으로 분야별 판정표 작성 | 0.5일 | v3의 분자/분모·최초 오류·종료와 원래 2.5초 결과가 그대로 재생됨 |
| 2 | 현재 logger의 역할을 필수/선택으로 표시. writer별 queue high-water, sequence gap, 최초 오류, commit 지연·bytes를 저비용 집계. Central 요청 생성 실패와 수용 거부 분리. M4 trace 문제는 독립 논리 replay로 식별 | 0.5–1일 | 동일 입력에서 실제 명령/원천 시간이 같고 거부 사유가 분리됨. M4 잘못된 상관을 고쳐도 데이터 누락·변조가 거부됨 |
| 3 | 2의 manifest와 판정기로 Runtime 최소 기록 시범. 선택 publication/wire export부터 분리. WAL/solver·적용 P05·clock·실행 슬롯 증거는 우선 원형 유지. optional 손실 선언과 필수 실패를 각기 검사 | 1–2일 | 같은 workload의 Reference/Audit와 Runtime에 대해 정상 정차·독립 보호·EV·검출·terminal 대조. bytes/s·tail·정상 구간이 개선되고 필수 claim의 독립 감사 일치 |
| 4 | 별도 revision으로 NormalStop 단계별 감사·거리 계산·fixture 관찰 종료를 구현. 감속·lease·5초/2초·4ms는 우선 유지. 동일 조건 release에서 0.5m/s 직선/곡선 반복, 대표 단절과 1.0m/s 속도별 평가 | 0.5–1.5일 | 속도·거리 envelope를 사전 고정. 보호 정차가 정상 인계로 채점되지 않고 ACK loss/늦은 HV-off/EndAck 누락도 잡힘 |
| 5 | 위 변경으로도 정상 가용성 부족 시 기존 2/4ms에서 Rear/Power wake tail, Central parent age, SDK grant, Host ingress→stage의 가장 먼저 소진되는 구간 한 곳만 수정 | 1–2일/가설 | 같은 원본 ID로 worst/p99·최소 stage 여유, 누락·만료·보호 반응·실제 정차 비교. 실패 원인 미확정이면 Debug 원본으로 이관 |
| 6 | AI는 기존 sealed Reference 결과부터 NX 비용 표를 작성. 승인한 환경에서만 무권한 shadow·codec 비교. 품질 통과 전에는 active 연결 보류 | 0.5–1일 계측, 새 품질/최적화는 별도 | 원본 취득부터 consumer age, cold/warm, 공급 공백, 동시 CPU/GPU·열·전력, 독립 품질·차량 기능까지 일치 |
| 7 | 160 solver, HV 30/50, 동일 actor 재승인, 고속·다른 보드는 별도 변경 요청. 하나씩 profile ID와 기준을 분리 | 각 수일 이상 가능 | 지정한 동등성·fault·재가입 전체 영향 검증 후 채택, 기존 320/30/30 및 새 actor INIT가 대조군 |

**개정 단위.** 이 문서는 제안 단계다. 승인 시 원본 M12-2R v3와 SYS revision은 그대로 보존하고, 제한 M12-3 개발 protocol과 NX 저속 Runtime 인수 protocol을 각각 첫 revision으로 등록한다. 별도 profile ID·대상 속도/경로/모델·계측 등급·stop 단계별 한도·표본 수·필수 데이터·중단/완료 조건, 기준 소스 및 승인 시점을 기록한다. 변경점이 생기면 revision을 올리고 그 이후 새 run UUID에만 적용한다. 원래 Reference나 두 보드 요구 자체를 바꾸는 결정은 해당 SYS/TC에도 변경 사유와 양쪽 범위의 추적 행을 남긴다. [요구 change control](../docs/requirements/system-requirements.md) · [기존 추적표](../docs/test-plan/requirements-traceability.md)

**재사용 규칙.** requirement/test revision과 주장의 범위, source 및 실제 binary/asset·설정·프로토콜, 입력/seed/actor·clock 도메인, owner topology, 권한·보호 의미와 독립 auditor가 일치해야 한다. 순수 문서 수정이나 사후 시각화만 바꾸면 봉인 원본 재생/해시 대조로 충분하다. 감사기 변경은 같은 성공·실패·의도적 변조 원본에 구·신 판정을 나란히 둔다. compiler/SDK/OS·실행 배치·writer·부하·clock·주기가 달라지면 기존 wall latency와 watchdog 결과는 재실측한다. 모델/shape·광학 변경은 품질과 제동, solver/차량 변경은 정산·거리·추종, 부모/세션 변경은 stale·고장·재가입을 다시 검증한다. 단지 새 날짜·보고서가 생겼다는 이유로 M0부터 반복할 필요는 없다. [기존 검증 전략](../docs/test-plan/verification-strategy.md) · [pre-M12 동등성 근거](../docs/test-plan/pre-m12-readiness.md)

**최종 결과 표의 권장 단위.** 기능은 지정된 계획/제어·상태 도달 여부, 차량 성능은 속도/거리·횡/방향 오차, 실시간은 원래 release·age·p95/p99/max·miss/skip 분모, 보호는 고장 주입→검출→Actual→정지·유지, 메모리/동시성은 ASan/UBSan·TSan 경고/실행 범위로 기록한다. 서버 lifecycle은 최소/차량/영상과 실제 exit, 장부 무결성은 receipt/settlement 수 일치·마지막 frame=durable frame·EndAck의 frame/count 일치 및 누락/복구, 내구성은 **연속 정상** 유지 시간과 자원 성장, 플랫폼 비교는 동일 workload·전력·열·clock 기준이다. 각 열에 PASS/FAIL/BLOCKED/NOT RUN과 run ID를 적고, 최종 승인한 MUST 열만 모두 충족할 때 제한된 release를 완료한다. 예를 들어 curve02의 경로 성능과 Complete 관측은 재사용할 수 있지만 terminal watchdog FAIL과 EndAck 미완료가 남는다. [curve02 원본 판정](m12-v3-acceptance.md) · [M9 split-v1 선례](../docs/test-plan/verification-strategy.md)

<a id="m13-roadmap"></a>

## F. 12월 13일까지의 M12–M13 권고 로드맵

| 구간 (KST) | 진입 조건 | 산출물·종료 조건 |
|---|---|---|
| 12/7–8 · M12-3 제한 개발 실측 | 책임자 승인, 봉인 R2·A4·짧은 주행·기존 R4 대표 보호 근거, safe stop/권한 차단·필수 원장·프로세스 정리 경로 가용. 해시와 현재 한계를 manifest로 확인 | 기존 v3 원본 및 필요시 짧은 저속 실행으로 기준 표 작성. 정상/보호 상태·duration, simulation/wall, 9-owner miss·command margin, CPU/GPU/RAM·열·전력·디스크, 영상 단계 age/통과율. 원래 F01–F07·GUI ON/OFF 중 미측정 행도 명시. 실패의 첫 경계를 찾으면 개발 측정 산출물 성립 |
| 12/8–10 · M12-4 병목 개선 | 가장 먼저 실패한 단계와 독립 comparator 확보 | 우선 writer 결합 또는 확인된 단일 원인 1개 수정. 부하·seed·시계 고정 A/B. 동등한 적용/보호·정산, 낮은 기록량/지연, release 회귀 결과와 rollback profile. 2.5초 분해는 사전 revision으로 별도 관리 |
| 12/10–12 · M12-5 한정 NX 인수 후보 | 최종 binary/옵션/매체 고정, 정차거리·품질/권한과 필수 기록 사전 승인. 해당 버전의 짧은 정상·보호·EndAck smoke 완료 | 권고 핵심은 0.5m/s, 8초 직선 3/3과 연속 30초 직선·곡선 각 독립 3/3, 정상 stop·HV-off·durable EndAck·실제 종료, 예상 밖 보호·만료 정상 적용·필수 누락 0. 고장 시나리오는 링크 상실·잘못된 P05/Actual·owner 정지·clock/세션 불일치에서 독립 제동/이전 권한 거부, 명시적 새 INIT 확인. 영향 받은 R4는 최종 build에서 재실행. 최종 300초는 짧은 정상 반복 후 별도 내구성 판정 |
| 12/12–13 · M13 근거와 인계 | 결과가 PASS든 FAIL이든 manifest·원본·감사 확보 | 한정 저속 wall 인수와 M10/M11·M12-2B 영상 기능을 서로 다른 결과로 출판. 32 SYS/29 TC 추적성 차이·미결 원인·재현 경로·결정/잔여를 인계. MUST 실패면 날짜에 맞춰 **부분 완료 보고**만 발행. 원래 M12-5 Reference 실시간 인수와 전체 M13의 마감 조건은 별도 |

개발 시험은 폐루프 CARLA에서 저속·짧은 구간으로 한정하고 비승인 모델은 shadow로 둔다. 정상 권한/clock이 불확실해지면 즉시 독립 보호로 전환해 그 회차의 정상 구간을 닫는다. 필수 증거 손실·종료 실패는 그 자체로 개발 결과이며 정상 수용 횟수에 포함하지 않는다. 최종 profile에서 메모리 오류/데이터 경합, 오래된 명령 적용, 안전 제동이나 필수 정산 누락이 확인되면 해당 경로의 인수는 중단한다. 현재는 **개발 시험 착수에 필요한 자료가 있고 최종 인수 조건은 미충족**이다. [기존 M12-3/4/5 정의](m12-0-orin-nx.md) · [보호 원본](m12-r3-stabilization.md)

| 등급 | 이번 마감에 대한 결정안 |
|---|---|
| MUST | Orin NX 실제 8 ECU와 SOME/IP·CAN/P05·Host CARLA, 단일 writer/실제 Actual, 제한 저속 반복 제어, 독립 보호·명시적 세션/옛 권한 거부, 유한 원장/정산·무결성, 실제 종료. Reference 영상→Localization→World Model→Planner/Supervisor→Controller의 기능 근거 및 NX에서 측정한 벽시계 한계 공개 |
| SHOULD | 1.0m/s 속도별 성능의 독립 재현, 300초 정상 내구, 새 actor 명시적 INIT 이후의 복구 실증 확대, 실사용 부하·GUI/계측 비교, 품질을 지킨 NX 영상 wall 프로파일. 원래 동일 actor 재승인 목표는 OPEN 추적 |
| COULD | 2.0m/s 이후 속도 확대, 160-bin 및 HV50 단일 가설, 고성능/저전력 비교, 15–20km/h, Thor·PREEMPT_RT를 별도 연구로 계획 |
| OUT OF SCOPE | 12/13 핵심 마감에서 미채택 DDS 내부 race·Zenoh qualification, MCU/전기적 CAN 양산 보장, 양산 수준 전체 ODD/인증·셀별 열화 모델. 연구 이력·당시 FAIL은 계속 조회 가능 |

**15–20km/h의 별도 비용.** 4.17–5.56m/s는 v3의 1m/s 완료 회차보다 크게 빠르다. 같은 유효 감속이면 제동거리의 속도 제곱 항은 약 17–31배다. 요청 1m/s²조차 20km/h 이상적 정지만 5.56초로 현재 제동 5초를 넘는다. 15km/h도 이상적 4.17초 뒤 ramp·dwell 여유가 작다. M8의 다른 30km/h fixture는 별도 10초 예산을 사용했다. 더 긴 직선/곡률·가속 구간, SOC/회생·마찰 한계, 속도별 PI·조향·차선, 원거리 인지와 정지 여유·fault matrix를 새로 확보해야 한다. NX 분산 아키텍처 학습의 완료 요건으로 삼을 이익은 작다. 높은 속도의 실증을 주요 목표로 바꿀 경우 모델 보정·안전거리 산정·동일 조건 반복을 독립 마일스톤으로 재견적한다. [정차 물리와 속도별 한계](../docs/test-plan/normal-stop-30-contract-review.md) · [기존 속도 확장 순서](../docs/roadmap.md)

## G. 프로젝트 책임자가 승인할 사항

1. **개발 시험 권한과 최종 범위.** 제한된 M12-3를 R3/R4 전체 성공 전에 허용할지, 12/13 완료 주장을 “Orin NX 저속 wall 제어·보호 + 분산 AI simulation-time 기능”으로 한정할지 결정한다. 기존 Reference wall·300초·동일 actor 복구는 별도 상태로 공개한다.
2. **기록 계약.** Runtime의 필수 원장, 선택 trace, 누락 표시와 실패 시 동작을 사전 승인한다. 동일 원본으로 최소 감사의 동등성을 보이기 전에는 기존 full 기준을 적용한다.
3. **정차 revision.** 2.5초를 과거 fixture 비교값으로 보존하고 저속별 물리 거리·시간, 60ms 확인, 원래 lease/ACK·HV-off, terminal 관찰을 별도로 평가할지 결정한다. 7.5초를 합격 한도로 일괄 적용하지 않는다.
4. **시간·물리 계약.** 첫 Runtime 후보는 2/4ms, 30/30ms HV, 2ms reserve·50ms clock, 320 solver·1ms 적분을 유지할 것을 권한다. 차후 30/50 또는 160 실험은 원인·영향·독립 검증 예산을 보고 별도 승인한다.
5. **인지·플랫폼·ODD.** 영상 Runtime 권한은 기존 인지 품질과 실제 정차·fallback을 충족한 후보로 한정한다. Thor, PREEMPT_RT, DDS 내부, 고속/전체 ODD를 핵심 일정에서 이관하고, 미수용 항목의 책임자와 재개 조건을 기록한다.

가장 먼저 실행할 후속 작업은 **기존 long01·long03·curve01·curve02·curve201의 같은 사건을 읽는 분야별 판정표를 고정하고, optional writer만 분리한 한 후보를 봉인 v3와 비교하는 것**이다. 이 한 번의 대조로 기록 간섭이 줄어든 정도와 여전히 남는 NX 실행 누락·정상 명령 여유를 각각 확인할 수 있다. [v3 원본 목록과 재감사 명령](m12-v3-acceptance.md)

<a id="m14"></a>

## H. 60km/h 실시간 자율주행 확장성과 M14 후보 로드맵

**분산 ECU 구조를 유지하면서 단계적으로 속도를 올릴 수 있다. 현재 설계에서 먼저 바뀌어야 할 것은 주행을 허용하는 관측 거리와 속도 범위다.** 2m/s(7.2km/h)는 현재 통합 시험의 상단이다. v3에서 2m/s 직선은 wire writer 포화, 곡선은 정상 명령 만료로 끝났다. 20km/h에서는 이미 M11 계획·승인·학습 디코더의 2m/s 제한을 넘는다. 40km/h는 기존 Reference ODD의 **명세상 상한**이고, 60km/h는 신규 ODD다. 속도별 합격은 해당 속도에서 실제 Host–NX 폐루프가 인지·판단·제동을 제때 수행한 증거로 결정한다. M13은 앞서 제안한 저속 범위로 마감한다. [v3 속도 확대 결과](m12-v3-acceptance.md) · [기존 ODD와 변경 절차](../docs/requirements/system-requirements.md) · [M11 시험 상한](../profiles/m11-classical-v1.json)

### 속도별로 필요한 여유 거리

정지한 장애물을 평지 직선에서 만나는 경우의 크기 비교다. 차량 앞단에서 장애물 가시면까지 필요한 거리를 산정하려면 **위험 출현→유효 관측→판단→실제 제동력 형성**의 총 지연, 이후 보장할 수 있는 최소 유효 감속도, 거리·자세 오차와 최종 정지 여유를 알아야 한다. 아래는 기존 Classical 계산의 반응 항 0.25초와 장면 age 상한에 가까운 0.20초를 합쳐 지연 0.45초, 이후 일정 감속 1.0m/s²를 **가정**한 비교다. 실제 허용 지연이나 신규 합격선은 아니다. 첫 인식까지의 연속 누락, 경사, 곡선 제동, 잔류 추진, 위치 오차 및 정지 후 여유를 아직 포함하지 않았다. [PlanningRoute::limits의 거리·가용력 계산](../central/planning/classical_planner.cpp) · [실측으로 구분한 제동과 종료](../docs/test-plan/evidence/m8_stop30/README.md)

| 목표 속도 | 20ms 제어 한 주기의 이동 | 200ms 장면 나이에 해당하는 이동 | 2초 계획의 등속 진행 | 정지거리 예시 (v·0.45 + v²/(2·1.0)) |
|---|---:|---:|---:|---:|
| 2m/s · 7.2km/h | 0.04m | 0.40m | 4.0m | 2.9m |
| 20km/h · 5.56m/s | 0.11m | 1.11m | 11.1m | 17.9m |
| 40km/h · 11.11m/s | 0.22m | 2.22m | 22.2m | 66.7m |
| 60km/h · 16.67m/s | 0.33m | 3.33m | 33.3m | 146.4m |

현재 2–25m는 카메라에서 객체 가시면까지 검증한 범위다. 주행에 쓸 수 있는 거리는 그 시점의 연속된 통로에서 차체 앞단, 촬영 이후의 진행, 가림과 불확실성을 반영한 값이다. `PlanningRoute::limits`에도 가용 통로를 25m로 자르는 별도 상한이 있다. **20km/h에서는 17.9m가 25m 안에 들어간다는 산술만으로 여유를 보장할 수 없고, 40·60km/h에서는 예시 정지거리부터 현재 관측 범위를 넘는다.** 먼저 해당 속도에서 측정한 지연·보장 감속·최초 유효 인식 거리를 대입한다. 확보한 거리에서 멈출 수 없으면 더 낮은 속도만 승인한다. 움직이는 선행차에는 가능한 급제동과 상대속도 오차를 포함한 두 차량의 시간별 간격을, 횡단 객체에는 양쪽 점유 영역이 겹치는 시간과 공간을 평가한다. [World Model의 거리 좌표와 가시 통로](../docs/interfaces/metric-world-model.md) · [거리 구간별 독립 실측](../docs/test-plan/evidence/m11_metric_world_v1/README.md)

시험로 길이도 제한한다. V1의 구동 토크 상한 300Nm, 반경 0.355m, 질량 1,696kg로 계산하면 평지에서 저항·슬립·토크 상승시간을 무시해도 최대 가속도는 약 0.50m/s²다. 같은 모델에서 정지 출발 후 60km/h 도달에만 최소 약 33.4초·279m가 든다. 실제 노선에는 정속 평가창과 제동거리, grade·전력 제한까지 더해야 한다. M11 데이터 수집에 쓴 0.5m 간격 91점 노선은 총 약 45m다. 이 길이를 고속 fixture에 그대로 사용하면 인지와 제어를 평가하기 전에 가속 구간부터 부족하다. [V1 모델 매핑](../docs/interfaces/carla-plant-adapter.md) · [가속 필요조건](../central/longitudinal/reference_feasibility.hpp) · [M11 수집 노선](../profiles/m11-learned-collection-v1.json)

### 구성 요소별 재사용과 재검증

| 구성 요소 | 재사용할 근거 | 속도가 올라갈 때 바꿀 계약 또는 시험 |
|---|---|---|
| Central–Zone–Leaf | Central의 단일 계획·배분, Zone별 전달·검증, Leaf별 Actual, Host 단일 writer와 독립 보호. 속도가 바뀌어도 권한 계보와 세션 책임은 같다 | 기존 wall launcher는 0.5/1.0/2.0m/s만 선택한다. M14 전용 프로파일에서 route·센서·속도 범위를 바인딩하고 모든 owner가 동일 revision을 확인한다. 변경 후 링크/owner 상실·이전 epoch 거부·실제 보호 제동을 해당 속도에서 검증한다. [실행 진입점](m12_2r/run_integrated.sh) · [R4 보호 범위](m12-r3-stabilization.md) |
| SOME/IP·CAN/P05 | 같은 message rate·크기에서 차속 증가만으로 전송량이 늘지는 않는다. 현 0.355m 반경·무슬립 가정에서 60km/h wheel은 약 46.95rad/s이며 현 P05 wheel 필드로 표현 가능하다 | 수신기의 물리 범위·양자화·sequence, peak/슬립, SDK queue와 credit·grant·P05→apply tail을 별도로 확인한다. 영상 전송 경합도 포함한다. 필드 범위로 NX 배치나 실물 CAN 성능까지 인정하지 않는다. [Drive frame](../docs/interfaces/drive-frame.md) · [속도 수신 검증](../central/longitudinal/speed_request.cpp) · [R3 시간 경계](m12-r3-timing.md) |
| ECU 주기·watchdog | 2ms 실행 기회/4ms 독립 감시, Controller 20ms, Planner 50ms를 최초 대조군으로 쓴다. 검출·보호 선택·Actual 반응은 서로 다른 사건이다 | 60km/h에서 4ms의 이동은 0.067m, 100ms의 이동은 1.67m다. 4ms 감시만 통과해도 차량은 이후 제동 형성 동안 더 진행한다. 각 owner에서 최악 위상·누락과 실제 제동까지의 거리 예산을 측정하고 초과에 기여한 작업만 재배치한다. 상태 표시·진단 export에 차량 제어 시한을 부여할 이유는 없다. [시간 요구](../docs/requirements/timing-requirements.md) · [주입별 물리 응답](m12-r3-stabilization.md) |
| 센서·명령 freshness·HV dependency | 원본 취득/부모 expiry·bounded clock·PrePhysics 재검사와 2ms reserve를 유지한다. 거부한 입력은 연령을 갱신하지 않는다 | 30ms Actual age는 같은 등속 가정에서 2m/s의 0.06m, 60km/h의 0.50m에 해당한다. HV 파생 예산을 30→50ms로 늘린다면 추가 노출은 각각 0.04m와 0.33m다. 시간상 겹치는 age·전송·dispatch를 중복 합산하지 말고 원천→apply 연속 시간축으로 잔여 거리를 계산한다. 저속 HV50 자격을 승계하지 않는다. [clock 계약](m12-clock-contract.md) · [HV50의 실제 검증 범위](../docs/test-plan/evidence/m7_carla_wall_guard/carla-runtime/hv-budget-v1/README.md) |
| CARLA 물리·actuator·solver | 10ms world·1ms actuator·320 solver bin, NoDrive 매핑과 signed work/EV 원장을 대조군으로 유지한다. V1의 후륜 토크·압력/제동 law는 고정 가상 모델이다 | 속도별 가속 가능 거리, 브레이크 rise·잔류 토크, 회생 제한/고SOC와 마찰제동만 남은 조건, 곡선에서 제동 시 차선 이탈·wheel slip·solver 민감도를 검증한다. 60km/h의 운동에너지는 같은 질량에서 30km/h의 4배다. 160-bin 후보는 새 속도·곡률에서 거리·응답·에너지 동등성 확인 전까지 사용 근거가 없다. [V1 물리 매핑](../docs/interfaces/carla-plant-adapter.md) · [M8 실제 정차](../docs/test-plan/evidence/m8_stop30/README.md) |
| SpeedPI·Pure Pursuit | M8은 30km/h 고정 S01/S02/S03 v2에서 종·횡 제어를 검증했고 S02 횡오차 p95는 0.027832m였다. 모델/입력·route를 고정한 회귀 대조군으로 가치가 있다 | `SpeedPI::kMaxTargetMps`, Pure Pursuit의 속도 검사 및 가속 가능성 검사에 40km/h 한계가 있다. 경계 바로 아래에서도 실제 overshoot가 feedback 검사에 미치는 영향을 확인한다. 승인 속도·유효 측정 범위를 구분하고, 속도별 이득·포화/anti-windup·lookahead·조향각/각속도·최고 횡가속을 실측한다. 40 초과는 별도 revision이다. [SpeedPI 한계](../central/longitudinal/speed_pi.hpp) · [횡제어](../central/lateral/pure_pursuit.cpp) · [가속 가능성 검사](../central/longitudinal/reference_feasibility.hpp) · [M8 결과](../docs/archive/milestone-reviews.md#m8) |
| Localization·Metric World Model | GNSS/IMU/wheel EKF, 촬영 시각 pose, RGB/Depth의 동일 frame·보정 및 관측/예측 구분을 재사용한다 | Localization은 wheel 절댓값 >40/3.6m/s를 거부한다. 속도별 yaw·위치·속도 오차와 timestamp skew, GNSS 공백·wheel slip 때의 불확실성을 검증한다. 긴 관측 거리에서는 yaw 오차가 횡위치 오차로 확대된다. 현재 평탄·ego 정렬 통로와 폐쇄 fixture의 근거리 사각 가정을 새 ODD에서 재검토한다. 곡선 앞쪽의 차량 외곽 전체가 관측되는 거리까지만 진행한다. [Localization 검사](../central/vehicle_state/localization.cpp) · [EKF 실측](../docs/test-plan/evidence/m11_localization_v1/README.md) · [거리·통로 구현](../central/world_model/metric_world_model.cpp) |
| Perception | 품질 기준을 통과한 Reference와 동일 노출 기반 거리 추정·시각 계보, 독립 GT 평가 방법을 유지한다 | 정지거리 밖에서 차량·보행자·작은 표적을 **처음 유효하게** 검출·거리화하는 거리, 거리대별 recall·오탐·상대속도 오차·연속 누락·장애물 없는 통로를 측정한다. 10Hz에서 한 프레임을 놓칠 때마다 60km/h 등속 이동이 약 1.67m 늘어난다. 모델/FOV/ROI·해상도를 바꾸면 원거리 해상력과 곡선·횡단 시야를 함께 재검증한다. [현 센서·거리 fixture](../profiles/m11-metric-world-v1.json) · [NX의 지연·원거리 품질 비교](m12-1c-orin-nx.md) |
| Learned Planner·학습 데이터 | M11의 도로/seed 분리 48·16·16 episode, 봉인 ONNX·decoder·독립 replay, 실제 사용/거부와 Classical 전환 분석을 재사용한다. F04는 ego 상한 2m/s·선행차 1m/s였다 | 학습·내보내기의 속도 디코더도 0–2m/s로 제한한다. 12개 50ms 간격의 입력, 0.1초 간격 21점의 2초 출력, 최대 8개 객체와 경로 표본 범위를 점검한다. 60km/h에서는 2초만으로 33.3m를 진행한다. 단기 궤적은 유지할 수 있으나 그 뒤까지 독립적으로 멈출 수 있는 통로가 필요하다. 속도별 급감속·가림·곡률 전환·긴 접근을 포함해 노선/사건별로 데이터를 분리하고 새 holdout을 봉인한다. horizon/shape 변경 시 decoder·학습/ONNX·native 동등성을 재검증한다. [저속 데이터 범위](../docs/test-plan/evidence/m11_learned_v1/README.md) · [디코더 범위](../physical_ai/learned_planner/model.py) · [계획 인터페이스](../docs/interfaces/learned-planner.md) · [F04 결과](../docs/test-plan/evidence/m11_following_v1/README.md) |
| Safety Supervisor·충돌 여유 | `PlanGate`와 `PlanSupervisor`가 후보를 독립 심사하고 실제 사용 시점에 다시 검사한다. 유효한 Classical로 전환하고 공통 입력/두 후보가 무효면 보호하는 구조를 유지한다 | 현재 `PlanningRoute`는 상한 2m/s, pose 속도 >2.2m/s를 거부하고, gate는 목표와 각 궤적점을 2m/s 이하로 검증한다. 4204의 headway 1.6초·closing time 2.2초는 저속 근거다. 속도별 최소 간격·선행차 최대 제동·ego 최소 보장 제동·원본 age·제동 형성·최종 잔여 거리를 포함한 독립 oracle로 판단한다. 곡선 NormalStop은 현재 gate가 직선 정지 방향도 확인하므로 곡선 내 정지 시 실제 swept path를 재검증한다. [계획 한계](../central/planning/classical_planner.cpp) · [PlanGate](../central/safety/plan_gate.cpp) · [사용 시점 Supervisor](../central/safety/plan_supervisor.cpp) · [4204 예산](../profiles/m11-following-v1.json) |
| Orin NX·Host 전송 | NX 제어/인지와 Host CARLA의 분리, 프로세스별 부하·원본 clock·링크별 측정 방법을 재사용한다 | 2K·M960 단독 p95 192.35ms, A6-N warm 30쌍 tick→결과 ACK p95 88.91ms지만 독립 보행자 recall 29.22%였다. 1GbE로 2K raw RGB/Depth 10Hz를 보내는 데 필요한 payload는 2.517Gb/s다. 속도를 높일 때의 부담은 원거리 품질과 유효 장면 공급을 동시에 확보하는 데서 생긴다. 네트워크/codec→추론→소비→Actual을 전 stack·열평형 부하에서 측정한다. 측정/품질을 함께 만족하는 조합이 없으면 NX의 검증된 최고 속도를 기록하고 링크·센서·연산 변경을 별도 결정한다. [링크 실측](m12-0-orin-nx.md) · [NX 성능·품질](m12-1c-orin-nx.md) |

**곡선의 최고 속도는 구간별로 정한다.** 곡률 절댓값 κ에서 횡가속 요구는 v²κ다. 현재 Classical의 곡선 가속도 계수 0.75m/s²를 예로 들면 반경 100m에서 속도 상한은 약 31.2km/h다. 60km/h 직선에서 이 곡선까지 속도를 낮추려면 지연 중 이동량에 `(v진입²−v곡선²)/(2·a_min)`을 더한 거리만큼 앞에서 감속을 시작해야 한다. 현재 `PlanningRoute::limits`의 곡률 조회 구간은 전방 8m로, 60km/h에서 0.48초 거리다. 지도상 더 먼 곡률을 미리 읽고 실제 관측으로 확보한 장애물 여유와 별도로 확인한다. 횡가속과 제동을 동시에 요구할 때의 a_min, 조향 slew, 차선 내 정지 경로는 CARLA Actual로 검증한다. [현재 곡률 계산](../central/planning/classical_planner.cpp) · [조향·원본 pose 계약](../docs/interfaces/lateral-route-controller.md)

### M13 설계에 남길 경계

- **그대로 유지할 것은 역할과 증거의 의미다.** 실행 기회와 제어 주기를 구분하고, clock domain·원본 age·부모 expiry·실제 P05/Actual·단일 EV·독립 보호를 보존한다. 이후 Runtime 기록을 단순화할 때는 적용 시점의 실제 속도·경로/프레임·보호 사유를 필수 원본에 연결할 수 있어야 한다. 상세 wire 보존량과 디스크 대수는 속도별 안전 요구가 아니다. [현재 기록 계약](m12-2r-orin-nx.md) · [R3 시간 계약](m12-r3-timing.md)
- **속도에 종속되는 값은 승인한 ODD·차량 모델·프로파일 revision에 귀속한다.** 향후 변경할 때 목표 상한, 입력 유효 범위, 곡률 선행 거리, 실측 최소 감속·정지거리, 센서 유효거리·최장 공급 공백, 계획 horizon을 함께 대조한다. producer와 독립 gate의 정책 revision 일치를 확인하고 잘못된 조합은 INIT에서 거부하도록 제안한다. 기존 저속 자료와 독립 oracle은 변경 전 기준으로 남긴다. [Reference 개정 경계](../docs/requirements/system-requirements.md) · [계획 입력과 권한](../docs/interfaces/classical-planner.md)
- **M13에서 선행 구현할 항목은 없다.** 저속 반복, writer 분리, 정차 단계를 우선한다. 이번에 확인한 2m/s·40km/h 제한과 25m 검증 범위를 M14-0의 변경 목록으로 인계한다. M13 완료에 고속 데이터 수집·재학습·새 센서·새 watchdog 수치를 추가하지 않는다. [M13 작업 순서](#m13-roadmap)

### M14 후보 로드맵

모든 속도 단계에서 같은 순서를 적용한다. 측정된 차량 제동과 센서 유효거리로 허용 속도를 먼저 계산하고, 폐루프 simulation-time에서 물리·제어 기능을 확인한 뒤 **동일 시나리오를 Host–NX wall에서** 독립 세션으로 반복한다. 각 단계 전 지도/seed, 실제 평가 속도대와 유지 구간, 곡률·차로, 최악 선행차 행동, 객체 크기·가림/출현 거리, 부하·clock, 허용 횡/방향 오차·과속, 최소 정지/추종 여유·허용 miss·반복 수를 고정한다. GT는 독립 평가에만 사용한다. [기존 시나리오·차량 성능 지표](../docs/test-plan/scenario-baseline.md) · [M11 기능 시험과 fallback](../docs/test-plan/m11-functional-protocol.md)

| 단계 | 진입과 네 가지 필수 장면 | 종료 근거와 다음 단계 |
|---|---|---|
| **M14-0 · 요구사항·ODD 재정의** | M13 저속 완료 범위·미결 인계. 2m/s의 실패 원인과 정상 정차/보호 기준을 대조한다. 맑은 낮·건조 포장·고정 차선 등 시작 ODD와 제외 조건을 정한다. 20/40/60 각각 직선·곡선·선행차·정지/횡단 장애물의 검증 노선을 정하고, 가속·감속에 충분한 거리와 실제 가시구간을 산정한다 | 속도별 요구–시험표와 제동·시야·지연 예산, 소스의 상한 목록, 필요한 데이터와 NX 실측 계획 승인. 20km/h 개발 진입 전에 저속 분산 기초의 정상 반복·원래 권한 만료·독립 보호가 설명돼야 한다. 40km/h까지의 기존 Reference와 60km/h 확장 revision을 별도 식별 |
| **M14-1 · 20km/h** | M8 30km/h 노선·Actual 회귀와 M11 F01–F04를 대조군으로 사용. 새 추정 pose로 직선 가속/유지, 지정 곡률에서 감속·추종, 선행차 정속→감속 추종, 정지 차량·보행자 인식→정차를 20km/h 프로파일에서 검증 | 목표 속도에 도달한 유효 구간, 실제 궤적 오차·최소 외곽 간격·첫 제동 Actual·정지거리·HV-off/EndAck와 wall 여유를 제시. Classical 권한부터 검증하고 Learned는 해당 속도 독립 품질·gate 통과 전 shadow. 어느 경로가 승인됐는지 기록 |
| **M14-2 · 40km/h** | 20km/h wall 반복·보호 및 40km/h 예산 충족이 진입 조건. 직선에서 지속 주행/정차, 곡률 변화 전 사전 감속과 곡선 내 정지, 선행차 급제동·가림 후 재관측, 원거리 장애물 최초 인식/정차를 시험한다. 40km/h 경계에서 overshoot·센서 오차·보호가 일관되게 처리되는지도 확인한다 | 차선 및 충돌 여유, sensor dropout/late-command 시 실제 정차, NX 동시 부하와 기록 완전성을 반복 확인. 25m 밖 품질·유효거리 및 제동 근거 부족 시 낮은 속도를 유지한다. 수용은 새로 정의한 노선·조건에 한정 |
| **M14-3 · 최고 60km/h** | 40km/h 수용 및 새 ODD·속도 한계 revision 승인 후 진행. 충분히 보이는 직선에서만 60km/h 유지, 곡선 진입 전 속도 저감, 고상대속도 선행차 급제동·cut-in, 원거리 정지 장애물/횡단 진입을 시험한다. 물리적으로 회피 가능한 등장 거리와 이미 회피 불가능한 고장 주입은 별도 기록한다 | 실제 인지→계획→Controller→P05→물리 제동의 전체 wall 분포·누락·최소 거리, 반복 정상/독립 보호·종료·에너지, 동시 열/통신 부하를 같은 버전에서 확인한다. 인식범위·제동여유·NX 공급 중 하나라도 부족하면 그 속도는 미수용. 고속 Learned 권한을 주장하려면 미사용 노선·seed 평가와 실제 선택·fallback까지 별도 통과 |

각 단계의 최종 보고에는 **승인된 최고 속도와 곡선별 제한 속도**를 함께 적는다. 차선 유지, 가시구간에 맞춘 감속, 앞차 또는 장애물까지 남은 거리 안에서의 정지를 같은 실행물의 독립 기록으로 연결한다. 저속 결과를 그대로 재사용할 수 있는 부분은 계보·프로토콜·원장과 재현 절차다. 속도별 시야·거리·시간·차량 반응의 충족 여부는 M14 각 단계가 자체 증명한다.
