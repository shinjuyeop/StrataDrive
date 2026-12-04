# M12-2R 독립 실제 시간 차량 Runtime

기준 커밋은 `accc3029`이다. Orin NX에서 Central, Front Zone, Rear Zone, 조향, 제동, 구동, BMS, Power를 각각 별도 PID로 실행했다. 이 여덟 역할이 정상 명령을 주고받은 시험의 물리는 NX의 SimpleVehicle이다. Host CARLA에서는 바퀴 원본을 NX로 보내고 50Hz 제어 계산 결과를 돌려받았다. CARLA에 정상 명령을 적용한 소유자는 기존 Host M7 시험기다. 이 두 시험 사이에 남은 권한 연결 때문에 M12-2R은 **OPEN**이다.

## 실행 경계

| 경로 | 입력과 출력 | 시간 및 권한 |
|---|---|---|
| Reference Synchronous SIL | NX native barrier → Host Plant 명령 → CARLA advance/solver receipt → 1ms Actual → 구간 내부 출력 변경 시 원래 checkpoint에서 재계산 → EV commit·ACK → 다음 물리 구간 | 논리 시간, 기존 F01/F04 독립 평가와 복구 원장을 유지한다. |
| NX 분리 ECU 시험 | Central ↔ vSomeIP ↔ 두 Zone ↔ CAN FD/P05 ↔ 다섯 Leaf. 센서와 actuator 출력은 격리 PlantIO에 연결한다. | 장치 monotonic, ECU별 RunGate, 원래 2ms 실행 기회·4ms 감시, global epoch와 credit을 사용한다. |
| Host wall 물리 | M7 native proof → 단일 UE tick writer → 320개 solver bin, 바퀴 관측 → 단일 EV 모델 → 다음 물리 선택 | Host monotonic 절대 격자. 경과한 슬롯은 건너뛴다. 완료 구간을 뒤의 입력으로 다시 계산하지 않는다. admission에 실패하면 진행이 멎을 수 있고, 멎은 시간을 정차로 계산하지 않는다. |
| Host↔NX 관측 | Host가 실제 후륜 각속도, frame·session·actor·generation·application 및 acquisition 시각을 송신한다. NX가 기존 SpeedPI의 계산값 또는 거부 사유를 반환한다. | IPv4 loopback에서 별도 SSH 연결 세 개로 시각 교환, Actual, 결과를 나눈다. 실제 차량 요청을 낼 수 없는 등록 목표 0.5m/s 관측 프로파일이다. |

Front는 조향·제동을, Rear는 구동·BMS·Power를 소유한다. 각 Leaf가 직접 CAN socket으로 명령을 받고 상태를 발행한다. 프로세스 전용 seqpacket은 원래 owner envelope, lifecycle/ACK, credit과 보호 요청을 전달한다. 명령·상태 frame은 실제 CAN 수신 ID·길이·바이트와 결속한 뒤 기존 codec에서 해석한다. CRC 오류 주입은 P05 생성 뒤에 수행한다. BMS와 Power의 기존 공유 관측에는 같은 머신의 단일 writer mailbox를 쓴다. 격리 vCAN 결과의 적용 범위는 소프트웨어 통신이다.

NX CPU 배치는 Central 1번/FIFO11, Front 2번/FIFO18, Rear 7번/FIFO18, Leaf 순서대로 4·5·4·5·6번/FIFO17, Plant 3번/FIFO19, 독립 감시 0번/FIFO20이다. 수신 SDK와 보조 작업은 기존 배치를 쓴다. 네트워크 namespace와 vCAN 생성은 시험 실행 중에만 필요하다. Linux 스케줄링 및 MAXN·동적 클록 설정을 영구 변경하지 않는다.

관측 경로에서 Host는 최초 관측 시각 그대로 전송한다. 네 번의 왕복에서 얻은 offset 구간의 교집합에 1ms 연구 여유를 양끝에 적용하고 0.9초마다 갱신한다. NX는 이 범위에서 최악 age를 사용해 60ms SpeedPI 기한을 검사한다. 수신 thread, 최신값 mailbox, 50Hz release와 제한된 결과 송신 queue를 분리했다. 새 관측이 없어도 제어 태스크는 실행한다. 교차 장치 측정치는 이 변환에 의존한다. 취득부터 계산 결과 귀환까지의 시간은 Host 시계만으로 잰다.

