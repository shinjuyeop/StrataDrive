# M12-2B 종료 검증

기준은 `ab286832`의 [비동기 CARLA 통합](m12-2b-continuation-orin-nx.md)이다.
Host CARLA 0.9.16과 실제 ARM64 Orin NX에서 시험했다. 비교 조건은 320 solver
bin, 1ms 적분, 원본 RGB·Depth 2560×1536·10Hz, D-FINE-M960 CUDA+ORT,
GRU 4202·디코더 4204, Planner 20Hz, Controller 50Hz, 최대 시험 속도 2m/s였다.

## F04 추종 회귀와 수정 경계

기존 F04 seed 29의 봉인 입력을 각 회차에서 원래 물리 receipt·wheel, 원래
Localization과 RGB·Depth 쌍으로 재생했다. 물리 궤적의 폐루프 재현과
입력을 고정한 상태의 replay 결과를 구분한다.

| 구성 | 원본 admission 일치 | 첫 admission 차이 | NX native barrier p95 |
| --- | ---: | ---: | ---: |
| A0 기존 동기식 Plant | 200/200 | 없음 | 55.42ms |
| A1 기존 스트림 | 182/200 | 138 | 22.13ms |
| A2 기존 스트림 + SocketCAN | 182/200 | 138 | 24.69ms |
| A3 기존 스트림 + SOME/IP·SocketCAN | 182/200 | 138 | 30.95ms |

기존 스트림은 물리 구간 전체에 시작 경계의 Actuation을 유지했다. 해당
구간의 1ms 실행 중 생기는 원래 coil 및 Leaf 갱신은 다음 경계까지 지연됐다.
세 스트림 구성 모두 프레임 80에 전기 적분이 갈렸다. 원본 source
`1,738,388,631ns`인 프레임 138에서는 A0가 정상 권한을 수용했지만 기존
스트림은 수용하지 않았다. 프레임 145에서 A0 제동 압력은 100kPa, 스트림은
200kPa였다. 봉인 wheel·Localization 값은 전 구간 일치했다.

수정한 스트림은 Host Plant가 구간 시작에서 받은 원본 출력으로 계산한
상태 묶음을 조건부로 보낸다. NX의 각 1ms 소비 경계는 당시 원래 wheel,
Actuation, release, protection을 대조한다. 변경이 있으면 그 원래 시각과
출력을 Host에 보낸다. Host는 같은 solver receipt와 체크포인트에서 다시
계산한다. NX는 이미 소비한 구간까지 상태 bytes가 같음을 확인한다. 일치한
표본만 ECU에 전달하며, 모든 표본을 확인한 이후 EV commit과 완료 ACK를
발행한다. 따라서 물리 경계 안에서도 데이터 의존성이 있는 Actuation 변경은
왕복이 발생한다. Synchronous SIL은 기존 경로를 사용한다.

| 수정 후 동일 봉인 입력 | 원본 admission 일치 | A0 대비 전기 표본·정산·계획 요청 일치 | NX native barrier p95 |
| --- | ---: | ---: | ---: |
| A0 동기식 | 350/350 | 기준 | 56.20ms |
| A1 수정 스트림 | 350/350 | 각각 350/350 | 79.77ms |
| A3 수정 스트림 + SOME/IP·SocketCAN | 350/350 | 각각 350/350 | 81.17ms |

A1의 native proof bytes는 A0와 350/350 일치했다. A3의 proof에는 실제
SocketCAN 프레임 표현 차이가 있었으며 수용 결과·전기 적분·원본 계획
요청은 일치했다. 수정된 스트림의 처리 비용은 재생 비교에서 늘었다.
원본 F04에 들어 있던 Learned 입력 snapshot 26개, GRU raw output 15개,
4204 following/adjusted 궤적 15개는 수정 A3의 계측 회차 두 번에서
모두 일치했다.

