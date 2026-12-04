# M12-2B Orin NX 분산 런타임

기준은 `5afb78a5`의 2560×1536 RGB·Depth 10Hz, D-FINE-M960 CUDA+ORT,
GRU 4202 + 4204, Planner 20Hz, Controller 50Hz 및 시험 속도 상한 2m/s다.
M11 Simulation-time Functional Integration 판정을 유지한다. **M12-2B는 OPEN**이며
M10에서 이관된 Wall-clock Real-time Integration은 별도 OPEN이다.

## 구현 경계

| 모드 | 실행 경로와 판정 범위 |
| --- | --- |
| Synchronous SIL | M12-2의 NX proof 후 Host CARLA fixed-step을 실행한다. 기본 경로와 승인 시각, 8-role INIT/ACK, 권한 계약을 유지했다. `STRATADRIVE_M12_MERGE_BEGIN=1`은 `Begin`을 첫 1ms `Step`과 한 요청으로 보내는 opt-in이다. 해당 Step 전에 원래 work를 검사하며 나머지 Step과 상태 응답은 기존 경계를 사용한다. |
| Asynchronous Simulation-time SIL | `STRATADRIVE_M12_ASYNC_CAMERA=1`은 원본 RGB·Depth를 별도 Worker에 넣는다. 실행 중 한 쌍과 최신 대기 한 쌍을 유지한다. 제어 측은 캡처를 큐에 넣은 직후 계속 실행한다. 이 경로의 결과는 관측 전용이다. Live CARLA에서 정상 admission이 생기면 Host가 stage 전에 중단한다. |
| Wall-clock-paced SIL | ARM64 M4 기존 절대 monotonic release와 독립 watchdog을 실제 M960 동시 부하에서 실행했다. 이 시험의 물리는 NX bench 모델이다. 실제 CARLA fixed step, 전체 M11, 양방향 Plant 및 종단의 분산 wall-clock 성능은 OPEN이다. |

기존 M5 어댑터에서는 ARM64의 Central, Front Zone, Rear Zone을 독립 프로세스와
network namespace로 실행했다. 기존 Boost 1.85를 연결한 vSomeIP 3.7.6 경로에서 Zone에 전달한 명령은
각 Zone 안의 두 SocketCAN FD 소켓을 거쳐 기존 Leaf 수신기로 간다. Actual도
커널 vCAN을 거쳐 Zone이 받는다. `LeafCanBus`는 원래 요청 문맥과 deadline을
유지하고 수신 payload를 기존 codec·P05 receiver에 넘긴다. 관리 명령과 보호 선택은
기존 typed lane을 사용한다. Leaf는 각 Zone 프로세스 안에서 별도 역할을 유지한다.
이 bench의 단일 물리 owner는 기존 SimpleVehicle이다. CARLA에서 실행한 F01/F04의
일반 경로는 기존 NX native 8-role typed transport를 사용한다.

CARLA는 유일한 차량 물리 writer이며 Host의 `m12_plant_owner`가 유일한 EV writer다.
카메라 및 관측 결과에는 원래 sensor frame, source clock, calibration revision,
해시와 expiry를 유지한다. 카메라 shadow는 대기 덮어쓰기를 허용하지만 EV와 세션은
이를 허용하지 않는다. 송수신 시간은 각 장비의 동일 clock 안에서만 계산한다.
Wall-clock에서 Host–NX one-way age를 수용하려면 기존 clock bridge의 오프셋
하한·상한으로 가장 오래된 가능 입력 시각을 계산하고, 불확실한 입력에는 정상 권한을
주지 않아야 한다. 기존 M12-2 측정에서 1ms 불확실도 목표는 미달했다.
[M12-2 clock 및 ownership 실측](m12-2-orin-nx.md)

### EV 완료 구간 정산

`STRATADRIVE_M12_HOST_RECOVERY=1`의 run별 원장에는 세 종류의 원본 증거가 있다.

1. CARLA `advance` 전에 실제 stage ticket과 원래 frame 시작 시각을 기록한다.
2. 완료된 CARLA receipt의 actor, 실행 세션, 권한, frame, Actual, 320 solver bin을
   검사한 뒤 원본 EV 입력을 같은 run에 기록한다. NX가 보낸 WORK는 이 입력과
   byte 단위로 같아야 한다. ticket의 논리적 `begin + 10ms`와 실제 elapsed를 ns로
   반올림한 tick 끝은 부동소수점 때문에 최대 수 ns 차이가 날 수 있다. CARLA ACK
   검증에는 기존 실제 tick의 끝을 사용한다.
