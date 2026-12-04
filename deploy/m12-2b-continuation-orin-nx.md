# M12-2B 후속 Orin NX 비동기 CARLA 통합

기준은 `93e76a32`의 [M12-2B 결과](m12-2b-orin-nx.md)다. Host CARLA 0.9.16과
실제 Orin NX ARM64에서 실험했다. NX는 기존 MAXN과 동적 클록으로 실행했다.
Reference 자산은 `ASSET_HASHES_MATCH`, Planner manifest는 revision 4204였다.
M11 Simulation-time Functional Integration 판정을 유지한다. 전체 M12-2B
분산 실시간 실행은 **OPEN**이다.

## 실행 경로와 소유권

| 경로 | 동작과 현재 범위 |
| --- | --- |
| 기존 Synchronous SIL | 기본 실행 경로다. 원본 proof, 논리 시각, 센서 및 native 모델 계약을 재현한다. |
| Asynchronous Simulation-time SIL | `STRATADRIVE_M12_STREAM_PLANT=1`. NX는 다음 CARLA 구간의 Actuation을 전용 I/O 스레드에 발행한다. Host Plant는 원본 solver receipt에 묶인 Actual·Wheel·HV·Battery 상태를 1ms 간격으로 계산해 묶음으로 보낸다. NX 1ms 제어 루프는 도착한 상태만 읽는다. |
| Wall-clock-paced SIL | 전체 분산 실행은 OPEN이다. 기존 별도 M4/M7 시험 결과는 [이전 보고서](m12-2b-orin-nx.md)에 있다. |

Host가 CARLA 물리, actuator response, EV 정산을 단독 소유한다. Host Plant는
스테이징 전에 원래 source·frame·release epoch·보호 상태, typed Actuation과
직전 coil 경계를 불변 파일로 쓴다. CARLA는 기존 P05 proof와 수용 기한을
검사한다. 완료된 물리 구간마다 320 PhysX solver 하위 구간의 원본 work를
receipt 원장에 결속하고, Host Plant는 이전 경계에서 확정한 출력과 입력으로
기존 1ms 적분을 수행한다. 다음 NX 경계에서 Host 묶음의 work bytes를 원본
receipt와 비교한다. 실제 telemetry와 solver work는 각 구간의 trace에 남는다.

기존 `Begin/Step/Finish/Commit` Plant RPC는 streamed profile에서 0회다.
시뮬레이션 경계에는 NX proof, Host의 불변 Actuation 기록, CARLA receipt,
정산 ACK 사이의 인과 순서가 있다. 다음 NX 경계에 도착하지 않은 상태는
실패 처리한다. durable commit과 ACK가 물리 경계의 선행 조건이어서 파일
동기화 비용이 여전히 해당 경계에 포함된다. 기존 보호·재가입 수용 기한과
동일한 source/expiry를 사용한다.

`STRATADRIVE_M12_LIVE_CAN=1`은 두 개의 실행 전용 vCAN 인터페이스를 만들고
종료 때 제거한다. Front/Rear의 명령·권한·Actual이 별도 SocketCAN 소켓과
기존 Leaf P05 수신 경계를 통과한다. Linux는 수신 CAN FD의 `CANFD_FDF`를
표시하므로 독립 감사에서 프레임 식별자, 길이, 그 외 플래그, CRC, payload,
source 및 sequence를 함께 검사한다.

`STRATADRIVE_M12_LIVE_SOMEIP=1`은 ARM64 vSomeIP 3.7.6의 Central/Front/Rear
앱과 각 Zone의 입력 큐를 연결한다. Zone 요청·결과·상태, remote role 세션
Control/ACK·RunLease 및 Zone 보호 요청/ACK가 SDK를 통과한다. 기존 codec의
원본 바이트를 송신과 수신에서 대조한다. SDK의 초기 로그는 native proof
stdout과 분리했다. 세 앱과 Leaf owner는 동일 ARM64 프로세스에 있고 SDK의
로컬 라우팅을 사용한다. Leaf lifecycle과 보호는 vCAN frame 외에 기존 typed
lane을 사용한다. 별도 Zone/Leaf 프로세스, 독립 wall 실행 및 프로세스 장애
복구가 남아 있다.

