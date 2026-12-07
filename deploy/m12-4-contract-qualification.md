# M12-4 저속 시간 계약 검증과 NX 실시간 계획 연결

2026-12-07, CARLA Host와 Orin NX. 기준 `b8b946d9`, 구현 `f23495cd`, 독립 계획 감사 `e19b1183`, 전·후처리 측정 `9dbb5e0f`, 최종 NX 후보 선택 `881d89ad`. 회차 ID, 원본 해시, 실행 조건, 최초 오류, 지연 분포 및 종료 기록은 [회차별 JSON](m12-4-contract-qualification.json)에 있다.

**30/50ms는 시험 후보로 유지하고 기본값은 30/30ms로 둔다. M12-5 차량 제어 권한은 보류한다.** 50ms 후보에서 정상 직선·곡선의 물리 정차, HV-off와 양단 EndAck가 실제로 성립했다. 독립 입력 상실에서는 차가 정지한 뒤에도 고전압 버스가 약 400V였다. 실제 NX에서 Classical·Learned 후보 생성과 Supervisor 선택까지 연결했지만, 정상 속도 대역에서 30초 동안 유효 장면이 계속 공급되는 인수 조건은 충족하지 못했다.

## 저속 계약과 정상 정차

10ms 물리, 1ms actuator, 320 solver, 2ms ECU 기회와 4ms watchdog, 제어 50Hz, 계획 20Hz, bounded clock을 사용했다. Wheel source/dependency와 HV source는 각각 30ms, Wheel/HV skew는 20ms다. `m12-wall10-hv50-v1`은 0.5m/s 고정 직선·곡선의 CARLA에서 Drive가 수용하는 **HV dependency 하나**를 50ms로 둔다. 기본 Reference는 30ms다. Host 인자, Host Plant 초기 응답과 NX Drive 적용값을 대조한다. 앞선 5ms 실험에서 예산을 분리한 근거는 재사용하고 10ms 결과는 별도 평가했다. [ADR-0066](../docs/archive/design-decisions.md#adr-0066)

기준 데이터에서 AI 곡선 물리 프레임 714의 wheel/HV source age는 20.376ms, HV dependency는 30.137ms였다. 비영상 정상 정차 후 직선 4870, 곡선 4192는 각각 30.107ms와 30.014ms였다. 세 경우 모두 원래 입력이 있었고 skew는 0이었다. 후자의 oldest input은 두 프레임 전 실제 actuator proof였다. 해당 **세 관측값**은 50ms 이내다. 이후 회차 전체의 판정은 각각의 실제 타임라인에서 계산했다. [기준 회차 및 원인](m12-4-continuous-ai.md)

| 회차 | HV dep. ms | solver 기록 | 정상 물리 프레임 | 속도 대역 s | 보호 프레임 | EndAck | 공동 인수 |
|---|---|---|---|---|---|---|---|
| straight-plain-2 | 50 | full work | 154 | 0.000 | 4665 | 없음 | 실패 |
| straight-plain-50 | 50 | reference means | 3429 | 30.170 | 0 | 있음 | 통과 |
| straight-plain-ref | 30 | reference means | 3429 | 30.180 | 0 | 있음 | 통과 |
| straight-smoke-50 | 50 | reference means | 1233 | 8.210 | 0 | 있음 | 통과 |
| curve-plain-2 | 50 | full work | 3430 | 30.170 | 423 | 없음 | 실패 |
| curve-plain-50 | 50 | reference means | 3429 | 30.170 | 0 | 있음 | 통과 |
| curve-plain-ref | 30 | reference means | 3429 | 30.180 | 0 | 있음 | 통과 |

같은 실행물과 reference means에서 두 예산 모두 직선·곡선 각 1/1을 통과했다. 과거 경계 초과를 후보가 수용할 수 있다는 관측은 남지만, 이 A/B에서는 정상 가용성 향상을 구분할 수 없었다.

동일 실행물의 Reference와 50ms 최초 후보는 reference means로 비교한다. `plain-2` 두 회차는 전체 solver work를 기록한 별도 조건이다. 고정 조건 직선·곡선 각 3/3 인수는 미달이다.

정상 주행 시 Central이 speed/curvature 요청을 소유하고 Front/Rear와 Leaf가 원천 입력을 검사해 실제 상태를 발행한다. NormalStop은 감속과 물리적 정지 증거를 받아 lease를 인계하고 Power/BMS가 개방을 확인한다. Plant는 최종 applied torque·coil 및 구간 시작 wheel로 에너지를 정산한다. NX와 Host가 같은 마지막 물리 frame/count와 WAL durable frame을 확인하고 EndAck 후 종료한다. 정차 후 Front 슬롯 정책은 그대로 적용했다. 후보의 최초 30초 직선/곡선은 목표 대역 30.170s/30.170s, 보호 프레임 0, 각각 4,900건 정산과 양단 프로세스 종료를 기록했다. 최종 durable frame은 5223/5413이었다. 제동 시작, 정지거리, 개방 시간, Front/Rear 인계와 경로 오차는 JSON의 `stop`, `first_stop_lease`, `route`에 있다.

정상 종료 회차에도 teardown 때 보호·gate 폐쇄 이벤트가 기록된다. JSON의 최초 Drive snapshot이나 종료 이벤트 단독으로 주행 중 고장을 판정하지 않고, 물리 보호 프레임·NormalStop·EndAck의 순서를 대조했다. 정상 정차의 시간 예산 변경과 보호 종료 경로의 변경을 분리했다. 이전 주행 proof가 실제로 계산에 들어간 구간은 원래 source로 보존했다. 확인한 자료에는 그 구간을 소급해 대신할 더 최근의 실제 actuator 관측이 없었다. 보호 시험에서는 Central이 고장을 선언하자마자 시험 프로세스를 끝내던 경로를 수정했다. 센서 상실을 명시한 회차에 한해 정상 gate를 닫고 같은 epoch의 durable End까지 처리한다. 상위 시험의 정상 주행 oracle과 독립 물리 보호 판정을 각각 기록한다. NX Plant/Central/Front/Rear는 실제 exit code를 사용했다. 다섯 Leaf는 각 PID의 종료 기록과 부모 종료를 확인했다. 기존 harness가 개별 Leaf wait status를 따로 보존하지 않는 한계가 있다.

## 의도적 입력 상실과 보호

실제 구동 중 NX Plant에서 wheel 또는 HV의 마지막 **값·sequence·source·dependency**를 함께 고정했다. coil은 Host에서 실제 출력 비트와 원래 source를 고정했다. 경계 시험에서는 두 프로파일의 허용값 바로 전, 정확한 경계, 1ns 초과를 비교했다. 기존 command/parent expiry, 같은 identity의 재발행 거부, 실행 감시는 기존 코드와 회귀로 검증했다. 아래 지연은 가장 이른 인증된 주입 시각을 기준으로 하며, 압력은 차륜 토크가 0인 상태에서 처음 1MPa를 확인한 물리 프레임이다.

| 회차 | 검출 ms | 0토크 ms | 1MPa ms | 정지거리 cm | 물리 응답 | EndAck | 최종 NX 버스 V | 전체 |
|---|---|---|---|---|---|---|---|---|
| straight-coil-30 | 23.74 | 28.52 | 228.49 | 2.86 | 예 | 예 | 399.98 | 실패 |
| straight-coil-50 | 43.94 | 48.37 | 248.36 | 3.34 | 예 | 예 | 399.98 | 실패 |
| straight-hv-30 | 19.54 | 28.30 | 228.34 | 2.79 | 예 | 미입증 | 399.98 | 실패 |
| straight-hv-30-drain | 19.38 | 27.93 | 227.92 | 2.78 | 예 | 예 | 399.98 | 실패 |
| straight-hv-50 | 21.18 | 28.22 | 228.23 | 2.81 | 예 | 예 | 399.98 | 실패 |
| straight-wheel-30 | — | — | — | — | 미입증 | 미입증 | — | 실패 |
| straight-wheel-30-drain | 23.33 | 23.88 | 228.15 | 2.80 | 예 | 예 | 399.98 | 실패 |
| straight-wheel-50 | 23.23 | 23.88 | 227.81 | 2.81 | 예 | 미입증 | 399.98 | 실패 |
| straight-wheel-50-drain | 24.19 | 24.93 | 228.90 | 2.81 | 예 | 예 | 399.98 | 실패 |

비교 가능한 보호 종료 회차에서 wheel 검출은 30/50ms 각각 23.33/24.19ms, HV 검출은 19.38/21.18ms였다. coil 검출은 23.74→43.94ms, 제동 압력 도달은 228.49→248.36ms, 정지거리는 2.86→3.34cm였다. 이는 0.177m/s 부근에서 한 번씩 측정한 결과이며 후보 예산에는 실제 보호 지연 비용이 있다. 정지거리의 시작은 주입과 결합한 마지막 실측 이동 위치다. `wheel-30` 최초 시도는 자극 이전의 HV dependency 만료로 중단되어 wheel 상실 검출 자료로 사용할 수 없다. `*-drain`은 종료 처리를 수정한 뒤의 재검증이다. 초기 회차의 원래 결과도 분모에 보존했다. 보호 상태에서 원래 coil source가 고정되면, EV 계산에 같은 오래된 원천이 계속 들어간다. 예를 들어 HV50의 마지막 acquisition과 coil 원천은 약 6.3초 차이이며, 원본 coil bits=3, 버스=399.979V였다. Power watchdog은 실제 토크와 current가 기준을 충족하고 **fresh한 current로 20ms**를 확인한 뒤 개방한다. Power 자체의 source/dependency 한도는 50/70ms다. 정지·EndAck만으로 HV-off를 판정할 수 없다. 다음 변경에는 보호 소유자가 실제로 관측한 contactor·pack current의 독립 원천과 최근성 증거가 필요하다.

최종 AI 조건의 공동 인수는 직선 **0/1**, 곡선 **0/1**이다. 각 분모에는 첫 실패가 포함된다.

## Host 물리와 입력 공급

| 회차 | 취득 간격 최대 ms | 적용→취득 시작 | 취득 창 | 취득 끝→wire | wire→NX 범위 | NX→Drive/Power/BMS |
|---|---|---|---|---|---|---|
| curve-atomic-1 | 14.18 | 1.42 | 0.06 | 1.39 | 0.38–0.94 | 0.26/2.36/6.88 |
| curve-capture-50 | 40.03 | 0.93 | 0.05 | 1.06 | 0.15–1.25 | 4.20/9.52/14.14 |
| curve-coherent-1 | 44.12 | 1.00 | 0.05 | 1.14 | 1.48–2.09 | 0.32/2.76/7.32 |
| curve-fallback-1 | 50.91 | 1.02 | 0.05 | 1.28 | 1.53–2.01 | 0.29/2.97/7.62 |
| curve-plain-50 | 12.02 | 1.15 | 0.05 | 1.32 | 0.21–0.64 | 2.63/3.34/7.77 |
| curve-standard-50 | 22.48 | 1.23 | 0.06 | 1.84 | 0.34–0.85 | 0.41/3.73/7.35 |
| straight-coherent-1 | 75.14 | 0.94 | 0.05 | 1.03 | 0.51–1.10 | 3.74/9.44/3.93 |
| straight-fallback-1 | 70.68 | 0.96 | 0.05 | 1.31 | 1.62–2.19 | 2.97/7.40/8.72 |
| straight-plain-50 | 12.66 | 1.23 | 0.05 | 1.32 | 0.28–0.79 | 2.03/2.52/7.05 |
| straight-standard-50 | 92.59 | 1.03 | 0.06 | 1.71 | 0.00–0.75 | —/—/— |

위 표는 전체 물리 receipt의 취득 간격, 실제 전송·소비를 같은 원천으로 연결할 수 있는 프레임의 p95다. 적용부터 취득 시작까지는 solver를 포함하는 물리 구간 전체이고, 취득 창은 wheel/EV를 포함한 공동 관측이다. 개별 solver 함수나 개별 센서의 배타적 CPU 시간을 추정하지 않았다. Host 송신부터 NX 복호화는 clock bridge가 인증한 하한·상한을 함께 산출한다. NX 하위 표본은 실제로 기록된 최초 release만 포함한다. 통합 증거가 없는 조기 보호 구간은 제외 사유와 표본 수를 JSON에서 확인할 수 있다.

최초 카메라 전용 곡선과 일반 Nano 직선은 여섯 번째 물리 프레임에서 정상 권한 획득 전에 각각 약 30ms, 33ms의 release→apply 지연을 보였다. 50ms HV 예산으로 wheel 공급 지연이나 4ms watchdog을 고칠 수 없다. 정상 여부·보호 전환 시각과 CPU 관측을 함께 보았고 추론을 직접 원인으로 특정하지 않았다. 전체 solver work 기록 회차와 `STRATADRIVE_M12_REFERENCE_SOLVER_MEANS=1` 적용 회차는 별개다. 둘 다 물리 solver 320을 사용한다. 직선 `coherent-1`에서는 NX Plant 슬롯 95에 start/end가 없었고 monitor가 4ms deadline에서 15.843µs 뒤 이를 검출했다. 이후 Drive의 wheel source/dependency 및 HV source가 30.067ms로 만료됐다. 같은 시점 HV dependency는 40.669ms로 후보 범위 안이었다. 이 회차의 사건 순서와 커널이 해당 기회를 놓친 원인은 구분해야 한다. 초기 탐색 회차는 빌드 및 시험 시각·기동 조건도 다를 수 있어 조건 간 단순 차이를 단일 수정의 효과로 보지 않았다.

## 실제 NX 계획 경로

NX Central의 `AvailableForceEstimator`가 실제 rear·front feedback과 원래 허용 시각으로 계산한 힘, 계획 release, epoch를 읽기 전용 지역 소켓으로 보낸다. NX Plant가 먼저 받은 같은 run/epoch/ego의 물리 frame/source, Host WAL의 원래 wheel, IMU·GNSS로 갱신한 M11 EKF와 capture pose, NX Metric World Model의 장면, Host의 100ms admission ACK를 결합한다. 카메라 원본을 기본 저장하지 않으며 GT는 계획 입력으로 사용하지 않는다. 2.5초 초기 정지 요청은 EKF의 stationary GNSS 초기화를 위한 시험 조건이다. 별도 환경 변수로 명시하며 AI 유무가 주행 목표를 결정하지 않는다.

기존 M11 Classical·Learned 및 PlanSupervisor를 NX에서 실행했다. 각 후보가 실제 wall 시각으로 release+10ms까지 준비됐는지 확인한다. 기존 Supervisor에는 논리 admission slot을 전달하고, 선택 시점은 실제 NX monotonic clock으로 검사한다. 표의 준비 시한 충족과 실제 출력 지연은 다른 지표다. NX가 선택할 때 원래 pose·force·scene의 유효성을 검사한다. 독립 감사에서는 Host ACK와 출력 도착 시각을 대조한다. 첫 유효 입력 이전의 대기, 후보가 없는 경우, Classical 선택, 보호 latch를 모두 기록한다. 이 소켓에는 차량 명령 송신 경로가 없다. 잘못된 epoch, future/stale/missing force, 잘못된 물리 identity 및 수용 전·만료 후 scene의 거부는 별도 입력 회귀로 확인했다.

| 회차 | release | 실제 force | 유효 scene | Classical 후보 | Learned 게이트 통과 | 선택 C/L/보호 | 10ms 준비·유효 정상 선택 | release→출력 p95 ms | 30초 |
|---|---|---|---|---|---|---|---|---|---|
| curve-atomic-1 | 317 | 301 | 263 | 263 | 104 | 5/0/286 | 3 | 12.11 | 실패 |
| curve-coherent-1 | 93 | 77 | 67 | 67 | 53 | 11/0/56 | 11 | 12.07 | 실패 |
| curve-dwell-1 | 0 | 0 | 0 | 0 | 0 | 0/0/0 | 0 | — | 실패 |
| curve-fallback-1 | 111 | 95 | 85 | 84 | 61 | 0/0/85 | 0 | 11.49 | 실패 |
| curve-live-50 | 394 | 378 | 0 | 0 | 0 | 0/0/0 | 0 | 11.27 | 실패 |
| straight-coherent-1 | 3 | 0 | 0 | 0 | 0 | 0/0/0 | 0 | 10.33 | 실패 |
| straight-dwell-1 | 17 | 1 | 0 | 0 | 0 | 0/0/0 | 0 | 13.37 | 실패 |
| straight-fallback-1 | 17 | 1 | 0 | 0 | 0 | 0/0/0 | 0 | 10.78 | 실패 |
| straight-live-50 | 3 | 0 | 0 | 0 | 0 | 0/0/0 | 0 | 10.47 | 실패 |

곡선 `atomic-1`의 최초 보호 슬롯에서 Host가 승인한 마지막 장면은 frame 345였고 NX World Model은 이미 다음 frame 355로 넘어갔다. 양쪽 승인 사이의 짧은 공백에서 유효한 이전 장면까지 소비할 수 없었다. 이후 버전은 바로 그 이전 승인과 동일한 capture·pose만 보유한다. 매 release마다 현재 simulation/wall 시각, 원래 expiry, frame 및 session을 다시 검사한다. 새 장면에 거부 ACK가 오면 이전 승인을 쓰지 않는다. 경로 파일 또한 완전히 기록한 뒤 원자적으로 게시한다. 최초 `curve-dwell-1`의 경로 읽기 실패와 수정 전 선택은 해당 시도에 그대로 남긴다.

`curve-coherent-1`의 다음 경계에서는 pose·scene·force가 모두 유효했지만 Learned 처리를 기다리는 동안 공통 준비 시각이 release+12.369ms가 되었고 Supervisor는 Deadline으로 보호를 선택했다. 후속 `fallback` 실행물은 같은 10ms 슬롯에서 이미 게이트를 통과한 Classical과 제때 완료한 Learned를 별도로 판단한다. 늦은 후보가 이미 준비된 후보까지 무효화하는 문제를 제거했고, 독립 감사는 실제로 선택된 후보의 고유 준비 시각을 대조한다. 기존 Supervisor의 3회 연속 Learned 게이트와 보호 latch를 사용한다. 최종 곡선의 첫 입력에서는 Classical 후보 준비는 2.58ms, Learned warmup 처리는 3.10ms에 끝났지만, 실제 선택 시점에 IMU 원천이 **28.48ms**로 20ms 한도를 넘었다. 이때 장면에는 61.30ms가 남아 있었다. 원래 만료에 따른 이 보호를 실패 분모에 포함했다. 다음 NX 작업은 선택 시각에 이미 도착한 같은 세션의 더 최근 EKF 상태를 공급할 수 있는지 확인하는 것이다. 새로운 pose의 수신·처리 증거 없이 release 때 읽은 pose의 시각을 갱신할 수 없다. 최종 두 live 회차에서는 “늦은 Learned + 제때 준비된 Classical”의 실제 선택을 관측하지 못했다. 최종 실행물의 별도 NX F04 고정입력 회귀는 기존과 동일하게 50장 중 장면 38건 수용, 56개 Classical 후보, Learned 게이트 45건 통과, Supervisor Classical 13회·Learned 43회 선택이었다. 이 회귀는 live 선택 횟수에서 제외했다.

## 영상 처리와 인지 품질

| 회차 | 쌍/예정 | 정상 중 노출 | ≤100ms | <200ms | Host+NX 수용 | 종단 p95 ms | 유효 공급 최대 공백 ms | 목표 대역 연속 유효 s | 차량 공동 인수 |
|---|---|---|---|---|---|---|---|---|---|
| curve-atomic-1 | 490/490 | 150 | 479 | 490 | 468 | 96.30 | 297.86 | 2.100 | 실패 |
| curve-capture-50 | 490/490 | 0 | — | — | — | — | — | 0.000 | 실패 |
| curve-coherent-1 | 490/490 | 37 | 477 | 490 | 469 | 93.75 | 1018.01 | 0.000 | 실패 |
| curve-dwell-1 | 490/490 | 6 | 489 | 490 | 478 | 94.98 | 112.89 | 0.000 | 실패 |
| curve-fallback-1 | 490/490 | 48 | 481 | 490 | 469 | 92.26 | 1751.07 | 0.000 | 실패 |
| curve-live-50 | 490/490 | 188 | 466 | 490 | 278 | 99.56 | 198.23 | 0.000 | 실패 |
| curve-standard-50 | 490/490 | 37 | 466 | 490 | 411 | 99.97 | 397.36 | 0.000 | 실패 |
| straight-coherent-1 | 490/490 | 0 | 478 | 489 | 467 | 98.70 | 1519.23 | 0.000 | 실패 |
| straight-dwell-1 | 490/490 | 0 | 250 | 490 | 240 | 104.69 | 1800.10 | 0.000 | 실패 |
| straight-fallback-1 | 490/490 | 0 | 473 | 490 | 461 | 99.88 | 1580.89 | 0.000 | 실패 |
| straight-live-50 | 490/490 | 0 | 311 | 490 | 300 | 103.89 | 1209.61 | 0.000 | 실패 |
| straight-standard-50 | 490/490 | 0 | 22 | 485 | 18 | 109.33 | 10302.78 | 0.000 | 실패 |

정상 중 노출 수와 전체 노출 수를 분리했다. 100ms는 Host 처리 목표 및 기존 admission이며, 200ms는 원래 장면 수명이다. 두 값과 NX 검사 동시 충족 수는 다를 수 있다. `curve-atomic-1`에서 콜백 pair까지 p95 11.49ms, 압축 8.86ms, socket send 0.32ms, NX 수신·복원 20.26ms, 전처리 5.69ms, 추론 37.39ms, 후처리 4.01ms, 모델 전체 46.76ms, native metric 6.19ms였다. 동일 세션의 96개 NX 보드 표본에서 GPU 최대 98%, RAM 최대 2379MB, 접합온도 최대 61.66°C, 입력전력 최대 13.03W였다. 최종 직선/곡선은 각각 영상 490/490쌍, 100ms 이내 473/481건, Host+NX 동시 수용 461/469건이었지만 목표 속도 대역의 유효 연속 시간은 양쪽 모두 0초였다. 최종 곡선에서는 Central SpeedRequest의 원천 검사에서 주행 권한을 잃었다. 당시 grant 허용값은 1이었고, 원래 controller slot과 wheel source의 차이는 22.95ms였다. 최종 직선에서는 정상 물리 프레임 1개 뒤 Front 보호 서비스가 관측됐다. 단계가 겹치는 구간은 합산하지 않았다. 회차별 p50/p95/p99/max, 하위 프로세스의 CPU·메모리, queue high-water, 물리 취득부터 소비까지의 시간은 JSON에 있다.

원본이 남아 있는 native 64쌍을 같은 Host에서 교차 순서로 압축했다. 두 방식의 wire bytes와 복원 SHA가 64/64 일치했다. C2 RGB와 C1 Depth를 직렬 처리한 p95는 9.30ms, 독립 codec 두 개로 병렬 처리한 p95는 6.91ms였다. 이 효과는 압축 단계에서만 분리해 측정했다.

모델 비교는 기존 891장과 같은 native 64쌍을 사용했다. Nano/Small/Reference/상시 중앙 확대의 보행자 recall은 29.2/44.6/67.1/58.0%, 같은 native 고정 입력에서 전체 모델 처리 p95는 42.76/73.05/195.41/100.37ms다. 클래스·거리별 지표, 먼 차량의 최장 연속 누락, 고정 차량 깊이 오차는 [기존 독립 평가](m12-4-continuous-ai.md)에 있다. 이번에는 trial마다 네 장 중 첫 장에만 중앙 확대를 적용했다. 891장 중 231장에 두 번째 pass가 들어갔고 보행자 TP가 135에서 175로 늘었다(175/462, 37.9%). micro precision/recall은 76.90/63.65%, far 표적 recall은 47.0%다. 재사용한 독립 예측의 고정 스케줄 비교이며 새 live 종단 지연 또는 미사용 장면의 운영 품질을 증명하지 않는다.

Nano TensorRT FP32는 엔진을 생성했지만 기존 박스·confidence 동등성에 실패했다. FP16은 NX builder의 KTM `shader != nullptr` assertion으로 직렬화에 실패했고 FP16 동등성은 측정할 수 없었다. 모델 승인은 모두 보류한다. 다음 비교는 단일 pass 입력/전처리 복사, 유효 관측 공백을 고려한 선택적 ROI 순이다. 같은 자료로 최종 승인하기 전에 새 사이트·연속 보행자 장면을 확보하고 실제 100ms 종단 지연과 함께 평가해야 한다. [기존 엔진 및 동등성 근거](m12-1c-orin-nx.md)

## 재현, 회귀와 M12-5 진입

직렬 native 1,718/1,718, M4 17/17, wire 4/4, WAL 6/6, bounded clock 8/8, 카메라 3/3, live 입력·승인 5/5를 통과했다. 실행 종료 후 실제 설치 파일을 다시 읽어 원본 SHA-256 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`를 확인했다.

기준 실행물 SHA, 회차별 Host/NX SHA·환경·종료 상태, 보고서 원본 SHA는 JSON에 있다. 전용 시험 장비의 증거 루트는 `/e/stratadrive-m12-4`, 이번 실행 스크립트와 별도 분석 결과는 `contract-v1/`에 보존했다. WAL은 루트 SSD, 필수 wire와 engine spool은 별도 HDD에 두었다. bounded wire 사전 예약과 기존 저장 한도를 사용했다. 긴 회차의 SSD WAL은 최대 약 74MiB였고 마지막 확인에서 루트 SSD에는 약 54GiB가 남았다. 원래 사용자 변경 3건과 이전 원본은 보존했다.

```bash
cd /d/shin/StrataDrive
q=/e/stratadrive-m12-4/contract-v1
r=/e/stratadrive-m12-4/m124-contract-curve-atomic-1
python3 deploy/m12_2r/contract_supply.py "$r"
python3 deploy/m12_2r/continuous_performance.py "$r" "$q"/board/stats-*.jsonl
python3 deploy/m12_2r/audit_live_plan.py "$r" --plateau-ms 30000
python3 deploy/m12_2r/audit_fault.py /e/stratadrive-m12-4/m124-contract-straight-hv-50
PYTHONPATH=deploy/m12_2r:tests/integration/carla python3 -m unittest deploy/m12_2r/test_live_planning.py
```

유한 실차량 모사 실행의 공개 진입점은 `deploy/m12_2r/run_integrated.sh`와 `run_ecus.sh`다. 장비의 기존 `local.env` 및 패키지 경로를 사용하는 실제 재현 예시는 아래와 같다. 동일한 환경을 새로 구성할 때는 [기존 NX 수신 및 Host 설치 명령](m12-4-continuous-ai.md#재현과-회귀)에 다음 인자를 추가한다. NX에서 `STRATADRIVE_LEARNED_PLANNER_ORT=ON`으로 빌드한 `m11_classical_replay`와 `PLAN`을 지원하는 `m11_metric_replay`가 필요하다. 동일 route의 M8 waypoints에 `PROFILE M11-3` 헤더를 붙여 NX 계획 경로 파일을 만들고 수신기의 `PYTHONPATH`에 `tests/integration/carla`를 포함한다.

```bash
python3 tests/integration/carla/m8_route_contract.py \
  tests/integration/carla/scenarios/m8_curve30_v1.json "$NEW_POINTS"
{ echo 'PROFILE M11-3'; cat "$NEW_POINTS"; } > "$PLANNER_ROUTE"
# NX receive의 기존 옵션 뒤에 추가할 인자
# --metric-executable "$NX_METRIC" --live-planner "$NX_RUN" "$NX_PLANNER" "$LEARNED_MANIFEST" "$PLANNER_ROUTE"
# Host camera config: mode=infer, frames=run, nx_metric=true, live_planner=true,
# parallel_compression=true, retain_pairs=false.
```

새 라벨과 비어 있는 출력 폴더가 필요하다. `run-plan`은 모듈을 설치하고 종료 시 원본을 복원한다. `receiver-live`는 NX 모델·resize SHA를 확인하고 CUDA warmup 12회를 끝내야 ready가 된다. Host는 150 CARLA warmup ticks 뒤 native 세션을 연다.

```bash
export STRATADRIVE_M12_HV_PROFILE=m12-wall10-hv50-v1 STRATADRIVE_M12_SMALL_VIEWPORT=1
export STRATADRIVE_M12_LIVE_PLANNER=1 STRATADRIVE_M12_STATIONARY_INIT_MS=2500
export STRATADRIVE_M12_SHADOW_CONFIG="$q/live.json"
label=m124-contract-curve-new01
bash "$q/receiver-fallback" n 55436 "$label" curve >"$q/$label.receiver" 2>&1 &
receiver=$!
until rg -q '^ready' "$q/$label.receiver"; do kill -0 "$receiver" || exit 1; sleep .5; done
bash "$q/run-plan" runtime curve new01
wait "$receiver"
```

M12-5에 남은 우선 작업은 보호 정차 중 독립적인 current·contactor 관측과 HV-off 입증, 최초 watchdog/물리 공급 공백 해소, 동일 고정 조건에서 정상 직선·곡선 각 3/3 및 연속 장면 30초 입증이다. 모델의 보행자 성능과 계획 선택의 연속성도 확보한 뒤 폐루프 권한을 판단한다.