## 물리와 내구성

Host writer는 현재 유효한 motion proof를 다시 확인한 뒤 물리를 진행한다. 10ms 기본 물리, 1ms actuator 적분, 320개 solver bin을 유지한다. 새 Host 전용 옵션은 매 tick 완료 후 최초 미래 release를 예약한다. 이전 tick을 몰아서 실행하지 않는다. CARLA와 native EV 모델 사이에는 실제 solver receipt의 모델 정산 의존성이 남는다. 디스크 commit은 별도 작업이다.

새 실행마다 전용 SQLite 파일 하나를 생성한다. 동일 파일을 덮어쓸 수 없다. SCHED_OTHER writer가 64개 고정 슬롯을 순서대로 소비한다. 각 세션에는 run·session·actor·generation·step을 기록한다. 각 frame에는 원래 적용 ticket/application, 정상·보호 proof 바이트, 각도·압력·토크, 코일과 그 원래 시각, 네 바퀴 값과 solver work 320개를 보관한다. 같은 frame의 EV 정산에는 SOC 및 에너지 누계를 기록한다. frame과 ticket은 고유하다. SQLite WAL은 synchronous=FULL이다. 모델 정산값을 CARLA에 제공하는 시점과 저장 완료 시점이 다르다. 외부의 저장 완료 표시는 settlement transaction이 COMMIT된 frame까지만 발행한다.

queue 포화, 순서 단절 또는 저장 실패 시 생산자는 시험을 종료한다. 사후에는 SQLite integrity, 외래키, 미정산 row, clean drain과 독립 CARLA trace의 전체 frame을 모두 검사한다. 생산자 강제 종료 시 재개 가능한 증거는 살아남은 연속 prefix까지다. RAM에만 있던 마지막 receipt의 정확한 복원이나 crash 후 자동 주행 재개는 OPEN이다. 기존 동기식 원장은 계속 별도로 사용한다.

## 실측과 미완료 항목

- NX 정상 회차 `smoke-06`에서 여덟 PID의 INIT/Release ACK mask는 255였다. 조향·제동·구동은 각각 212개 명령을 받았다. 다섯 Leaf의 owner와 감시 기회 합계는 17,622개였고 4ms deadline 위반은 0건이었다. 일부 선행 회차에서는 종료 시점에 위반이 발생했다. 단일 정상 회차를 장기 보장으로 사용하지 않는다.
- Host 10ms, NullRHI·inline renderer 절대 격자 첫 회차는 81구간에서 멈췄다. tick 간격 p95 10.053ms, 최대 10.174ms, 10ms 초과 38/80이었다. apply→acquisition end p95는 1.448ms였다. 구동 Leaf가 본 HV 입력 dependency가 검사 시점에 30.929ms로 기존 30ms 한계를 넘었다. 정상 권한으로 진행한 구간은 0개였다. 디스크 대기를 줄여도 입력 기한은 그대로 적용된다.
- 기존 M7의 별도 5ms/파생 HV 50ms 연구 조건에서 900개 구간 중 정상 734개, 만료 중 적용 0개를 기록했다. 물리 4.5초에 wall 5.722초, 244개 슬롯을 건너뛰었다. 같은 조건의 Host 보호 요청 회차에서는 최대 속도 0.0224m/s, 선택→첫 보호 물리 106.28ms, 1MPa 제동 211.24ms, 자연 정차 522.09ms였다. 두 회차 모두 900개 solver·EV 결과를 대조했다.
- 바퀴 관측을 연결한 별도 5ms 회차에서는 900개 원본이 NX에 전달됐다. 제어 release 315회, 유효 계산 288회, 건너뛴 release 0회였다. release 지연 p95 0.068ms, 계산 p95 0.032ms, 유효 입력의 최악 age p95 7.256ms, Host 취득→계산 귀환 p95 27.688ms였다. 이 경로에는 BMS 주행 허가, P05 DriveReceiver의 현재 표본 및 NX 제어 명령을 Host Plant에서 수용하는 경계가 남아 있다.
- NX에서 Central 강제 종료, owner 일시정지, CAN CRC 오류, private vCAN down을 실제 주입했다. 조향 Leaf를 종료했을 때 생존 ECU와 SimpleVehicle에서 보호 반응이 있었지만 죽은 역할의 ACK가 없어 전체 보호 판정기가 timeout을 기록했다. 재가입은 원래 Zone의 Leaf들이 종료된 뒤 새 Zone을 시작해야 한다. 세션 재발견, 2번째 epoch의 ACK 255, 명시적 정상 재승인, 이전 명령 거부는 각각 따로 검사한다.