## 비동기 인지 및 보호

active profile은 기존 shadow Worker를 재사용한다. 원래 2K RGB/Depth 쌍,
원래 acquisition 및 RGB/Depth SHA-256을 가진 최신 결과만 수용한다. Host의
acquisition·result 시각은 같은 Host monotonic 시계로 측정하고, Target
inference 및 vCAN은 각각 NX 내부에서 측정한다. 논리 시각 기준 지금보다
과거이고 원래 100ms 만료 전인 결과만 Metric World Model에 보낸다. 기존
200ms scene expiry와 Planner·Controller의 계약은 유지된다.

F04 seed 11은 `STRATADRIVE_M12_ACTIVE_CAMERA=1` 및
`STRATADRIVE_M12_SIM_STEP_WALL_MS=120`으로 실행했다. 230쌍이 완료됐고
219쌍을 제어 경계에 전달했다. 10쌍은 그 경계에서 만료됐고 마지막 1쌍은
종료 때 완료됐다. 독립 감사에서 원래 RGB/Depth digest와 source가 같은
결과를 Classical Planner가 사용한 것을 1개 확인했다. 결과의 Host age
p95는 1,596.96ms, NX 인지 p95는 251.72ms, p99는 511.08ms였다. 수용 source
age p95는 논리 시각에서 100ms보다 2ns 작았다. 정상 권한 interval은
146개였으며, 기존 fallback이 선택된 뒤 2,069개 구간에서 보호 응답을
확인했다. 최종 속도는 0m/s, 구동 solver work는 0J였다. 완료 물리 및 EV
정산 2,300/2,300과 독립 solver 감사는 PASS이고 F04 정상 추종은 FAIL이다.
Host Live View에서 저장 RGB와 NX 결과를 동일 frame 및 digest로 붙여
확인했다.

구동 중 제어 채널을 끊은 F01 seed 11에서는 완료 401/401을 정산했다.
단절 전 정상 권한 구간은 316개였고 원본 누적 기계 work는 235.98J였다.
독립 fault 감사에서 단절 다음 구간을 승인하지 않았고, 종전 권한 자동 재개
차단과 새 INIT 요구를 확인했다. 정상 주행 runner는 의도한 단절에서
`FAIL`로 종료했고 fault oracle은 PASS였다.

별도 F01 seed 11에서 Plant 스트림·vSomeIP·vCAN을 모두 켜고 영상 6쌍을
생략했다. 보호 프레임은 600, 첫 영상 복구 프레임은 650이었다. 보호 선택 후
210ms의 논리 시각에서 1MPa 이상 제동과 구동 토크 소거가 관측됐다. 최종
속도는 0m/s였으며, 영상 복구 후 정상 권한 재개는 0회였다. Front·Rear 각각의
SOME/IP 보호 요청과 두 ACK가 대조됐다. 예정한 제어 단절로 끝났으며
800개 완료 구간을 정산했다. 독립 영상 상실 oracle은 PASS였다.

전체 Host–NX 상실 상황의 CARLA 독립 보호 주행은 OPEN이다. Host에는
기존 권한을 보존하는 CARLA 경계 보호 승인이 필요하다. 다음 실시간 실험은
clock bridge의 오차 범위를 포함한 실제 freshness와 독립 2ms 실행·4ms
감시를 함께 관측해야 한다.

## 실측

봉인된 기존 F01 65개 구간에서 원본 admission 및 Host EV 재생이 65/65였다.
SDK·vCAN을 켠 별도 봉인 재생도 65/65를 얻었다. 두 재생의 범위는 구동
전 비교 구간이다.
동일 archive의 기본 동기식 재생도 원본 admission 65/65였다. NX native
barrier p95는 기본 51.49ms, Plant 스트림 22.95ms, 스트림과 vSomeIP·vCAN
34.87ms였다. 세 회차는 프로세스 동시 부하와 실행 순서가 달라 동일 부하의
회귀 기준으로 사용하지 않는다. SDK·vCAN 회차에서 1,112개 SOME/IP owner
메시지의 송수신이 대응했다.