3. Host는 commit에 원본 receipt, 구간의 coil 경계, 누적 에너지와 SOC를 기록한다.
   임시 파일을 fsync하고 같은 디렉터리에 단일 이름으로 발행한 후 디렉터리를
   fsync한다. ACK는 내구성 commit 이후에만 발행한다. 동일 파일의 재발행은
   byte 동등성을 검사한다. 배타적인 파일 잠금으로 live와 복구 owner를 직렬화한다.

구간 내 EV 적분에는 물리 구간이 시작할 때 이미 Host에 도달한 coil 값을 사용한다.
이 선택은 M7의 기존 CARLA wall 관측 모델과 같다. 기존 동기 경로의 구간 중
coil 선택과 opt-in 결과를 구분한다. 기존 1ms 적분 grid와 실제 solver work
boundaries, 차량 물리와 actuator response 경로를 유지했다. 링크 상실 뒤에는
미커밋 계산을 되돌리고, 마지막 검증된 receipt가 있으면 동일한 구간 경계를 다시
계산한다. 복구 시 CARLA 상태를 먼저 보며 이미 적용된 ACK를 재요청하지 않는다.
오프라인 `--recover-ledger`는 누적 에너지·SOC를 검증하고 최종 미커밋 work 또는
빠진 ACK를 복구할 수 있다. 이전 Host owner가 종료돼 ACK가 없으면 probe가
기존 연결을 정리한 뒤 같은 실행 파일로 원장을 다시 연다. advance 원본이
없으면 unresolved 상태를 기록한다.
세션 활성화와 차량 권한은 원장 복구 이후에도 별도의 새 INIT가 필요하다.
동기 CARLA writer는 미정산 완료 구간을 한 개로 제한한다. 이후 Plant를
비동기로 바꾸면 뒤따르는 각 구간의 coil 및 Actual 경계도 Host가 advance
전에 보존해야 한다.

## 실측

### Host CARLA 단절 및 재시작

F01 seed 11에서 200번째 실제 물리 구간 뒤 control 터널을 종료했다. 정상 적용
119구간과 완료 receipt 200개가 있었고, NX의 다음 WORK 없이 **200/200**을
정산했다. 마지막 ticket은 200, SOC는 0.6299967584, 에너지 잔차는
−6.76×10⁻⁹ J였다. 독립 감사기가 추가 tick이 없고 Host가 입력을 지우고
잠갔으며 reset 이후에는 새 INIT가 필요함을 확인했다. 이 단절 구간은 torque가
0인 전기 정산 증거다. 별도 F01에서 실제 구동 중 401번째 물리 구간 직후에도
종료했다. **401/401**과 누적 기계 에너지 249.405J, SOC 0.6299897647을 확인하고
독립 재시작 감사에서 모두 재구성했다. 두 단절 시험은 Host의 추가 tick 차단을
입증한다. 물리 제동 완료는 분리된 실시간 시험에서 평가한다.

봉인된 F01 seed 11 기록의 200개 barrier도 실제 ARM64 native 및 CUDA M960으로
재생했다. 기본과 복구 선택 모두 기존 admission과 200/200 일치했다.
복구 프로세스를 다시 시작해 200개의 누적 에너지와 SOC 및 ACK를 대조했다.
별도 실제 F01에서는 ticket 200의 Host Plant 프로세스를 commit 직전에
종료시켰다. Probe가 원장을 다시 열고 마지막 물리 구간을 정산해 결과는
200/200이었다. F04 seed 11의 첫 회차는 영상 EOF와 Plant polling 종료로
1855 receipt 및 CARLA ACK 1854개에서 중단됐다. 오프라인 재시작에서 원장
1855/1855와 SOC를 재구성했다. 초기 실패 당시의 CARLA ACK 집계는 보존했다.

별도 프로세스 고장 시험에서 완료 증거 없는 advance, receipt 직후 단절,
commit 전 SIGKILL, 내구성 commit 뒤 ACK 파일 발행 실패, 네트워크 응답 유실
5개 경계를 검사했다. 완료 증거가 없는 경우 commit과 ACK는 0개였다.
같은 work를 다시 보내거나 같은 원장을 재감사했을 때 추가 commit은 0개였다.