## 재현

대용량 원본·학습 데이터·모델을 가져오지 않고 기존 M12-2B Host/NX 빌드 환경과 같은 소스/의존성을 사용한다. 아래 변수는 각 장치의 프로젝트 전용 경로다. 창은 Host 데스크톱의 기존 DISPLAY를 사용한다. 실행마다 새 디렉터리와 사용하지 않는 loopback 포트를 지정한다.

```bash
# NX. PREFIX는 기존 vSomeIP 3.7.6·Boost prefix, OPENSSL은 M12-1 전용 OpenSSL의 usr 디렉터리.
cmake -S . -B "$BUILD" -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
  -DSTRATADRIVE_SOMEIP_PILOT=ON -DCMAKE_PREFIX_PATH="$PREFIX" \
  -DOPENSSL_INCLUDE_DIR="$OPENSSL/include" -DOPENSSL_CRYPTO_LIBRARY="$OPENSSL/lib/aarch64-linux-gnu/libcrypto.so" \
  -DCMAKE_CXX_FLAGS="-isystem $OPENSSL/include/aarch64-linux-gnu" \
  -DCMAKE_BUILD_RPATH="$OPENSSL/lib/aarch64-linux-gnu;$PREFIX/lib"
cmake --build "$BUILD" --parallel 4 --target someip_front_adapter m12_speed_observer
bash deploy/m12_2r/run_ecus.sh "$BUILD" "$PREFIX/lib" "$NEW_ECU_RUN" normal
# 개별 회차는 central-stop, owner-pause, socketcan-crc, socketcan-bus-loss,
# leaf-stop, restart-live 등을 사용한다. Rear 선택은 STRATADRIVE_FAULT_REAR=1이다.
```

```bash
# Host. 기존 CARLA_ENGINE, CARLA_SOURCE, CARLA_PY, CARLA_FIXTURE 환경을 읽은 뒤 실행한다.
cmake -S . -B "$HOST_BUILD" -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
  -DSTRATADRIVE_M7_HOST_HARNESS=ON -DSTRATADRIVE_M12_WALL_RUNTIME=ON
cmake --build "$HOST_BUILD" --parallel 3 --target m12_wall_plant m12_wall_journal_probe
export M12_WALL_PLANT="$HOST_BUILD/tests/integration/carla/m7_1g/m12_wall_plant"
python3 deploy/m12_2r/test_wall_journal.py \
  "$HOST_BUILD/tests/integration/carla/m7_1g/m12_wall_journal_probe" "$NEW_RECOVERY_RUN"

# 새 모듈을 설치·복원할 때는 해당 엔진을 쓰는 CARLA 프로세스가 모두 종료돼 있어야 한다.
module=(python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" \
  --source "$CARLA_SOURCE" --output "$NEW_MODULE")
"${module[@]}"
"${module[@]}" --install
trap '"${module[@]}" --restore' EXIT
bash deploy/m12_2r/run_wall.sh "$SSH_ALIAS" "$NX_PROJECT" "$NEW_RUN" "$PORT" wall10-view
python3 deploy/m12_2r/audit_wall.py "$NEW_RUN/trial"
python3 deploy/m12_2r/audit_observer.py "$NEW_RUN"
```

`wall10`은 비렌더링 10ms, `wall10-view`는 실제 960×540 chase RGB GUI와 센서, `wall5-study`는 기존 5ms 연구 조건이다. 이 Host에 보관한 실행 파일은 `build/m12-2r-host/bin/m12_wall_plant`, 모듈 빌드는 `build/m12-2r-host/module-final/`이다. 위 명령에서 `NX_PROJECT=stratadrive/m12-2r-accc3029`로 지정한다. GUI는 단일 physics writer에 명령을 보내지 않는다. `wall5-cut`은 연구 조건에서 물리 관측이 NX에서 되돌아온 뒤 시험 전용 터널만 끊는다. 상세 회귀 실행법은 [M12-2B 종료 검증](m12-2b-closeout-orin-nx.md)을 따른다.

## 다음 통합 순서