실제 CARLA의 수정 A3에서 F04 두 seed는 기존 독립 추종 기준을 통과했다.
각각 2,300/2,300을 정산했으며 ARM64 재생 416개 행이 일치했다.
두 회차의 Learned 사용률은 각각 99.51%였다.

| F04 seed | 속도차 MAE 전 → 후 (m/s) | 안정 구간 간격 p95 전 → 후 (m) | 최소 간격 전 → 후 (m) |
| --- | ---: | ---: | ---: |
| 11 | 0.241 → 0.040 | 5.031 → 4.102 | 3.503 → 3.519 |
| 29 | 0.320 → 0.136 | 5.324 → 4.426 | 3.502 → 3.529 |

F01 seed 11·29도 독립 평가에서 통과했다. 수정 전 스트림의 진행 거리는
15.069/15.071m, 안정 구간 속도 MAE는 0.00771/0.00662m/s였다. 수정 후
진행 거리는 15.151/15.151m, 속도 MAE는 0.00640/0.00636m/s, Learned
사용률은 두 회차 모두 99.02%였다.

| 수정한 A3 · 실제 CARLA | 독립 정상 평가 | ARM64 계획 재생 | 완료 물리·정산 | simulation/wall |
| --- | --- | ---: | ---: | ---: |
| F01 seed 11 | PASS | 216 | 1,300/1,300 | 0.0494× |
| F01 seed 29 | PASS | 216 | 1,300/1,300 | 0.0500× |
| F04 seed 11 | PASS | 416 | 2,300/2,300 | 0.0485× |
| F04 seed 29 | PASS | 416 | 2,300/2,300 | 0.0495× |

## Host 독립 보호

별도 보호 프로파일에서 Host의 동일 Plant Owner가 NX 소켓을 닫은 뒤
CARLA의 기존 물리 receipt와 EV 원장을 계속 처리한다. 보호권한을
활성화하려면 인가된 Host 전용 키, 마지막 정상 `session/epoch`, 마지막
정상 proof의 source·expiry, 완료된 물리·정산 경계 및 최신 Host actuator
표본이 필요하다. CARLA는 이전 정상 `NativeGate`를 폐기하고 이후 원래
P05 proof와 재초기화 시도를 거절한다. Drive는 즉시 0 요청으로 차단한다.
조향·압력은 Host Plant 측정값으로 적용하고, 보호 receipt는 전용
source identity로 남긴다. 이전 proof의 source와 expiry를 기록하고 기존
값으로 검증한다. 실제 solver receipt마다 원래 energy work를 정산한다.

F01 seed 11의 구동 중 네 SSH 채널(Control, Actual, 영상, telemetry)을
끊은 회차에서 독립 fault 감사가 통과했다. 이전 물리 구간 401/401과 보호
구간 50/50을 정산했다. 최초 속도는 0.531m/s, 마지막 속도는
−0.00049m/s였다. 차단 시작부터 Host 검출까지 7.67ms, Host가 보호 stage를
승인받기까지 50.41ms였다. 기존 보호 브레이크는 첫 보호 물리 구간 시작부터
210ms의 **시뮬레이션 시간**에 1MPa에 도달했다. 10개 구간의 정차 유지까지
500ms의 시뮬레이션 시간이 진행됐다. 정차 후 원래 정상 proof의 재수용도
거절됐다. 종료된 원장을 다시 열어 451개 receipt와 commit을 확인했다.

| 실제 고장 주입 | 검출 wall ms | 보호 stage wall ms | 첫 구동 토크 0 receipt wall ms | 1MPa receipt wall ms | 정차 유지까지 wall s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control·Actual·영상·telemetry 연결 상실 | 7.67 | 50.41 | 85.29 | 1,980.52 | 4.46 |
| Control 연결 상실 | 5.86 | 53.26 | 85.55 | 1,951.53 | 4.47 |
| Actual 연결 상실 | 114.77 | 136.17 | 167.85 | 2,066.12 | 4.61 |
| Central을 포함한 NX native 프로세스 종료 | 60.76 | 83.46 | 116.08 | 2,192.90 | 4.66 |