### 신규 F01·F04 동기식 회귀

Orin NX CUDA M960 및 ARM64 계획·제어와 Host CARLA로 네 조합을 재실행했다.
독립 ARM64 계획 재생, 원본 solver work 및 Host 원장 재시작 감사를 모두 통과했다.
아래 wall 비율은 Host의 첫 barrier부터 마지막 응답까지이며 다른 실험의
동시 부하가 포함된 기록이다.

| 조건 | 검증된 EV 정산 | 독립 주행 평가 | simulation/wall |
| --- | ---: | --- | ---: |
| F01 seed 11 | 1300/1300 | 진행 15.151m, 속도 MAE 0.0064m/s | 0.0442× |
| F01 seed 29 | 1300/1300 | 진행 15.151m, 속도 MAE 0.0064m/s | 0.0437× |
| F04 seed 11 | 2300/2300 | 최소 간격 3.519m, 추종 속도 MAE 0.0630m/s | 0.0562× |
| F04 seed 29 | 2300/2300 | 최소 간격 3.526m, 추종 속도 MAE 0.1446m/s | 0.0482× |

이 네 실행의 합계는 7,200/7,200이다. F01 seed 11과 F04 seed 29는 원장만
사용했고, F01 seed 29와 F04 seed 11 재시험은 BeginStep을 함께 사용했다.

### Plant 비용

아래 수치는 동일한 봉인 F01 200개 barrier의 재생이며, CARLA 시작 시간과
전체 주행 wall-clock 비율을 포함하지 않는다. NX와 Host의 기록은 RPC 순번으로
맞췄다. `나머지`는 같은 NX 왕복에서 해당 Host 처리 시간을 뺀 값이며 SSH,
기상·스케줄, 송수신 및 계측 밖 프레이밍을 포함한다.

| 구성 | 호출 수 | NX barrier p50 / p95 / p99 / max ms | Plant 왕복 합 p95 ms | Host 처리 합 p95 ms | RPC 나머지 p95 ms |
| --- | ---: | --- | ---: | ---: | ---: |
| 기존 | 2,588 | 10.52 / 52.17 / 56.88 / 83.94 | 49.83 | 0.24 | 49.63 |
| 내구성 정산 | 2,588 | 13.18 / 54.72 / 58.56 / 79.07 | 51.93 | 3.44 | 49.05 |
| 독립 카메라 shadow | 2,588 | 10.29 / 53.66 / 98.37 / 143.49 | 49.16 | 0.24 | 48.99 |

기본 분해에는 INIT 1, Begin 199, Step 1,989, Finish 199, Commit 200이
포함된다. `BeginStep`을 켠 회차에서 실제 RPC 199개가 제거되어 2,389개였고
동일한 admission과 정산 200/200을 얻었다. 이 회차에는 다른 두 CARLA 실험의
디스크·GPU 부하가 겹쳐 NX native p95 73.85ms, Host 처리 p95 28.50ms였다.
이 회차의 지연은 동시 부하 조건에서 측정했다. 별도의 200개 barrier
연속 비교에서 원장 미사용 기본/병합의 NX native p95는 52.47/53.67ms였다.
Plant 왕복 합 p95는 49.78/50.77ms였다. 호출 수는 7.69% 줄었으며 이 조건의
측정에서는 지연 개선이 확인되지 않았다. 같은 기본 barrier에서 Plant 왕복을
뺀 NX 처리의 평균은 4.70ms였다.
이 계측으로 기존 약 52ms p95의 상당 부분이 Plant 프로세스의 계산 자체보다
RPC 왕복에서 생기는 것을 확인했다. 독립 camera replay에서 20쌍 중 9쌍이
완료됐고 대기 11쌍이 새 capture로 교체됐다. 이 실행에서 모든 shadow 결과의
권한은 `none`이었다. 신규 CARLA에서는 2K·10Hz 원본 8쌍이 NX에서 완료됐다.
Host callback부터 결과까지 이 회차의 p95는 1,135.10ms였고, NX 인지 실행
p95는 243.00ms였다. Host는 최초 정상 제어 요청을 stage 전에 막았다. 완료 구간 정산은 81/81이고
정상 apply는 0이었다. 원래 source 기반의 안전 계약을 유지하면서 인지 처리가
제어 요청의 선행 동기 조건에서 빠지는 것을 확인했다.