| CARLA 실행 | 원본 work 및 정산 | 독립 주행 | simulation/wall |
| --- | ---: | --- | ---: |
| F01 seed 11 · Plant 스트림 | 1,300/1,300 | PASS | 0.0608× |
| F01 seed 29 · Plant 스트림 + vCAN | 1,300/1,300 | PASS | 0.0540× |
| F04 seed 11 · Plant 스트림 + vSomeIP + vCAN | 2,300/2,300 | FAIL · 추종 간격 | 0.0598× |
| F04 seed 11 · Plant 스트림 + vCAN + active M960 | 2,300/2,300 | FAIL · fallback 보호 | 0.0685× |
| F04 seed 29 · Plant 스트림 + vCAN | 2,300/2,300 | FAIL · 추종 오차와 간격 | 0.0616× |

F04의 동기 인지 두 회차 모두 ARM64 독립 계획 재생은 416개 행이 일치했다.
seed 11의 최소 간격은 3.503m, 속도 MAE는 0.241m/s였고 안정 구간 간격
p95 5.031m가 상한 5m를 넘었다. seed 29의 최소 간격은 3.502m였고 속도
MAE 0.320m/s와 안정 구간 간격 p95 5.324m가 상한 0.25m/s와 5m를 넘었다.
두 회차 모두 보호 전환은 0회였다.

F04 seed 11 실제 주행의 SDK owner 메시지 53,539개, vCAN 명령
12,386개와 피드백 10,336개의 송수신을 대조했다. SOME/IP 송신 시작부터
SDK 수신 큐까지 NX 내부 지연은 Front 요청 p95/p99/최대
0.439/0.693/1.025ms, Rear 요청 0.425/0.625/1.033ms였다.
F01 seed 29의 실제 vCAN 명령 6,886개와 피드백 5,836개가 모두 대응했다.
동일 NX wall 시계의 지연 p95/p99/최대는 명령 0.008/0.024/0.076ms,
피드백 0.015/0.031/0.232ms였다.