1. Host CARLA를 유일한 물리·actuator·EV 소유자로 두고 NX SimpleVehicle의 PlantIO를 교체한다. 격리 ECU에 이미 적용된 3개 actuator 명령, BMS 허가, 코일, lifecycle 및 credit을 같은 세션의 원본으로 묶는다. 서로 다른 시계의 timestamp를 서명된 payload 안에서 고쳐 쓰면 P05·parent 결속이 깨진다. Host의 수용기는 원본을 보존한 채 별도 clock bound로 현재 경계 전체의 유효성을 검사해야 한다.
2. Host의 실제 바퀴·압력·토크·전기 관측을 NX Leaf 입력에 연결한다. 기존 DriveReceiver가 이 피드백을 P05로 수용한 뒤에만 50Hz의 정상 제어 입력으로 사용한다. 현재의 관측 반환은 정상 권한을 주지 않는다. 100Hz Localization, 20Hz Planner와 50Hz Controller의 같은 세션 release 증거를 남긴다.
3. 10ms 물리에서 Drive가 보는 HV 원본과 dependency, 1ms actuator 표본, Power Leaf release를 한 시계에서 추적한다. 30ms 기한을 그대로 적용하면서 불필요한 한 구간 지체를 줄일 수 있는지 확인한다. 정속·감속·곡선·정상 정차·HV-off·Complete와 주행 중 실제 전체 링크 손실을 차례로 실행한다.
4. 새 epoch와 여덟 ACK 후 재무장·옛 명령 거부를 종단에서 확인한다. 위 주행이 통과하면 M960 shadow를 동일 분산 차량에 추가하고 30초, 5분, 30분으로 연장한다. 그때 GUI 조건별 전체 속도와 기존 0.049×를 비교할 수 있다. 현 연구 프로파일의 구간 속도에서 전체 시스템 개선 배수를 산출할 수 없다.
5. M12-4에는 M960의 GPU 추론과 영상 전달을 별도 예산으로 두고 보행자·원거리 검출 품질을 함께 검증한다. Nano640의 독립 보행자 Recall 29.22%는 운용 게이트 미달이다. 현재 결과로 모델이나 Reference를 교체하지 않는다.

## 최종 실행에서 확인한 경계

**보호와 화면.** `extended5-cut`에서는 유효한 바퀴 관측이 NX에서 돌아오고 CARLA가 0.263m/s로 이동하는 동안 전용 터널 세 개를 닫았다. Host 감시는 최근 자신이 발행한 frame과 원래 acquisition에 일치하는 응답만 사용한다. 같은 응답의 재전송으로 60ms 표본 기한을 연장할 수 없다. 연결 단절 뒤에도 Host가 자체 시계로 보호를 선택했다. 차단→선택 54.91ms, 첫 보호 물리와 토크 소거 209.21ms, 1MPa 제동 263.18ms, 자연 정차 789.23ms였다. 마지막 100개 물리 구간에서 자세·속도·바퀴 정지를 확인했고 900/900구간을 정산했다. 같은 설정의 최종 회차 `extended5-final-cut`은 차단 직전 0.265m/s, 차단→보호 선택 45.31ms, 토크 소거 199.57ms, 1MPa 253.52ms, 자연 정차 779.30ms였다. 이 회차도 900/900구간을 정산했고 마지막 100구간 정지를 확인했다. 정상 명령은 Host 시험기에서 생성됐으므로 NX 정상 Actuation lane 상실 시험은 여전히 남아 있다.

최종 10ms 비렌더링 조건 `extended10`은 81개 구간, 정상 0개, tick 간격 p95 10.015ms였다. Live View 조건 `extended-view`는 총 31프레임을 표시했다. 29프레임은 수동 제어 입력이 없는 초기 렌더링에서 나왔고 두 프레임은 bind 이후에 추가됐다. 실제 물리 5구간에서 `native_owner_packet_missing`으로 멈췄다. GUI ON/OFF의 정상 주행 지속 성능 비교는 OPEN이다.