### Host wall-clock 보호

기존 Host M7 비영상 wall5ms와 HV-dependency 50ms 프로파일로 별도 CARLA
보호 시험을 수행했다. audit는 4.500초 모델 시간이 4.501초 wall에서 진행됐고
900/900 정산, 추가 슬롯 지연·누락 0건을 확인했다. 실제 보호 선택부터 full
brake까지 210.25ms, 속도 감소 후 자연 정차까지 406.29ms였다. 물리 audit는
`PASS_CASE_ONLY`였다. 종료 중 CARLA가 SIGSEGV로 나가 전체 실행은
`SERVER_EXIT_FAIL`로 보존했다. 이 시험은 Host의 기존 non-camera fixture다.
M12의 영상, NX 및 종단 wall runtime은 아래 종료 기준을 따른다.

### ARM64 제어·통신과 GPU

M4 wall fixture는 2ms 기회 및 4ms 감시를 유지하고, M960 부하 없음과 있음
각각 정상, Actual 상실, 명령 상실, 이전 epoch, 재가입을 실행했다. 10개 실행
모두 이 fixture의 oracle을 통과했고 기록된 deadline miss 및 skip은 각 0이었다.
정상 시험당 기록된 owner 기회 19,410개의 release 지터 p95/p99/max는 M960
부하 없음에서 104.44/112.00/361.29μs, 부하 있음에서 100.67/111.12/666.96μs였다.
부하 있음에서 owner 실행시간 p95/p99/max는 6.78/11.71/38.72μs였다.
신규 CARLA 및 봉인 재생의 M960 프로파일에 CUDA node 실행 이벤트 6,020개가
기록됐다. 해당 capture의 프로파일에 CPU node 실행 이벤트는 0개였다.
Orin NX는 기존 MAXN과 동적 클록을 사용했다. M960은 실제 CUDA+ORT 1.32.0으로
450번의 10Hz 입력 기회 중 완료 208, 덮어쓰기 238, inference 전 만료 4를
기록했다. 원래 100ms 기준을 통과한 결과는 0이었고, 완료된 결과 age p95는
312.01ms였다. 이 부하 구간에도 측정된 M4 일정은 위 5건을 통과했다.
250ms 표본 199개에서 RAM 최대 5,848MB, GPU 평균 84.75%와 최대 99%,
GPU/CPU 온도 최대 68.16/67.22°C, VDD_IN 평균/최대 17.68/19.48W였다.
CPU 표본 평균은 9.94%, 클록 범위는 729–1,984MHz였다. 종료 시 CPU/GPU thermal cooling state는 양쪽 0이었다. 동적 GPU 클록
원본 주파수는 이 trace가 보고하지 않았다.

이와 별도로 실제 SOME/IP·SocketCAN bench에 native watch를 켠 시도는
타이밍을 통과하지 못했다. 정상 회차에서 Rear owner의 첫 4ms deadline
miss가 INIT 완료 전에 보고됐다. 두 fault 회차도 예정한 injection 전에
정상 전제를 잃었다. 보호 검출과 주행 정상 타이밍을 구분한다.

실제 vSomeIP·vCAN 연결 bench에서 정상, 명령 상실, Zone 재시작·재가입,
Actual 상실, Central SIGKILL 보호, Steering P05 CRC 손상을 별도로 검사했다.
CAN fault는 TX 전에 기존 CRC byte 한 비트만 뒤집어 전달했다. 기존 Leaf가
거절했고, 독립 물리 trace에서 구동 감소와 제동으로 이어졌다.
Central SIGKILL 뒤 보호 조건의 첫 물리 응답은 42.95ms, 최종 속도는 0이었다.
Front/Rear의 SOME/IP application send→Zone 수신 p95는 각각 0.678/0.797ms,
Zone result enqueue→Central 수신은 0.574/0.668ms였다. 같은 보드 monotonic 기준으로
vCAN command 전송→수신 p95는 3.04/4.26μs, Actual 계열은 19.75/17.09μs였다.
Front vCAN을 실제로 내린 시험에서도 전송 단절 한 건에서 보호와 정차를
확인했다. 추가 invalid 및 Central 재가입은 검증을 완료하지 못했다.
별도의 SOME/IP-only 비교 회차에서도 해당 조건이 통과하지 못했다.

