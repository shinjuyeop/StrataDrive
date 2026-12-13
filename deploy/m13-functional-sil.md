# M13 분산 simulation-time SIL

기능 검증은 M12-2B의 실제 Host–Orin NX 폐루프를 사용한다. CARLA와 Host Plant가 물리 연산, 센서 취득, 액추에이터 모델, EV 정산과 원본 보관을 담당한다. Orin에서 인지, Localization, Metric World Model, Planner, 차량 제어 및 Central–Zone–Leaf owner를 실행한다. Central과 두 Zone 사이에는 실제 vSomeIP를 쓰고 Zone과 Leaf 사이에는 SocketCAN/P05를 사용한다. 기능 모드의 ECU owner는 하나의 ARM64 native 프로세스에서 실행하므로 별도 ECU 프로세스의 단독 중단·재가입은 다른 시험 범위다. [M12-2B 근거](m12-2b-closeout-orin-nx.md)

## 시간과 권한

CARLA의 물리 스텝은 10ms, Plant 적분은 1ms, Planner는 20Hz, Controller는 50Hz로 실행한다. 매 스텝은 같은 세션·프레임의 실제 센서, 이전 solver 영수증과 검증된 명령을 사용한다. 동기 카메라 모드는 원래 노출에서 네 프레임 뒤에 같은 RGB·Depth 쌍을 전달한다. Metric 장면 200ms와 기존 pose·Wheel·IMU 유효성은 논리 시간에서 검사한다. 실제 I/O 대기는 채널과 프로세스마다 유한하며 모든 측정은 원래 도메인으로 기록한다. `operating-v1`·`service-v2`의 실시간 독립 감시와 실측 결과를 유지한다. [실시간 운영 결과](m13-host-audit.md)

`STRATADRIVE_M12_PLANNER=classical`은 유효한 Metric 장면을 사용하는 Classical 명령으로 차량을 제어한다. `learned`는 기존 Learned 후보, PlanGate, Safety Supervisor와 Classical 후보를 함께 사용한다. 유효한 후보의 원래 명령이 Controller와 ECU를 거쳐 실제 물리 프레임에 적용된다.

## 재현과 판정