**FIFO 종료 경합.** `smoke-final`은 조향·제동·구동 각 213개 명령과 정상 정차를 완료했지만 종료 중 Drive owner에 4ms 위반 8건이 발생했다. 한 Leaf가 종료 직후 같은 FIFO CPU에서 CSV를 기록하는 동안 이웃 owner가 계속 실행 중이었다. 종료된 Leaf는 감시 종료 후 기록 전에 SCHED_OTHER로 내려가도록 수정했다. 수정 후 독립 정상 세 회차의 다섯 Leaf owner·watchdog 기회는 각각 17,564, 17,838, 17,572건이며 세 회차 모두 4ms 위반 0건이었다. 기존 startup·정상·종료 위반을 판정에서 제외하지 않았다. Leaf는 fixture 디렉터리 소유자 ID로 내려가며 scheduling 권한만 남기고 `no_new_privs`를 설정한다. kernel 차원의 우선순위 역전, SDK mutex 대기와 I/O 대기의 개별 소요 시간은 OPEN이다. 원본 CSV에서 release 지연, 경과 시간, thread CPU 시간을 따로 확인할 수 있다.

**GPU 동시 부하.** M960 ORT CUDA FP32 1.32.0 고정 영상 10Hz replay, NX 여덟 ECU의 SimpleVehicle, Host CARLA↔NX 바퀴 관측이 실제 시간을 공유하도록 실행했다. 첫 회차 650개 입력 중 298개 추론 완료, 348개 pending 교체, 4개 시작 전 만료였다. 완료한 298개 모두 100ms 이후였다. 전처리/추론/후처리/전체 p95는 각각 21.75/198.74/1.18/221.03ms다. 4.58Hz를 처리했고 기한 내 전달은 0Hz였다. GPU 추론과 겹친 ECU·Plant·watchdog 기회 31,732개에서 종료 중 16회 위반, 바퀴 관측 제어 release 374회에서 skip 0회를 기록했다. 같은 NX 시계에서 정상 ECU 구간 중 완료된 추론은 12개다. 보드 전체 최대 GPU 99%, RAM 4,135MB(tegrastats 표기), Tj 68.09°C, 평균/최대 입력 전력 17.84/21.07W였다. 모델 단독 수치나 전체 자율주행 폐루프 수용값으로 전용할 수 없다. `run_gpu_load.sh`와 `audit_load.py`로 이 부하 및 중첩 집계를 재현한다.

**동일 부하 재시험.** 종료 기록 수정 후 `load-study-final`에서 650개 입력 중 299개 완료, 346개 교체, 5개 시작 전 만료였다. 전처리·추론·후처리·전체 p95는 21.84·198.60·1.20·221.00ms, 처리량 4.59Hz, 기한 내 전달 0Hz였다. 실제 GPU 작업과 중첩된 ECU·Plant·watchdog 실행 기회 31,630개에서 4ms 위반 0건, NX 관측 제어 release 315회에서 skip 0건이었다. 정상 ECU 구간과 겹친 완료 추론은 13개다. 최대 GPU 점유율 99%, RAM 4,172MB, Tj 68.72°C, 평균/최대 보드 전력 17.89/21.07W였다. 이 시험은 같은 보드에서의 자원 경합을 확인한 것이다.

**세션 재가입.** Front와 Rear 재시작에서는 각각 이전 Leaf 2개와 3개의 실제 종료를 pidfd로 확인한 뒤 새 Zone을 시작했다. 생존 Central이 발행한 epoch 2에서 8-role ACK를 받았지만 차량 관리가 `SourceProtection`을 선택해 정상 구동이 거부됐다. Central 자체를 종료·재시작한 회차에서는 생존 Zone PID가 유지됐고 epoch 2의 정상 무장·새 명령 수용·정상 정차가 관찰됐다. 첫 회차에는 생존 Zone의 감시 기록이 2세대 종료 전에 끝났다. 각 2ms/4ms 계약을 보존하면서 기록 길이를 두 세대로 확장한 `rejoin-coverage`에서는 감시 오류 0건이었고 Central의 수신 queue overflow가 전체 판정을 실패시켰다. 동일 조건의 두 재시험에서도 재현됐다. 세 회차에서 두 번째 Central이 정상 정차를 완료한 뒤 각각 27.139·27.190·27.164ms에 8칸 수신 queue가 넘쳤다. 개별 Leaf 재시작부터 재승인까지의 검증과 옛 명령의 종단 거부는 미완료다.