## 재현 및 감사

기존 [M12-2 준비](m12-2-orin-nx.md)의 Host CARLA·로컬 overlay, Orin NX
빌드 및 고정 자산 경로를 사용한다. 새 NX root에는 버전 관리되는 소스만
복사한 뒤 기존 SDK로 Release의 `m7_wheel_shadow`, `m12_plant_owner`,
`someip_front_adapter`, `actuator_demo`를 빌드한다. 기존 최대 전력
모드 및 클록 설정을 유지한다. NX 실행과 원본 기록은
`~/stratadrive/m12-2b-5afb78a5` 아래에 보존했다. Host 실행 기록은
`build/m12-2b-host/runs`에서 조회한다.

```bash
# Host에서 기존 320-substep Release preset을 사용한다.
cmake --build "$HOST_BUILD" --target m7_wheel_shadow m12_plant_owner
plant="$HOST_BUILD/tests/integration/carla/m7_1h/m12_plant_owner"
python3 deploy/m12_2/test_receipt_ledger.py "$plant" "$NEW_LEDGER_FAULTS"

STRATADRIVE_M12_HOST_RECOVERY=1 STRATADRIVE_M12_CUT_AFTER=200 \
  STRATADRIVE_M12_TRACE_PLANT=1 STRATADRIVE_M12_STARTUP_SECONDS=1200 \
  deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_CUT" f01 11 "$CARLA_RPC_PORT"
python3 deploy/m12_2/audit_fault.py control-cut "$NEW_CUT/trial" --require-ev-ledger
"$plant" --recover-ledger "$NEW_CUT/ev-ledger"

# 실제 Host Plant가 commit 직전에 종료되는 회차에는 별도의 새 출력 경로를 쓴다.
STRATADRIVE_M12_HOST_RECOVERY=1 STRATADRIVE_M12_CRASH_BEFORE_COMMIT_TICKET=200 \
  deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_COMMIT_CRASH" f01 11 "$CARLA_RPC_PORT"
python3 deploy/m12_2/audit_fault.py control-cut "$NEW_COMMIT_CRASH/trial" --require-ev-ledger

# 다른 터미널의 Host Live View. 로컬 렌더링 창에서 일치한 RGB/검출만 표시한다.
"$CARLA_PY" deploy/m12_2/view.py "$NEW_CUT/trial" --telemetry "$NEW_CUT/telemetry.jsonl"

# 새로운 출력 디렉터리에서 반복한다. 실제 CARLA는 시작하지 않는다.
STRATADRIVE_M12_ARCHIVE="$SEALED_F01_TRIAL" STRATADRIVE_M12_TRACE_PLANT=1 \
  deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_REPLAY" f01 11 "$CARLA_RPC_PORT"
python3 deploy/m12_2/audit_plant_rpc.py "$NEW_REPLAY/plant-rpc-host.csv" "$NX_RPC_CSV" \
  --archive-barriers "$NEW_REPLAY/archive-replay.jsonl"
python3 deploy/m12_2/audit_fault.py camera-shadow "$NEW_SHADOW/trial"

export M12_AUDIT_HOST="$SSH_ALIAS" M12_AUDIT_ROOT="$NX_ROOT"
python3 tests/integration/carla/audit_m11_classical.py "$NORMAL_TRIAL" \
  --output "$NEW_CLASSICAL_AUDIT" --native-replay "$PWD/deploy/m12_2/replay_arm64.sh"
python3 tests/integration/carla/audit_m7_1r_work.py "$NORMAL_TRIAL" \
  --output "$NEW_WORK_AUDIT" --mutation-index 250
```

같은 archive로 새 디렉터리에 `STRATADRIVE_M12_HOST_RECOVERY=1`,
`STRATADRIVE_M12_MERGE_BEGIN=1` 또는 `STRATADRIVE_M12_ASYNC_CAMERA=1`을
선택한다. shadow는 `vision-shadow.jsonl`에 대기 교체와 결과를 남긴다.
NX에서 원본 비교는 run별 `vision.jsonl`, `control.jsonl`, Plant CSV와
`tegrastats`를 사용한다.