네 회차 모두 원래 정상 401개와 Host 보호 50개가 원장에 각각 한 번
기록됐다. 프로세스 종료 회차는 원격 native 프로세스의 exit −9를 확인했다.
Central, Zone, Leaf가 같은 프로세스에 있는 배치에서 얻은 결과다.

보호 시뮬레이션은 10ms fixed-step을 써서 실제 PhysX solver work를
진행한다. 벽시계 2ms 실행 기회와 4ms 독립 감시는 종단 통합 수용에
남아 있다.

## EV 내구성과 계측

Host 경계·commit·ACK의 file 및 directory fsync를 분리해 기록한다.
`STRATADRIVE_M12_LEDGER_TIMING=1`이면 Python CARLA writer의 intent·receipt
기록도 file 및 directory fsync를 개별 계측한다. 변경 옵션
`STRATADRIVE_M12_GROUP_BOUNDARY_SYNC=1`은 이미 데이터 fsync와 링크가 끝난
Actuation 경계 이름을 같은 디렉터리의 뒤이은 durable intent와 함께
동기화한다. CARLA advance 전에 intent와 경계가 지속되고, 원본 commit과
ACK의 선행 순서는 유지된다.

정산 검증에서는 미검증 advance, receipt 뒤 단절, commit 전 종료,
durable commit 뒤 ACK 오류, ACK 유실과 중복 ACK를 검사했다. 스트림에서는
이미 stage된 원래 물리 구간의 intent와 receipt가 연결 종료 뒤 도착해도
원장을 통해 한 번만 정산되는 것을 새로 확인했다.

보호를 켜지 않은 수정 스트림의 F01 제어 단절 회귀도 완료 401/401을
정산했다. 구동 work 249.40J가 원래 solver receipt에 근거해 남았고,
종전 정상 권한으로 다음 tick을 승인하지 않았다. 첫 시도의 Control
초기 연결은 시간 초과로 물리 진행 전에 종료됐다. 새 포트의 재시도에서
독립 fault 감사를 통과했다.

다음은 전체 링크 단절 시험의 보호 전 401개 정상 물리 구간에서 얻은
Host p95다. 각 열을 독립적으로 집계했다.

| 기록 | file fsync (ms) | directory fsync (ms) |
| --- | ---: | ---: |
| 원본 Actuation 경계 | 4.10 | 3.90 |
| CARLA advance intent | 6.81 | 3.83 |
| CARLA solver receipt | 5.34 | 4.37 |
| EV commit | 5.28 | 4.01 |
| EV ACK | 4.50 | 3.90 |

같은 F04 봉인 입력 350구간을 A3에서 순차 재생한 비교 결과다.
두 회차의 admission 350/350이 원본과 일치했다. boundary·intent 700개와
solver receipt·EV commit·ACK 각 350개의 기록 bytes도 서로 일치했다.

| 계측 | 개별 동기화 | 경계·intent 동기화 묶음 |
| --- | ---: | ---: |
| 경계 directory fsync p95 | 3.92ms | 0ms |
| EV commit·ACK p95 | 17.19ms | 16.35ms |
| 봉인 입력 발행부터 receipt 기록까지 p50 / p95 / p99 / max | 72.71 / 120.23 / 127.51 / 128.52ms | 53.00 / 115.98 / 121.26 / 121.75ms |

위 시간은 준비된 원본 영상의 inference가 끝난 뒤부터 세었고, 봉인
물리 receipt를 사용했다. 파일명 동기화 한 번을 줄인 결과이며 실제 CARLA
전체 지연의 성능 수용은 별도 시험이다.

수정된 A3의 실제 F04 seed 29는 구간별 Actuation 수정 6,892회,
Host Actuation 준비 대기 p95 1.18ms, CARLA advance→receipt p95
31.74ms, EV commit·ACK p95 17.44ms, simulation/wall 0.0495×였다.
과거 같은 seed의 스트림은 0.0616×였다. 회차의 동시 호스트 작업과 시작
조건이 달라 전체 비율 차이를 단일 요인에 귀속하지 않는다.
PhysX·렌더링 내부 비용과 GUI ON/OFF 대조는 별도 성능 수용 항목이다.