**저장 복구.** 독립 프로세스에서 header만 commit, receipt만 commit, settlement도 commit한 각 시점에 SIGKILL을 보내고 실제 SQLite를 재개방했다. 각각 receipt/settlement 0/0, 1/0, 1/1로 복구됐고 모두 미완료로 남았다. 중복 삽입과 writer 잠금은 완료 표시 없이 거부됐다. 정상 close만 1/1과 drained를 남겼다. CARLA 원본과 대조하는 감사는 별도로 통과해야 한다.

| 종료 항목 | 판정 | 실제 확인한 범위 |
|---|---|---|
| R0 모드 분리 | PASS | 별도 실행 옵션·target·모듈·원장. Reference launcher 보존 |
| R1 독립 ARM64 8역할 | PASS | Central·두 Zone·다섯 Leaf의 PID, lifecycle, 정상 명령 |
| R1 종단 SOME/IP·SocketCAN | PASS | NX 격리 물리에서 요청·응답·event, 실수신 CAN FD/P05와 원본 상태 반환 |
| R1 FIFO·독립 watchdog | PASS | 분리 시험기에서 2ms/4ms 정상 반복 및 감시 고장 주입. 전체 분산 CARLA는 R3에서 평가 |
| R2 Host 독립 물리 진행 | PASS | NX 수신을 기다리지 않는 실제 CARLA tick·원본 solver. 10ms 정상 주행은 실패 |
| R2 비동기 Actuation/Actual | OPEN | 실제 원본 wheel/제어 결과 왕복. NX의 주행 권한을 Host에서 수용하는 경로 미완료 |
| R2 EV 저장 경계 분리 | PASS | 단일 모델, 순서 보존, FULL commit 후 저장 확인, bounded failure, 독립 감사. crash 뒤 미관측 tail은 미확정 |
| R3 AI 없는 실시간 차량 폐루프 | FAIL | 기본 10ms 조건이 구동 전에 보호로 전환. 정속·곡선·정상 정차 통합 수용 미달 |
| R4 전체 차량 링크 손실 후 제동 | OPEN | 5ms 관측 링크 차단으로 실제 물리 정차 확인. 전체 정상 Actuation 링크는 R3에 의존 |
| R4 전체 세션 재가입 | FAIL | Zone 재시작 후 새 epoch와 여덟 ACK가 발생해도 SourceProtection으로 재무장 거부 |
| R5 AI 부하 중 통합 제어 독립성 | OPEN | 실제 GPU·ECU·관측 제어가 동시 실행됨. 동일 차량의 전체 ECU 통신·제어 통합 미완료 |
| R5 실시간 Perception→Planner | OPEN | 동기 SIL에서는 실행됨. 새 wall 경로에서 M960 결과를 정상 권한으로 수용하지 않음 |
| R6 전체 시스템 지속 실행 | OPEN | 정상 차량 통합 게이트 전. GPU 65초 workload와 단기 ECU 시험에 한정 |
| R7 기존 기능·안전 회귀 | PASS | 독립 SIL 및 보호 재평가 범위를 구분 |
| R7 재현 실행·Live View | PASS | 별도 launcher, 실제 Host chase 영상 표시, 보드 PID·원장·clock 원본 감사 |

개별 Leaf 강제 종료도 각각 별도 namespace에서 시험했다. 원래 PID의 종료 요청부터 SimpleVehicle의 토크 ≤1Nm·제동 ≥0.1MPa가 기록될 때까지 조향 35.67ms, 제동 49.32ms, 구동 63.25ms, BMS 41.89ms, Power 34.41ms였다. 다섯 회차 모두 사라진 역할을 포함한 전체 전이 대기가 timeout이었다. 이 수치는 실제 CARLA의 1MPa 또는 정차 시간이 아니다.

실시간 증거 감사의 음성 대조에서는 원본을 복사한 뒤 proof, 적용 압력, solver bin, SOC, 마지막 settlement를 하나씩 바꿨다. 다섯 변형 모두 해당 원본 불일치로 거부됐다. M12-2B Host 독립 보호 원본을 다시 평가한 네 절단 조건과 카메라 상실 원본도 모두 통과했다. 기존 전체 링크 절단 기록에서는 정상 401구간 이후 보호 50구간, 1MPa까지 wall 1,980.52ms, 정차 유지까지 4,464.75ms였다. 해당 수치는 Reference SIL의 재평가다.

## Reference 회귀