```bash
# NX 새 root에서 실행. OUT은 존재하지 않는 절대 경로다.
mkdir "$OUT"
sudo -n unshare -nm env STRATADRIVE_THREE_ECU=1 STRATADRIVE_SIMPLE_VEHICLE=1 \
  STRATADRIVE_SOMEIP_VCAN=1 STRATADRIVE_SOMEIP_OBSERVATION_LIB="$VSOMEIP_LIB" \
  python3 src/tests/integration/someip/front_run.py --inside "$OUT" \
  "$PWD/build/native/tests/integration/someip/someip_front_adapter" socketcan-crc

build/native/actuator_demo epoch init "$NEW_EPOCH_STORE"
build/native/actuator_demo m4-async wall normal "$NEW_EPOCH_STORE" "$NEW_WALL" \
  duration-ms=4000 guards cpus=4,5 trace-transport
```

동시 M960 스트레스는 [M12-1B의 CUDA 10Hz 측정](m12-1b-orin-nx.md)을
`--paced 450`으로 실행하고 별도 프로세스의 첫 샘플 warmup 이후 M4를
시작했다. 각 CLI의 local monotonic trace를 비교한다. 여기서 보드 주소·계정과
원본 trace, 모델·빌드 출력은 Git 밖에서 보관한다.

## 종료 기준

| 번호 | 판정 | 범위 |
| ---: | --- | --- |
| 1 | PASS | ARM64 M4 재사용, 분리된 인지 Worker와 bounded latest mailbox 실증. |
| 2 | OPEN | 실제 SOME/IP·SocketCAN 3-ECU bench는 실행했다. CARLA 차량 제어 경로 및 별도 Leaf 프로세스 연결을 남겼다. |
| 3 | OPEN | ARM64 M4 독립 코호트는 통과했다. SOME/IP·SocketCAN 결합 상태의 native watch는 기한을 놓쳤다. |
| 4 | OPEN | Plant RPC begin 왕복을 줄이는 경로를 구현했다. Host와 NX의 독립 Actuation/Actual 연결을 남겼다. |
| 5 | PASS | 실제 CARLA 제어 단절 200/200, 구동 중 단절 401/401, Host commit 직전 종료 200/200 및 원장 재시작 경계 검증. |
| 6 | OPEN | bench 상실·CRC·재가입·이전 epoch와 실제 CARLA 단절 검증. 전체 분산 세션의 모든 인지·계획·Actual 고장 및 재가입은 미완료. |
| 7 | OPEN | 신규 동기식 분산 F01·F04 4개 조합과 7,200/7,200 정산은 PASS. 전체 비동기 실행의 수용은 미완료. |
| 8 | PASS | Host Live View에서 실제 CARLA RGB와 NX 검출의 frame 일치를 확인했다. |
| 9 | PASS | 신규 동기식 분산 회귀 4회, 봉인 200 frame admission 재현, Plant·admission 54/54. Host 전체 CTest M4 예외는 아래에 기록했다. |
| 10 | OPEN | Plant baseline/단계 계측을 완료했다. 비동기 폐루프 전후 차이와 같은 조건의 GUI ON/OFF 비교를 남겼다. |
| 11 | FAIL | 현행 M960의 100ms wall-clock 인지 미달 및 1GbE 비용. 전체 wall-clock 경로의 안전 수용은 OPEN이다. |

Reference 검사는 `ASSET_HASHES_MATCH`였고 Planner revision 4204를 확인했다.
M4의 `TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`
실패는 변경 전 `5afb78a5`의 새 Release 빌드에서도 재현했다. Host 전체 CTest는
1,719/1,722였고, 나머지 두 건은 M4 wall의 회복·가드 케이스에서 부하가 겹친 회차에
기록했다. 해당 두 테스트는 각각 단독 재실행에서 통과했다. 최종 Plant·admission 관련 CTest 54/54와 wire 시험 4/4를 통과했다. [M4 보존된 타이밍 판정](../docs/test-plan/evidence/m4_settlement/README.md)

다음 통합에서는 Host Plant의 원본 시각을 가진 Actual feed와 NX Actuation을
분리하고, Host가 링크 상실에도 기존 보호 래치와 물리 응답을 독립적으로
실행해야 한다. 이 경로에서 CARLA 시간 진행, 기존 Supervisor의 freshness,
실제 통신을 통과한 8-role INIT/ACK 및 새 epoch를 함께 확인한다. 실제 물리
정차·인계·HV-off·Complete를 별도로 측정한다.