동일한 Git 소스에서 Host `m12_plant_owner`와 Orin `m7_wheel_shadow`를 빌드하고, 기존 M12-2 모델·SDK 환경을 사용한다. M960과 GRU 4202·4204는 기존 고정 실행물을 사용한다. [모델·SDK와 로컬 환경](m12-2-orin-nx.md#실행과-보존)

```bash
export STRATADRIVE_M12_STREAM_PLANT=1 STRATADRIVE_M12_LIVE_CAN=1
export STRATADRIVE_M12_LIVE_SOMEIP=1 STRATADRIVE_M12_HOST_EVIDENCE=1
STRATADRIVE_M12_PLANNER=classical deploy/m12_2/run_distributed.sh \
    "$SSH_ALIAS" "$NX_ROOT" "$NEW_CLASSICAL" f01 11 "$CLASSICAL_PORT"
deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_LEARNED" f02 11 "$LEARNED_PORT"
```

`f02`는 곡선, `f03-car`와 `f03-pedestrian`은 각각 정지 차량과 보행자 대응이다. `f04-30`은 기존 추종 기준을 적용하는 18~21초 구간을 포함한다. 선행차 목표 속도를 22~24초에 1.0에서 0.65m/s로 낮추고 27~30초의 실제 선행차·자차 속도와 오차, 최소 간격으로 응답을 판정한다. 이전 추종 기준, 최소 간격 1m, 늦은 구간의 속도 오차 MAE 0.25m/s와 자차 속도 0.9m/s 미만, 원본 인지·물리·정산 대조를 요구한다.

`f04-30`의 감속과 `f03-pedestrian`의 횡단에는 아래의 격리 CARLA 시험 모듈을 사용한다. 엔진이 정지된 상태에서만 설치하고 시험 종료 후 원래 모듈을 복구한다. 선행차 감속은 지정한 차량 한 대의 속도 참조를 각 10ms 물리 스텝 안에서 바꾼다. 보행자는 기존과 같이 지정한 논리 프레임에 횡단을 끝낸다. 엔진의 본차 제어와 외부 변경 요청 차단은 기존 검사를 적용한다.

```bash
module=(python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" \
    --source "$CARLA_SOURCE" --output "$LEAD_FIXTURE_BUILD")
"${module[@]}"
(
    "${module[@]}" --install || exit
    trap '"${module[@]}" --restore' EXIT
    deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_PEDESTRIAN" f03-pedestrian 11 "$PEDESTRIAN_PORT"
    deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_FOLLOW" f04-30 29 "$FOLLOW_PORT"
)
```

Host 감사 모드는 원격 증거를 격리한 임시 볼륨에서 전송한다. 원본 길이·순서·해시와 Host의 영구 저장을 확인한 범위를 회수한다. 물리·EV 영수증은 시작부터 Host에 남는다. 수신·저장이 끊기면 독립 기록 감시가 실패를 기록하며 이후 정상 barrier 응답을 중단한다. 종료 감사에는 Host의 `nx/` 보관본을 사용한다.

```bash
M12_AUDIT_HOST="$SSH_ALIAS" M12_AUDIT_ROOT="$NX_ROOT" \
    python3 tests/integration/carla/audit_m11_classical.py "$RUN/trial" \
    --output "$RUN/audit-arm64" --native-replay "$PWD/deploy/m12_2/replay_arm64.sh"
python3 deploy/m12_2/audit_stream.py "$RUN" --socketcan "$RUN/nx/socketcan.csv" --someip-dir "$RUN/nx"
python3 tests/integration/carla/audit_m7_1r_work.py "$RUN/trial" --output "$RUN/solver-audit.json"
```

Learned 실패는 `M12_LEARNED_FAULT=timeout`을 지정한 `f01`으로 재현한다. 영상 공급 중단은 `STRATADRIVE_M12_DROP_CAMERA_FROM=55`와 `STRATADRIVE_M12_CUT_AFTER=800`을 지정한다. Plant 연결 단절과 NX 프로세스 중단은 각각 `STRATADRIVE_M12_CUT_LANES=actual`, `central`을 지정한 `f01`을 사용하고 `STRATADRIVE_M12_HOST_PROTECT=1`과 `STRATADRIVE_M12_CUT_AFTER=401`을 설정한다. 주입과 실제 보호는 `deploy/m12_2/audit_fault.py`로 대조한다. 보호 모션은 실제 CARLA solver의 토크·제동압·정차 유지와 위치를 사용한다.

## 최초 Classical 실측

`classical-f01` seed 11은 13초의 논리 운행과 1,300개 solver·EV 정산을 완료했다. 원본 카메라 130쌍과 ARM64 계획 재생 216개 행이 모두 일치했고, Controller 권한과 물리 적용을 대조한 구간은 1,079개였다. 속도 유지 MAE는 0.00679m/s, 진행 거리는 15.105m였다. 예상하지 않은 보호는 0건이었다. 모든 흐름의 원본 SOME/IP와 SocketCAN 송수신을 대조했다.

물리 루프의 RTF는 0.031×였고 영상 결과의 wall-clock barrier p95는 936.866ms였다. Planner가 사용한 장면의 논리 age p95는 92.000ms이며 Controller Wheel age p95는 12.000ms였다. 양쪽 시계를 세션마다 분리해 계산한 결과다. Native와 CARLA 검증은 성공했고, 이 첫 회차의 외부 실행 셸은 실행 중 파일을 편집한 영향으로 종료 명령에서 오류가 발생했다. 이후 실행은 시작 전에 별도 복사한 런처에서 진행한다. 첫 회차의 Host 보관본은 NX 원본 및 보드 로그와 대조했다.

기본 `main`의 Native admission은 36/36을 통과했다. 지난 합성 운영 소스의 38건 중 3건은 Reference 30ms 계약에 대한 시험이다. 5ms 결합 시험에서는 운영용 정상 입력 한도를 적용하자 시험이 금지한 30ms 초과 적용과 정상 권한이 관측됐다. 나머지 두 시험에는 구조화 preview의 더 긴 예비 대기에서만 수용될 표본이 필요했다. 운영 정책에서 그 표본 수가 0이었다. 당시 실패와 현재 Reference의 판정을 각 프로파일의 결과로 보존한다.

## 최초 Learned 실측

`learned-f04-30` seed 29에서 30초·3,000개 물리 스텝을 실행했다. 카메라 원본 300쌍과 ARM64 계획 재생 556개 행이 일치했다. 자격 판정 후 실제 물리 적용을 대조한 1,362개 구간에서 Learned 1,357개(99.63%)와 Classical 5개를 확인했다. Learned 적용 1,169개에서 Classical만 사용할 때와 목표 속도가 달랐다. 보호는 0건, 최소 추종 간격은 3.526m, 정속 추종 MAE는 0.142m/s였다. 물리 루프는 RTF 0.0303×, 카메라 barrier p95는 wall-clock 기준 958.887ms였다.

이 회차에서 D-FINE의 첫 추론 노드 6,020개가 CUDA에 배치됐고, Learned 후보 추론 p95는 3.290ms였다. NX 보드 샘플에서 CPU 코어 평균의 최대 22.4%, GPU 최대 99%, RAM 최대 3,170MB, 접합 온도 최대 59.0°C, 평균 입력 전력 6.70W를 기록했다. 해당 값은 board 전체의 단기 관측이다. 원본 RGB·Depth와 물리·전기 증거를 합친 Host 보관본은 약 3.1GiB였다. 장시간 검증은 Host 저장 여유와 런타임에 쌓이는 데이터를 함께 관찰해야 한다.

감속 인수는 실패했다. 소유권이 활성화된 뒤 클라이언트의 선행차 속도 변경 요청을 CARLA가 거부했다. 후반의 실제 선행차 속도는 여전히 1.000m/s였다. 변경된 시험 모듈의 재시험과 감속 판정은 별도로 기록한다. 원격 증거 7개는 원래 바이트와 해시를 검증했다. 첫 정리 시도에서 진단용 `tail`이 임시 볼륨을 사용하고 있어 unmount가 실패했다. Host 복사본과 보드 로그를 다시 대조한 뒤 NX 사본을 회수했고, 이후에는 원격 관찰자도 생산 종료 표시에 맞춰 닫는다.

시험 모듈을 처음 적용한 재시험에서 선행차와 스크립트의 소유권 바인딩은 확인했다. 실행은 775번째 물리 영수증에서 끝났다. 논리적으로 연속인 노출 사이에 실제 5초가 지나면서 NX 영상 수신기가 입력 대기를 종료했다. 실제 Plant 링크 단절을 준비한 첫 시도도 같은 영상 대기 오류로 15번째 영수증에서 종료돼 고장 주입 지점에 도달하지 못했다. 두 회차에서 시험 종료 당시 마지막 물리 영수증의 CARLA 정산은 확인되지 않았다. Host 원장의 해당 ACK는 나중에 보관본에서 확인했다.

Host 증거를 사용하는 동기 기능 모드에서는 노출 사이의 대기를 최대 55초로 제한한다. 프레임 열 개와 전송 중인 한 프레임의 5초 제어 감시를 반영한 한도다. 레코드 수신·송신은 기존 5초 기한을 적용한다. 제어 연결 감시, 논리 장면 만료 및 권한 검사는 각자의 경계에서 유지한다. 중단 복구에서는 새 논리 스텝을 진행하기 전에 종료된 제어의 마지막 실제 물리 영수증을 대조한다.

## Learned 곡선 인수

`learned-f02` seed 11은 13초에 15.146m를 진행했다. 횡오차 p95 0.028m, 최대 0.030m, 방위 오차 p95 0.350°이며, 최대 속도는 2.039m/s였다. 확인한 구간 중 Learned 507/512(99.02%), Classical 5/512이며 보호 전환은 0건이었다. 카메라 원본 130쌍, ARM64 계획 재생 216행, 개별 solver·EV 정산 1,300건 및 SOME/IP·SocketCAN을 대조했다. 물리 RTF는 0.0302×, 영상 barrier p95는 wall-clock 923.305ms였다. CARLA·Host Plant·NX 및 증거 감사 종료 코드는 모두 0이며, SHA-256을 대조한 뒤 NX 임시 기록을 자동 회수했다. [기계 판독 결과](m13-functional-sil.json)

## Learned 추종과 선행차 감속 인수

`learned-f04-30v3` seed 29에서 22~24초의 감속을 독립 ActorSnapshot으로 확인했다. 27~30초 실제 선행차 속도 평균은 0.650m/s, 자차는 0.702m/s이며 추종 MAE는 0.0519m/s였다. 전체 최소 간격은 3.041m이고 기존 정속 구간의 MAE는 0.140m/s였다. 감사 대상 1,362구간 중 Learned가 1,357개(99.63%)에서 실제 적용됐고 보호 전환은 0건이었다. 30초의 물리·EV 정산 3,000개와 카메라 300쌍을 감사했다. 물리 루프 RTF는 0.0314×이며 CARLA·Host Plant·NX·보관 종료 코드는 모두 0이었다. 시험 종료 뒤 기존 CARLA 모듈을 복구했다. [기계 판독 결과](m13-functional-sil.json)

## 정지 차량 대응

`learned-f03-car` seed 29는 20초·2,000개 물리 스텝에서 정지 차량을 인식하고 NormalStop을 완료했다. 첫 정차 판단의 자차 속도는 1.512m/s였다. 실제 제동 응답은 논리 시간 78.0ms, 0.05m/s 이하 도달은 1.628초, 시험 전체 최소 간격은 4.370m였다. 정상 정차 유지, Stop ACK 및 P05 원본의 HV-off를 확인했다. 보호는 0건이다. 정차 인계 전에 감사한 278개 중 Learned가 273개(98.20%)에 적용됐다. 카메라 200쌍과 물리·EV 정산을 대조하고 양단이 정상 종료했다.

최초 감사는 실제 SocketCAN이 붙인 CANFD_FDF 표시를 로컬 owner의 고정 플래그와 비교해 중단됐다. 같은 원본을 다시 읽고 Linux의 FD 표시를 허용한 뒤 CAN ID, 길이, P05, 취득 시각 및 접촉기 상태를 모두 검사했다. 이전 감사 종료 상태와 재감사 결과를 함께 보존한다. [기계 판독 결과](m13-functional-sil.json)

첫 보행자 실행은 Host에 설치된 이전 CARLA 모듈에서 횡단 종료 바인딩을 반환하지 않아 물리 스텝 0에서 중단됐다. 실패 응답 전후의 바인딩 상태를 기록하고, 주행 권한이 발행되기 전에 중단된 회차는 소유한 원격 리스너를 종료한 뒤 남은 증거를 보관한다. 횡단 인수에는 기능 모듈로 실행한 회차만 사용한다.

`learned-f03-ped-v2` seed 11에서는 보행자의 횡단 종료를 원본 ActorSnapshot으로 확인했다. 정상 정차 요청에서 제동까지 논리 시간 78.0ms, 정차까지 1.628초이며 최소 간격은 4.410m였다. 정차 유지·정상 Stop ACK·HV-off를 확인했다. Learned가 감사한 접근 구간 중 263/268(98.13%)에서 실제 적용됐고 보호는 0건이었다. 원본 카메라 200쌍, 물리·EV 정산 2,000개, SOME/IP·SocketCAN 및 양단 종료를 대조했다.

## Learned 시간 초과와 Classical fallback

`learned-timeout` seed 29의 13초 직선 기능 시험에서 Learned 예측 시간 초과를 주입했다. Supervisor는 같은 결정에서 유효한 Classical을 선택했고, 8.0ms 뒤 원래 Classical 명령이 CARLA 물리에 적용됐다. 세 개의 유효한 Learned 결과를 관측한 뒤 첫 검출로부터 268.0ms에 Learned 적용이 재개됐다. 총 512개 적용 중 Learned는 494개, Classical은 18개였다. 속도 유지 MAE 0.00637m/s와 보호 전환 0건을 기록했다. 스트림·물리 및 보관 감사와 양단 정상 종료를 확인했다.

## 공통 카메라 입력 상실

`learned-scene-loss`에서 연속 노출 6개의 공급을 의도적으로 건너뛰었다. 마지막 유효 장면이 다음 10ms 물리 구간을 덮기에는 약 8.0ms만 남아 Supervisor가 보호를 선택했다. 보호 전에는 정상 적용 470개를 확인했다. 보호 물리 구간 시작 이후 토크 차단은 논리 시간 100ms, 제동압 1MPa는 200ms, 정차까지 720ms와 0.430m를 기록했다. 영상 공급을 복구한 뒤에도 이전 세션의 정상 권한은 발행되지 않았고, 마지막 178개 영수증에서 정차를 유지했다. 스크립트가 예정된 보호 구간을 종료하기 위해 제어 입력 연결을 닫았으므로 일반 런처의 종료 코드는 1이었다. 별도의 보호 물리 감사와 Host 기록 감사가 통과했다.

## 실제 NX 프로세스·연결 중단

`learned-process-cut`에서 Central–Zone–Leaf owner가 실행되는 NX 프로세스에 실제 종료 신호를 보냈다. `learned-link-cut-v2`에서는 Plant가 쓰는 인증된 SSH 연결만 끊었다. 두 회차에서 고장 이전 물리 영수증 401개의 순서와 마지막 정상 주행 권한을 확인했다. 마지막 정상 권한은 Host가 회수했고, 독립 보호의 첫 물리 스텝부터 0Nm가 적용됐다. 보호 정산은 각 50개이고, 마지막 10개 영수증은 정지 유지 기준을 충족했다. Host와 CARLA의 정상 정리 및 NX 원본 감사가 통과했다.

| 실제 주입 | 연결 검출 wall-clock | 첫 0Nm 물리 확인 wall-clock | 1MPa 논리 시간 | 물리 정차 논리 시간 | 정지거리 |
| --- | ---: | ---: | ---: | ---: | ---: |
| NX 프로세스 중단 | 50.4ms | 217.1ms | 210ms | 410ms | 0.136m |
| Plant SSH 연결 단절 | 20.5ms | 198.4ms | 210ms | 410ms | 0.136m |

두 시험 모두 자차 약 0.53m/s에서 시작했다. 1MPa 물리 확인까지 실제로는 각각 6.47초와 5.61초가 걸렸다. 시간표의 논리 기준점은 첫 보호 물리 구간이며 wall-clock은 고장 주입 시각 기준이다. 100ms 운영 통신 상실 검출 상한과 운영 프로파일의 물리 응답 판정은 기존 별도 범위를 유지한다.

## Town04 5분 기능 운행 후보

후속 M13의 GRU 4302가 5분 Town04 기능 SIL과 독립 종료 감사를 통과했다. 아래는 이전 후보의 실패 원본과 해당 시점의 분석이다. [4302 물리·EV 정산과 운행 인수](m13-active-continuity.md#4302-기능-및-실시간-sil)

`endurance-5`는 기존 Town04 연속 경로에서 10ms 논리 스텝 30,000개를 실행한다. 선택한 AI 계획의 목표 속도에는 0.5m/s 이하의 운행 상한을 적용한다. 같은 세션에서 0.5m/s 운행, 0.3m/s 감속 운행, 정차 유지, 0.5m/s 재출발을 순서대로 확인한다. 초기 7~10초, 감속 후 19~22초, 정차 유지 31~34초, 재출발 41~44초의 각 창에서 연속 2초 이상을 요구한다. 정차 유지 기준은 속도 0.01m/s 이하, 토크 1Nm 이하 및 실제 제동압 100kPa 이상이다. 정차와 재출발 중에도 원래 계획·Wheel·pose·grant 검사를 적용한다. 장애물 대응에 따른 NormalStop과 HV-off는 위의 별도 시나리오에서 검증했다.

이후의 정속 MAE 0.10m/s 이하, 최대 속도 0.60m/s, 이동거리 120m 이상, 횡오차 p95 0.30m 및 최대 0.60m 이하, 전체 영상·물리·정산·Host 종료 감사가 판정 기준이다. 장시간 실행기는 최대 5시간과 110GiB의 Host 시작 여유를 요구한다. 이 경우 원본 영상과 물리·EV 원장을 계속 보존하고 진단 RPC를 파일로 직접 기록한다. Host·ARM64 구성 시험을 통과한 뒤 2026-12-11 14:55 KST에 실제 시험을 시작했다. 5분 전체와 이후 15·30분은 완료된 시험의 별도 결과로 판정한다.

첫 5분 후보는 실패했다. 첫 정속 구간에서 최고 속도는 0.574m/s였고 기준 속도 대역 안의 최장 연속 구간은 1.26초였다. 논리 15.602초의 감속 중, 마지막 Learned 조향 목표의 전방 거리가 0.091m로 기존 Pure Pursuit의 0.100m 요구를 밑돌았다. 같은 입력에서 Classical 목표의 전방 거리는 0.942m였다. 당시 EKF 상태와 카메라 장면 원본은 유효했다. 보호로 정지한 뒤 0Nm·1MPa의 정차 유지 영수증 10개를 확인하고 시험을 중단했다. 최종 2,168개 물리 영수증은 모두 정산됐고 Host 보관본을 검증했다.

다음 후보는 Controller 선택 전에 현재 pose에서 두 계획의 조향 목표가 기존 하한을 충족하는지 검사한다. Learned 목표를 사용할 수 없는 경우, 원래 scene·pose·force 조건과 조향 하한을 충족한 동일 release의 Classical을 사용한다. 공통 입력을 잃으면 보호 계약을 적용한다. 운행 상한을 초과한 Wheel 표본에서는 Controller의 양의 가속 요구를 제한한다. 목표·원천·만료·slew 계약을 유지한다.

`learned-endurance-5-v2`는 2026-12-11 15:12 KST에 시작했다. 첫 정속 창의 최고 속도는 0.527m/s였고 3초 전체가 허용 대역 안에 있었다. 초반 감사에서 짧은 조향 목표 때문에 선택된 Classical 명령 세 건이 각각 8ms 뒤 원래 ECU 패킷을 거쳐 물리에 적용됐다. 이전 보호 구간은 정상 권한을 유지해 통과했다.

이 회차의 논리 44.010초 시점에는 정상 상태로 감속, 제동압 100kPa와 0Nm에서의 3초 정차 유지, 같은 세션의 재출발을 확인했다. 4,402개 물리 구간 중 정상 적용은 4,321개이며 보호는 0건이었다. 권한을 대조한 Controller 요청은 Learned 1,028개, Classical 1,062개였고, 원래 계획·명령·물리의 연결 위반은 없었다. 물리 루프 RTF는 약 0.0318×였다.

재출발 뒤 기준 속도 대역을 연속 유지한 시간은 1.10초로 사전 기준 2초에 미달했다. 평균 0.463m/s, 범위 0.415~0.519m/s였다. 같은 세션의 정상 재출발은 관측했고 5분 후보의 재출발 속도 품질은 미수용으로 기록했다. 기존 M11 감사의 Learned 권한 사용률 90% 기준도 별도 지표로 표시한다.

논리 120초까지 원본 물리 영수증 12,001개를 읽었다. 정상 적용 11,920개와 보호 0개였으며 총 이동거리는 36.026m였다. 재출발 뒤 실제 평균 속도는 0.317m/s이고 0.50m/s 기준 MAE는 0.184m/s였다. 논리 60~120초의 Controller release 2,998개에서는 Planner 평균 목표 0.301m/s, 최종 Controller 평균 목표 0.292m/s, Wheel 평균 0.291m/s를 기록했다. 최종 목표 기준 Wheel MAE는 0.025m/s였다. 운행 상한과 Planner의 진행 목표를 구분해 이 차이를 기록한다. 기존 0.50m/s 성능 기준과 이번 회차의 미달 판정은 보존한다.

같은 구간의 평행 Classical 후보를 동일 release에서 비교했다. Learned 선택 2,024개에서 평균 목표는 0.302m/s였고 그때 Classical 후보의 평균 목표는 0.350m/s였다. Classical 선택 976개의 평균 목표는 0.301m/s였다. 이 비교의 제어 구간에서 경로 속도 상한은 0.50m/s, 관측된 최소 전방 여유는 24.086m였고 경로를 막는 장애물은 없었다. 60초 초과 시점의 속도 품질에는 후보가 실제로 제안하는 단기 종방향 속도와 Controller 추종이 함께 관여한다. 새 최저 속도나 모델 튜닝은 이번 증거에 적용하지 않았다.

논리 128.77초 무렵 GNSS 이상치로 5분 후보가 보호로 전환됐다. 원본 보정은 프레임 13056에 도착했고 EKF가 NIS 11.353을 기록해 기존 한계 9.21에서 거부했다. 프레임 13062에서 마지막 승인 GNSS의 age는 160ms였고 Wheel·IMU는 해당 프레임의 원본을 사용했다. 다음 GNSS 보정은 프레임 13066에 승인됐으며 이미 보호로 전환한 세션은 정상 운행을 재개하지 않았다.

첫 보호 물리 영수증은 프레임 13063에서 0Nm를 확인했다. 첫 영수증 이후 200ms에 1MPa, 210ms에 정차했으며 이동 거리는 0.026m였다. 보호 상태에서 연속 10프레임의 정차 유지를 확인했다. 정차 유지 원본을 확보한 뒤 시험을 중단했다. 일반 solver 감사는 trace 안의 ACK 13,999건만 읽어 중단됐다. Host 원장에서 물리 영수증 14,000건의 commit과 ACK, 마지막 프레임 14185의 종료 ACK를 원본과 대조했다. Host 보관 해시를 재계산했고 Orin 임시 기록의 최대 점유는 24.1MiB였다. [프레임별 증거](m13-functional-sil.json)

이 회차의 Host 원본은 15GiB였다. CARLA의 Host 메모리 RSS는 4.61GiB까지 올라갔고 종료 전 30개 표본의 중앙값은 4.22GiB였다. Orin 보드의 최대 RAM 사용량은 3,562MB, 최고 온도는 60.2°C, 입력 전력 평균은 6.75W였다. [자원 계측](m13-functional-sil.json)

회복 후보는 기능 모드에서 `STRATADRIVE_M12_FUNCTIONAL_GNSS_HZ=20`을 설정해 실제 GNSS 취득 간격을 100ms에서 50ms로 바꾼다. 단일 이상치 뒤에도 다음 원본 보정을 기존 150ms 권한 경계 전에 받을 기회가 생긴다. 원래 표본의 프레임·취득 시각, NIS 검사, 150ms 유효성 및 250ms 상실 한계를 적용한다. 이 설정은 기본 10Hz 비교와 별도로 명시해 실행한다.

`learned-f02-gnss20`의 실제 13초 곡선에서 동일 프레임의 원본 GNSS 260개가 누락 없이 50ms 간격으로 도착했다. 카메라 130쌍과 물리·EV 정산 1,300개가 통과했고 보호 전환은 0건이었다. Learned 권한은 10Hz 비교 및 20Hz 후보 모두 507/512였다. 횡오차 p95는 0.028m에서 0.020m, 물리 루프 RTF는 0.0302×에서 0.0313×였다. CARLA·Host Plant·NX·Host 보관이 모두 정상 종료했다.

같은 원본의 ARM64 재생에서 프레임 559의 GNSS만 이상치로 바꾸자 기존 보정 시각을 유지했고, 50ms 뒤 실제 원본 프레임 564로 회복했다. 연속 누락 재생에선 각각 첫 검사 스텝인 약 160ms에 자세가 저하되고 260ms에 측위 사용이 중단됐다. 실제 13초 곡선은 20Hz의 측정 공급과 폐루프를 검증했고, 장시간 속도 품질과 반복성은 남아 있다. [실행 및 감사 결과](m13-functional-sil.json)

```bash
deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_ENDURANCE" endurance-5 11 "$ENDURANCE_PORT"
```

`endurance-15`와 `endurance-30`은 같은 바이너리·경로·운행 상한을 사용한다. 정속 시작 이후의 논리 주행 구간만 늘어난다. 5분 후보가 속도 품질과 연속성을 충족하지 못해 15·30분 시험은 시작하지 않았다. 시간 상한은 각각 실제 15·30시간, 시작 시 Host 여유는 330·660GiB다. Host CPU·RSS와 보관 볼륨을 기록하고 Orin 자원은 보드 계측으로 기록한다. Host NVML은 드라이버와 라이브러리 버전 불일치로 수집할 수 없었다.

Wall-clock 트랙은 영상 처리·렌더링 공백, 간헐적 36~40ms UE 물리 실행 지연, 장면 만료와 Planner 실행 경계, 영상 15·30분의 반복성을 추적한다. 기능 시험에서 기존 장면 수명과 원래 Wheel·IMU 시간을 검사하고 wall-clock 대기는 별도로 기록한다. 현재 30초 기능 시험의 물리 루프 속도 기준으로 5분의 논리 운행에는 약 2시간 45분이 걸린다.

## M14 진입 검토

20→40→60km/h 단계마다 각각 5.56·11.11·16.67m/s를 상한 후보로 평가한다. 정지 장애물 시험의 거리 예산은 `v × 검출·명령·제동압 지연 + v² / (2 × 실측 최소 감속도) + 거리 오차·정지 여유`로 계산한다. 센서 검증 거리와 Planner horizon이 시험에서 얻은 거리·시간 예산을 덮는 속도만 승인한다. 움직이는 선행차에 대해서는 실제 상대 속도와 선행차 최대 감속을 별도로 대입하며 센서 가림, 오검출, 거리 오차를 함께 시험한다.

Learned의 학습과 독립 평가는 속도 단계별로 진행하고 조향 제한, 노면 마찰, 곡률, 장애물 거리 분포를 기록한다. Classical fallback이 같은 속도 구간에서 검증된 경우에만 권한을 넘긴다. 공통 입력을 잃은 경우 각 속도에서 실제 토크 차단, 제동압 형성, 정지거리와 정차 유지를 확인한다. 이번 시험의 물리 속도 범위는 저속 SIL이다.