## ECU 배치와 실시간 수용

Host가 CARLA, actuator response, EV 원장을 소유하고 Orin NX에서
인지·Localization·World Model·계획·제어와 8-role 차량 SW를 실행했다.
Central·Front·Rear는 실제 vSomeIP 로컬 라우팅을 사용했고, 두 vCAN에서
Zone↔Leaf의 명령과 Actual이 SocketCAN/P05를 통과했다. Zone·Leaf owner는
여전히 Central과 같은 프로세스에서 실행한다. 원래 세션의 종료와 재사용
차단은 검증했고 별도 ECU 프로세스의 재시작 및 전체 새 세션 재가입은
OPEN이다.

이전 별도 ARM64 SOME/IP·SocketCAN 시험에서 FIFO 적용 시 4ms 위반은
0건이었다. 이번 실제 CARLA에서는 FIFO 전후의 독립 2ms release, 4ms
watchdog, 부하 중 jitter·skip·starvation을 같은 구성으로 검증하지 않았다.
M960의 기존 wall-clock 인지 100ms 기준은 FAIL이다.

## 기존 11개 종료 기준

| 번호 | 판정 | 검증 범위 |
| ---: | --- | --- |
| 1 | PASS | ARM64 M4 owner 재사용 및 별도 bounded 인지 Worker 통합 증거 유지. |
| 2 | OPEN | 실제 CARLA에서 기존 SOME/IP·SocketCAN/P05 경로를 사용했다. 독립 Zone·Leaf 프로세스가 남았다. |
| 3 | OPEN | 별도 FIFO 시험의 타이밍은 검증했다. CARLA 종단의 독립 2ms/4ms 실행은 남았다. |
| 4 | OPEN | 수정된 스트림과 Host 단독 제동은 simulation-time에서 실증했다. 독립 wall-clock의 Actuation/Actual과 진행은 남았다. |
| 5 | PASS | 정상·보호의 원본 solver receipt 정산, 단절 뒤 늦은 receipt 및 ACK 복구를 검증했다. |
| 6 | OPEN | Control, Actual, 전체 연결 및 Central을 포함한 프로세스 종료의 물리 보호와 종전 권한을 차단했다. 전체 분산 세션 재가입이 남았다. |
| 7 | PASS · simulation-time | F01·F04 두 seed의 기존 정상 평가와 ARM64 계획 재생. |
| 8 | PASS | 이전 Host Live View의 실제 CARLA RGB 및 NX 검출 확인을 유지한다. |
| 9 | PASS | 기존 동기 SIL, 봉인 replay, 모델 해시, 관련 CTest 112/112, Python 4/4 및 Plant 원장 고장 시험을 확인했다. |
| 10 | OPEN | 원장 구간별 비용과 완전한 주행의 simulation/wall 비율을 계측했다. 내부 solver·렌더링 및 GUI 대조가 남았다. |
| 11 | FAIL | M960의 기존 wall-clock 인지 100ms 게이트가 미달이다. |

M12-2B 전체는 **OPEN**이다. M12-3의 본 수용 시험은 프로세스 분리,
재가입 및 통합 deadline 계측을 마친 뒤 진행한다. 현재 A3의 재현 가능한
성능 측정은 병행할 수 있다.