기존 200-barrier replay의 2,588회 Plant RPC와 왕복 합 p95 49.83ms는
[기존 계측](m12-2b-orin-nx.md#plant-비용)을 따른다. 새 경로의 F01 seed 11은
Actuation 경계 1,301개, 완료 상태 묶음 1,300개, 1ms 실제 샘플 12,999개였다.
아래 지연은 Host 내 동일 clock에서 측정했다. 각 run의 CARLA 및 센서 작업
조건이 달라 비율 차이에 GPU나 특정 전송 경계의 효과를 귀속할 수 없다.

| 구간 | F01 seed 11 p50 / p95 / p99 / max ms |
| --- | ---: |
| Host Plant 계산과 상태 encode | 0.087 / 0.147 / 0.170 / 0.657 |
| Host 전기 모델 정산 | 0.005 / 0.009 / 0.014 / 0.078 |
| Host EV commit 및 ACK 기록 | 16.700 / 23.876 / 30.255 / 198.237 |
| NX proof 이후 Host Actuation 대기 | 1.122 / 2.249 / 39.992 / 129.038 |
| CARLA advance부터 receipt까지 | 21.626 / 45.303 / 49.467 / 121.635 |

active M960 run의 NX 250ms 샘플 1,423개에서 시스템 RAM 최대 5,520MB,
평균 CPU 7.60%, GPU 평균 17.30% 및 최대 99%, CPU/GPU 온도 최대
61.97/62.47°C, VDD_IN 평균/최대 8.27/18.06W, CPU 동적 클록
729–1,984MHz를 관측했다. 첫 추론 profile은 CUDA node 이벤트 6,020개였다.
종료 시 CPU·GPU thermal cooling state는 0이었다. GPU 클록 MHz는 해당
trace에 없다. 리소스 표본에는 준비와 종료 시간이 포함된다. GUI ON/OFF 동일 부하 대조 및
Host↔NX Actuation/Actual 단방향 지연은 OPEN이다.

### Rear Zone 4ms 기한

실제 ARM64 SOME/IP·SocketCAN 별도 프로세스 시험에서 Rear Owner는 CPU7,
SDK·송신은 CPU6, 감시 및 보조 I/O는 CPU0에 배치했다. 이전 보고서에는
INIT 완료 전 첫 위반이 있었다. 이번 SCHED_OTHER 재현에서는 INIT 수신
이후부터 정상 권한이 열리기 전까지의 구간에서 Rear 첫 위반이 나왔다.
slot 93에서 Owner가 release보다 7.159ms 늦게 시작했고 실행은 0.165ms,
정상 실행의 slot 시작 지터 p95/p99/최대는 0.063/1.468/7.159ms였다.
Rear 3건과 Plant 16건의 위반이 기록됐다. SDK 송수신과 Owner의 affinity는
분리되어 있었다. 해당 슬롯의 kernel 스케줄 전환 또는 I/O·mutex 대기는
계측 범위 밖이므로 구체적인 지연 원인은 OPEN이다.

기존 `STRATADRIVE_NATIVE_FIFO=1`을 적용한 별도 회차에서 Rear FIFO 18,
감시 FIFO 20을 확인했다. Rear Owner 1,769개 슬롯의 release 지터
p95/p99/최대 0.026/0.220/0.229ms, 실행시간 0.102/0.170/0.265ms였고,
Central·Front·Rear·Plant의 기한 위반은 모두 0건이었다. 차량 oracle과
native timing oracle이 통과했다. 두 회차 모두 별도의 CARLA 실행이
진행 중이었다. CARLA 종료 후 단독 재검증에서는 SCHED_OTHER의 Rear
기한 위반이 0건이었으나 Plant에서 1건 발생했다. 단독 FIFO에서는 전 역할
0건이었고 차량과 타이밍 oracle을 모두 통과했다. 통합 CARLA 내부의
독립적인 실시간 스케줄 및 보호 판정은 OPEN이다.

## 재현 및 원본 감사

[M12-2 배포](m12-2-orin-nx.md)의 로컬 환경을 사용한다. NX에서 기존
모델·라이브러리 경로를 유지하고 `m7_wheel_shadow`를 ARM64 Release로
빌드한다. SDK 경로에는 `STRATADRIVE_SOMEIP_PILOT=ON`과 vSomeIP 3.7.6이
필요하다. vCAN은 per-run interface 생성/삭제에 기존 `sudo -n ip` 권한을
쓴다. Host와 NX 실행 경로는 환경 변수로 전달한다.

```bash
export STRATADRIVE_M12_STREAM_PLANT=1 STRATADRIVE_M12_LIVE_CAN=1
export STRATADRIVE_M12_LIVE_SOMEIP=1
deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_RUN" f04 11 "$PORT_BASE"

# active 카메라의 별도 simulation-time 회차에서만 함께 설정한다.
export STRATADRIVE_M12_ACTIVE_CAMERA=1 STRATADRIVE_M12_SIM_STEP_WALL_MS=120

python3 deploy/m12_2/audit_stream.py "$NEW_RUN" --socketcan "$TARGET_CAN_CSV" \
  --someip-dir "$TARGET_SOMEIP_LOGS"
# active 회차 감사에는 --target-control "$TARGET_CONTROL_JSONL"도 넘긴다.
python3 tests/integration/carla/audit_m7_1r_work.py "$NEW_RUN/trial" \
  --output "$NEW_RUN/solver-audit.json" --mutation-index "$MOVING_INDEX"
python3 tests/integration/carla/audit_m11_classical.py "$NEW_RUN/trial" \
  --output "$NEW_ARM64_AUDIT" --native-replay "$PWD/deploy/m12_2/replay_arm64.sh"

"$HOST_PLANT" --recover-ledger "$NEW_RUN/ev-ledger"
python3 deploy/m12_2/view.py "$NEW_RUN/trial" --telemetry "$NEW_RUN/telemetry.jsonl"

STRATADRIVE_M12_CUT_AFTER=401 deploy/m12_2/run_distributed.sh \
  "$SSH_ALIAS" "$NX_ROOT" "$NEW_CUT" f01 11 "$CUT_PORT_BASE"
python3 deploy/m12_2/audit_fault.py control-cut "$NEW_CUT/trial" --count 401 --require-ev-ledger

STRATADRIVE_M12_DROP_CAMERA_FROM=55 STRATADRIVE_M12_CUT_AFTER=800 \
  deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_CAMERA_FAULT" f01 11 "$FAULT_PORT_BASE"
python3 deploy/m12_2/audit_fault.py camera-loss "$NEW_CAMERA_FAULT/trial"
```

`MOVING_INDEX`는 원본 solver work `steps`가 있는 물리 구간이다. 표준 M11
계획 재생은 기존 4-frame 동기 인지 평가에 사용하며, active 인지의 늦은
수용과 결속은 `audit_stream.py`가 별도로 검사한다. 재시작 감사는 종료된
원장에 실행한다. `STRATADRIVE_M12_ARCHIVE`와 `STRATADRIVE_M12_REPLAY_INTERVALS=65`
로 봉인 재생을 선택할 수 있다. 주소, 계정, 원본 증거 및 모델은 Git 밖에
보관한다. 이 회차의 소스와 기록은 NX의 `~/stratadrive/m12-2b-93e76a32`에
남겼다. Host 기록은 `build/m12-2b-host/continuation/runs`로 조회한다.

Rear 비교는 [기존 3-ECU 재현 명령](m12-2b-orin-nx.md#재현-및-감사)에 `normal`,
`STRATADRIVE_NATIVE_WATCH=1`, `STRATADRIVE_NATIVE_TIMING=1`,
`STRATADRIVE_NATIVE_DURATION_MS=2540`, `STRATADRIVE_AUX_IO_CPU=0`을 적용하고,
두 번째 회차에서만 `STRATADRIVE_NATIVE_FIFO=1`을 지정한다.

## 기존 종료 기준 비교

| 번호 | 이전 → 현재 | 근거 |
| ---: | --- | --- |
| 1 | PASS → PASS | ARM64 M4 owner 재사용과 active bounded mailbox를 실제 CARLA에 연결했다. |
| 2 | OPEN → OPEN | 실제 CARLA의 정상 권한에서 vCAN 및 로컬 SDK 양방향 owner 메시지를 검증했다. 별도 Zone/Leaf 프로세스와 CARLA 재가입을 남겼다. |
| 3 | OPEN → OPEN | Rear·Plant의 SCHED_OTHER 미달과 별도 FIFO의 기한 위반 0건을 검증했다. 통합 CARLA의 독립 주기 증거가 남아 있다. |
| 4 | OPEN → OPEN | simulation-time에서 물리 하위구간별 Plant RPC를 없앴다. 독립 wall 진행과 링크 상실 시 보호 authority는 남아 있다. |
| 5 | PASS → PASS | 신규 주행의 원본 receipt와 정산 수를 대조했다. 제어 단절은 401/401을 정산했다. 완료 원장 재감사에서 commit·ACK SHA-256이 같았다. |
| 6 | OPEN → OPEN | active 인지 만료, 카메라 상실 후 물리 제동, 제어 단절 후 권한 차단을 검증했다. 전체 링크 상실 뒤의 독립 물리 제동과 분산 재가입은 남아 있다. |
| 7 | OPEN → OPEN | F01 두 seed는 통과했다. F04는 독립 추종 기준에 미달했고 active 인지 회차에서 보호가 선택됐다. |
| 8 | PASS → PASS | Host에서 CARLA RGB, NX 추론 및 상태를 관찰했다. |
| 9 | PASS → PASS | 봉인 재생, Host 관련 CTest 112/112, wire 4/4, Reference 및 원본 solver work를 확인했다. M4 논리 CTest 15/16의 단일 실패는 이전부터 재현된 `TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`였다. |
| 10 | OPEN → OPEN | Plant 계산, fsync, 물리 진행과 active 카메라를 계측했다. 동일 조건의 GUI 및 제어 기한 비교를 남겼다. |
| 11 | FAIL → FAIL | 원래 100ms wall-clock 인지 목표에 미달한다. 전체 분산 wall-clock 보호 수용은 OPEN이다. |