같은 2K/10Hz M960·GRU 4202/4204 조건에서 실제 Host CARLA와 NX로 네 회차를 실행했다. 각 회차의 판정은 속도·간격 독립 평가, ARM64 계획 재생, 원본 solver work와 EV 검사에 근거한다. F01 seed 11의 첫 회차는 122번째 영상 쌍을 기록한 뒤 NX 영상 lane의 5초 대기가 만료됐다. 같은 제한으로 재실행한 결과를 표에 실었다.

| 시나리오 / seed | 검증 구간 | ARM64 재생 일치 | 속도 MAE (m/s) | 최소 간격 (m) | simulation/wall |
|---|---:|---:|---:|---:|---:|
| F01 / 11 | 1,300 | 216 | 0.00640 | 해당 없음 | 0.0511× |
| F01 / 29 | 1,300 | 216 | 0.00636 | 해당 없음 | 0.0506× |
| F04 / 11 | 2,300 | 416 | 0.06253 | 3.517 | 0.0508× |
| F04 / 29 | 2,300 | 416 | 0.13781 | 3.530 | 0.0508× |

네 회차 합계 7,200/7,200구간, ARM64 계획 재생 1,264/1,264행이다. 기존 F02와 F03 차량·보행자 각 seed 11·29 봉인 원본 6건도 Host native 재생으로 독립 평가를 다시 통과했다. F02/F03 live 분산 재실행은 수행하지 않았다. 원장 중단·commit 후 ACK 손실 시험과 wire 4개가 통과했다. 기존 native 대상 112개는 112개 통과했고 별도 M4 묶음 16개 중 15개가 통과했다. 기존 `TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse` 실패는 남아 있다. Reference 자산 SHA-256·revision 4204와 기존 LFS 35개를 확인했다.

최종 Host 소스에서 Reference 전체 링크 단절도 다시 주입했다. 정상 401구간 뒤 Host가 보호 구간 50개를 정산했다. 차단에서 검출까지 7.15ms, 토크 소거까지 105.95ms, 1MPa까지 2117.70ms, 정차 유지까지 4507.81ms였다. 같은 주행의 논리 시간 1MPa는 210ms였다. 독립 감사가 통과했고 테스트용 CARLA 모듈을 원래 SHA-256으로 복원했다.

## 기록 위치와 식별

Host의 Git 제외 실험 루트는 `build/m12-2r-host/`다. Orin NX의 분리 ECU·관측·자원 원본은 `~/stratadrive/m12-2r-accc3029/results/`에 있다. Reference endpoint는 기존 `~/stratadrive/m12-2b-ab286832/results/`를 사용했다. 각 Host 회차의 `bridge.json` 또는 `nx-result-path`로 상대 실행 ID를 찾는다. 접근 제한된 보드의 epoch 및 bootstrap 원본은 NX에서 유지한다.

| Host 실험 루트 기준 파일 | SHA-256 |
|---|---|
| `nx/final-normal-1/result.json` | `2ae1b895a0660a3024bb2f0eea52f3f565bcf404e1827ed5f01a1063e6640fbc` |
| `gpu-final-overlap.json` | `7ec1abc001c7d66d4482fe60341a6fe324dd20f3c024c2f2c48bfc8626795eed` |
| `extended5-final-cut/cut-audit.json` | `6779ab06f3ae6b5a9688e49d54316f7eea49418649ca9b7fe93c4356f9c999ae` |
| `wal-recovery-locked.json` | `01c5641c7472fbb18e3375f6e85594fc7438546e5d5bf49e5a000c7c98f196c4` |
| `retry-f01-11/solver-audit.json` | `5a096c1bca9d6e20ce37bf11c1e199a733b71f35a024e7873bfa0382b0adb164` |
| `reference-f04-29/audit-arm64/results.json` | `820c9bfe6ede16439483b0f08f1d9dbc7b29aceb0fe199cbd29c2bc22e049e34` |

보드 빌드 및 실행에 사용한 소스 13개의 SHA-256을 Host에서 만든 목록과 원격에서 대조했다. ARM64 `someip_front_adapter` SHA-256은 `34789e19402727a92c954c8fb3636ead049723a79e7c98cd19f2ce47aee849c6`이다.

M12-2B 전체와 M12-2R 전체는 **OPEN**이다. 실시간 자율주행 수용은 **FAIL**이다. M12-3의 정식 성능 판정은 10ms Host 물리에서 NX가 발행한 정상 명령을 적용하고 주행·보호를 통과한 뒤 시작한다.