M4 논리 회귀는 15/16이었다. `TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`의
실패는 [변경 전 빌드에서도 재현된 항목](m12-2b-orin-nx.md#종료-기준)이다.

## 재현

실행 전 [M12-2 환경](m12-2-orin-nx.md)과 [비동기 실행 조건](m12-2b-continuation-orin-nx.md)을
준비한다. Host와 ARM64의 Release를 동일 소스로 빌드한 뒤 원본 작업
디렉터리와 구분되는 새 출력 경로를 사용한다. 스트림 header가 개정되어
Host와 NX 바이너리를 같은 버전으로 실행해야 한다. 이 회차의 NX 실행
경로는 `~/stratadrive/m12-2b-ab286832`, Host 원본은
`build/m12-2b-host/closeout/runs`에서 조회한다.

```bash
export STRATADRIVE_M12_STREAM_PLANT=1 STRATADRIVE_M12_LIVE_CAN=1 STRATADRIVE_M12_LIVE_SOMEIP=1
export M12_AUDIT_HOST="$SSH_ALIAS" M12_AUDIT_ROOT="$NX_ROOT"
STRATADRIVE_M12_ARCHIVE="$SEALED_F04" STRATADRIVE_M12_REPLAY_INTERVALS=350 \
  STRATADRIVE_M12_REPLAY_DIAGNOSTIC=1 deploy/m12_2/run_distributed.sh \
  "$SSH_ALIAS" "$NX_ROOT" "$NEW_REPLAY" f04 29 "$REPLAY_PORT"

deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_RUN" f04 29 "$CARLA_PORT"
python3 tests/integration/carla/audit_m11_classical.py "$NEW_RUN/trial" \
  --output "$ARM64_AUDIT" --native-replay "$PWD/deploy/m12_2/replay_arm64.sh"
python3 tests/integration/carla/audit_m7_1r_work.py "$NEW_RUN/trial" \
  --output "$NEW_RUN/solver-audit.json" --mutation-index "$MOVING_INDEX"
python3 deploy/m12_2/audit_stream.py "$NEW_RUN"
python3 deploy/m12_2/test_receipt_ledger.py "$HOST_PLANT" "$NEW_LEDGER_TESTS"
```

진단 재생은 원본 admission 차이가 생겨도 원본 물리 입력을 계속 재생한다.
`archive-replay.jsonl`의 `matches_archive`와 동반 `archive-diagnostics.jsonl`을
대조한다. 표준 봉인 회귀에서는 진단 플래그 없이 차이에서 즉시 중지한다.

원장 비교에선 같은 archive와 프레임 수를 사용한다.
`STRATADRIVE_M12_LEDGER_TIMING=1`을 두 회차 모두 켜고 두 번째 회차에서만
`STRATADRIVE_M12_GROUP_BOUNDARY_SYNC=1`을 켠다. `plant-stream.csv`에 Host
fsync를, `archive-replay.jsonl`에 CARLA writer의 intent·receipt와 로컬
경과 시간을 기록한다.

독립 보호는 [격리 CARLA 모듈 빌드](../tools/carla/m7_nodrive/build_endurance.py)로
같은 baseline 모듈에서 생성한 overlay를 설치한 전용 서버에서 실행한다.
원래 모듈을 백업하고 시험 종료 후 복원한다. 공유 장비에서는 실행 중인
서버가 없는 동안에만 설치·복원한다.

```bash
python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" \
  --source "$CARLA_SOURCE" --output "$NEW_OVERLAY"
python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" \
  --source "$CARLA_SOURCE" --output "$NEW_OVERLAY" --install
STRATADRIVE_M12_HOST_PROTECT=1 STRATADRIVE_M12_CUT_LANES=all STRATADRIVE_M12_CUT_AFTER=401 \
  deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_FAULT" f01 11 "$FAULT_PORT"
PYTHONPATH="$PWD/tests/integration/carla" python3 deploy/m12_2/audit_fault.py \
  host-protection "$NEW_FAULT/trial"
python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" \
  --source "$CARLA_SOURCE" --output "$NEW_OVERLAY" --restore
```

M12-2R에서 NX의 독립 ECU 8개와 vSomeIP·SocketCAN의 실제 왕복, FIFO와 watchdog을 분리 차량 시험기에서 확인했다. 기존 종료표의 전체 CARLA 분산 실행, 재가입, M960 실시간 판정은 후속 측정과 함께 [M12-2R 실측](m12-2r-orin-nx.md)에 기록한다.
