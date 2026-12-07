# M12-RB 저속 Runtime 개발 계측

## RB1 실행 계약

기준은 `fb1a7924`의 v3 원본이다. M12-3 개발 계측은 승인된 저속 CARLA 전용 환경에서 시작한다. 실제 8 ECU, SOME/IP·CAN/P05, 독립 보호, 원천 시각과 권한, 10ms 단일 물리 writer와 EV 정산, WAL 내구성을 유지한다. 첫 후보는 ECU 2/4ms, 제어 50Hz, 계획 20Hz, actuator 1ms, solver 320, HV 30/30ms, staging 2ms, clock 50ms와 기존 제어기를 사용한다. 비영상 주행의 상류에는 fixture가 목표와 경로를 공급한다.

`STRATADRIVE_M12_RECORDING=audit|runtime|debug`로 같은 Host 실행물의 기록만 선택한다. 기본 Audit은 streaming 회차의 publication CSV를 필수로 요구한다. Runtime은 CSV writer를 생성하지 않고 대상 sequence 수를 센다. Debug는 해당 publication 시각을 선택 기록하며 손실·드레인 결과를 남긴다. 공통 wire 원본, 선택 P05, clock, 물리 receipt, 320-bin work, WAL, 9개 guard, 보호 사유, EndAck는 모두 계속 기록한다. Runtime에서는 미선택 proof의 최초 shared-slot publication 지연 분포를 판정할 수 없다.

독립 run UUID와 실행물 해시·프로파일·경로·속도·매체를 고정한다. 개발 측정에서 보호가 발생하면 정상 구간을 거기서 닫는다. 새로 고정한 최종 인수 설정에서는 0.5m/s 8초 직선, 30초 직선, 30초 곡선을 각각 **첫 회차부터 3/3** 집계한다. 결함 수정은 새 revision에서 시작한다. 300초 내구성·동일 CARLA actor 재가입은 OPEN, Thor·PREEMPT_RT·DDS/Zenoh와 고속 20→40→60km/h는 후속 범위다. [기존 판정](m12-v3-acceptance.md) · [M14 경계](m12-review.md#m14)

### 정차 개발 측정과 인수

0.5m/s의 v3 비교 기준은 요청→Complete 2.5초, 물리 정차는 차체 속도 절댓값 ≤0.001m/s와 네 solver wheel 정지다. 요청→첫 양의 제동압, 첫 요청 후 표본부터의 경로 길이와 시각, 실제 속도, 60ms 확인 및 원래 lease/ACK, 접촉기 개방·HV-off·Complete, durable EndAck와 프로세스 종료를 구분한다. 제동 5초와 ACK 후 PowerDown 2초 및 lease 만료를 유지한다. 첫 0.5m/s 후보는 Git 소스의 기존 2.5초 fixture를 사용한다. v3 NX의 7.5초 관찰 패치는 봉인되어 있다. 1.0/2.0m/s 확장은 속도별 거리·시간을 독립 근거로 정한 뒤 별도 revision에서 검증한다. M8 30km/h의 8.478초 물리 정차·9.278초 Complete는 단계 구분의 근거다. [모델 및 실측](../docs/test-plan/normal-stop-30-contract-review.md)

### 실행 순서

1. 기존 v3 모든 13회에 구 인수 판정과 분야별 판정을 함께 재생한다. 보존 위치는 `/e/stratadrive-m12-2r-review/final-r3-v3`다.
2. 동일 신규 Host/NX 바이너리의 Audit과 Runtime으로 0.5m/s 직선 8초를 비교한다. Runtime 30초 직선·곡선 첫 회차와 별도 대표 보호 시험을 수행한다. 짧은 설정은 800 frames/500ms 연속 대역, 긴 설정은 4,900 frames/30초 대역이다. 정상 회차의 추가 분모와 미측정 행을 공개한다.
3. 최초 오류의 원천 owner·release·시각을 확인한다. 반복 전 같은 실패를 다시 측정할 이유가 있는지 결정한다. NX AI는 기존 Reference와 shadow 자료로만 비교하고, 실제 차량 권한은 독립 품질과 wall-clock 연속 공급을 검증한 모델에 한정한다.

## 기존 v3 재생과 원인

`runtime_verdict.py`는 원래 `check_run`으로 joint를 재계산한다. 별도로 정상 차속 대역, 선회 경로, guard 전체 분모, 물리 정차·Stop 결과, 최종 정산, writer, UE 종료, 300초 지속을 기록한다. 보호 프레임이 있다는 사실은 `OBSERVED`로 표기하며 고장 주입 응답 시간은 전용 감사에서 검증한다. 13개 독립 세션의 joint가 봉인 판정과 일치했다. [원본 및 해시](m12-v3-acceptance.md)

| v3 회차 | joint | 실제 달성 구간 | 최초로 확인된 문제 또는 종료 근거 |
| --- | --- | --- | --- |
| short01/02/03 | 3/3 PASS | 각 800 frames, 대역 약 0.610초 | 정차·HV-off·EndAck·종료 |
| long01 | FAIL | 11.090초 정상 대역 | Rear 슬롯 7490 미실행, 이후 독립 보호 |
| long02 | PASS | 30.180초 | 4,900 frames, WAL 9,800/9,800, 마지막 durable frame 5363 |
| long03 | FAIL | 19.930초 | Central `carla-speed-input`, 당시 로그는 생성과 수용 거부를 합침 |
| curve01 | FAIL | 274 frames, 대역 0초 | Host `proof publication writer full`, WAL 최고치 2/64, UE 종료 130 |
| curve02 | FAIL | 30.180초, 정상 정차 Complete | 이후 Power guard 결손, EndAck 미완료 |
| curve03 | PASS | 30.180초 | 곡선 추종과 정차·종료 |
| straight101 | FAIL | 1.0m/s 30.180초 | 정상 정차·종료, 요청→Complete 2.897200초로 v3 2.5초 초과 |
| curve101 / straight201 | 모두 FAIL | 각각 0초 / 1.330초 | Host wire writer 포화, EndAck 미완료 |
| curve201 | FAIL | 2.0m/s 11.151초 | 정상 권한 만료 후 frame 3872 보호. 후행 Drive fault는 다른 사건 |

0.5m/s long02의 논리 파일 크기는 Host wire 314,464,998B, NX wire 314,464,998B, Python trace 648,303,473B, publication 5,949,571B였다. 49초 물리를 분모로 하면 두 wire는 각각 6.42MB/s, trace는 13.23MB/s, publication은 0.121MB/s다. trace에는 사후 export가 포함되므로 실시간 디스크 부하로 합산하지 않는다. WAL 최고치 6/64, 최장 commit batch 19.994ms였다.

## M4와 Central 진단

M4의 `power-status-received`는 독립된 feedback sequence를 token 필드에 저장한다. 정상 논리 원본에서 17개 상태 행이 명령과 epoch/token이 겹쳤고, 예를 들어 명령 119의 전원 상태 행에는 명령 송신 시각이 없다. 명령을 Central(7)→Front(0)→Steering/Brake(2/3) 또는 Central(7)→Rear(1)→Drive(4)로 추적해 zone 명령과 leaf frame의 원천·내부 및 외부 만료를 검사한다. 양쪽 물리 응답 동등성 검사를 유지하고 누락·오배달·시각 변조 대조를 추가했다. 수정 전 15/16, 수정 후 논리 시험 17/17이다. [회귀 및 독립 대조](../tests/unit/m4_async_runtime_test.cpp)

NX Central은 `carla-speed-generation`과 `carla-speed-coordinator`를 구분한다. 최초 실패에서만 원래 wheel 시각·해당 release, grant 시각·만료·허용, 요청 parent 원천·만료와 coordinator enum을 기록한다. 경로 오류에는 pose source와 release도 남긴다. v3 long03의 원인은 원본의 관측 한계로 미확정이다.

## AI 계측과 M14 경계

| 실제 경로 | 기존 NX 근거와 RB1 범위 |
| --- | --- |
| 취득·압축·전달·복원 | 2K C2 비교에서 Host 압축 86.27ms, NX RX 45.21ms, 복원 35.14ms, 전달 전체 187.64ms. 같은 장면·통계의 각 열이며 단계 p95들을 합산하지 않는다. 원래 전달 목표 40ms와 별도 평가한다. |
| 인지 | 2K D-FINE-M960 전처리·추론·후처리 전체 p95 192.35ms. 960×576 A6-N warm tick→결과 ACK p95 88.91ms, 보행자 recall 29.22%. 운영 권한은 미선정이다. |
| Localization·Metric World Model·Classical/Learned·Supervisor | M11 및 M12-2 F01/F04의 simulation-time 기능 근거를 유지한다. NX GRU 단독 첫 반복 p95 0.844ms, D-FINE 동시 2.343ms. RB1 비영상 fixture에서 이 경로의 원래 영상→판단→제동 wall 지연은 미측정이다. |
| Controller | RB1에서 NX wheel→SpeedPI, 곡선 pose→Pure Pursuit 및 실제 wheel/pressure/torque와 물리 정산을 측정한다. |

M12-4 영상 후보는 동일 품질의 입력에서 전달·복원과 추론을 분리해 비교한다. 모델 변경은 미사용 독립 장면의 거리·클래스별 품질, 원본 age와 연속 공급을 확인한 뒤 shadow로 시험한다. 2K F01–F07 전체 GUI ON/OFF, thermal 동시 부하, 양 후보 만료 뒤 실제 보호는 M12-3 전체 Reference의 잔여 측정이다. M14에서는 속도 상한·곡률·제동 예산·센서 유효거리·예측 horizon 및 actuator 설정을 속도 단계별로 재검증한다. [NX 배포](m12-1-orin-nx.md) · [영상 측정·품질](m12-1c-orin-nx.md) · [M14 검증](m12-review.md#m14)

### 후속 속도별 물리 정차 비교 프로토콜 rb-stop-v1

평탄한 동일 CARLA fixture의 개발 비교용으로 정상 대역 상단 `v=목표+0.05m/s`, 제동 형성 예산 0.25초, 유효 평균 감속 목표 0.5m/s², 위치 여유 0.02m를 고정한다. M6 보호 actuator의 230ms 실측 계약과 M8 정상 요청 감속 1m/s² 및 10/30km/h 정차 결과를 참고한 **설계 선택값**이다. M6 보호와 정상 제동의 동특성 차이 때문에 각 실행에서 실제 속도·시간·거리를 모두 판정한다. 첫 상한은 `0.25+v/0.5`, 거리 상한은 `0.25v+v²/(2×0.5)+0.02`다.

| 목표 m/s | 물리 정차 상한 s | 요청 인접 표본 포함 경로 상한 m |
| ---: | ---: | ---: |
| 0.5 | 1.35 | 0.460 |
| 1.0 | 2.35 | 1.385 |
| 2.0 | 4.35 | 4.735 |

요청 직전 확실히 취득된 위치부터 첫 물리 정차까지 XY 길이를 합하고 마지막 물리 취득의 NX 상한 시각을 쓴다. 첫 속도 대역, 그 후 관측된 최대 속도, 정상 권한과 물리 정차를 확인한다. 원래 60ms 안정 확인, 5초 제동 timeout, 원래 lease/ACK, ACK 뒤 2초 PowerDown과 HV-off, EndAck·process exit를 개별 요구로 보존한다. `stop_envelope.py` 결과는 물리 하위 판정이다. v3 straight101 재생은 2.165초·1.136m, 원래 Complete 2.897초로 v3 joint FAIL이다. RB1 저속 인수에는 최초 시험 전에 고정한 원래 2.5초 및 독립 분야별 검사를 적용한다. [M6 actuator 예산](../docs/test-plan/evidence/m6_physical_response/README.md) · [M8 저속 실제 응답](../docs/test-plan/evidence/m8_stop/README.md) · [M8 30km/h](../docs/test-plan/evidence/m8_stop30/README.md)

1.0/2.0m/s 개발 fixture는 별도 Git revision `b9005c67`으로 고정했고, 이를 포함하는 `417879ed`를 빌드했다. 이 NX 실행물은 해당 속도에서 제동 5초, 종료 2초와 인계·관찰 여유 0.5초를 더한 7.5초까지 관찰한다. 합격은 물리 한계와 원래 guard·lease·ACK·HV-off·EndAck 및 경로 판정 전체로 결정한다. 2.5초 legacy 결과도 병기한다. 4개 상태 전이와 원래 BMS 상태·전압을 비실시간 종료 단계에서 기록한다. 0.5m/s 시험과 바이너리·분모를 분리하고, 해당 속도 직선에서 정상성을 확보해야 다음 속도로 확장한다.

## 재현 및 실행물 식별

실측 원본 루트는 Host `/e/stratadrive-m12-rb`, NX `~/stratadrive/m12-2r-164048f5/results`다. `rb1-{audit,runtime}-{short,long,curve,fault}-NN`이 회차 식별자다. Host 원본 옆 `.env`, `.host-sha256`, `.nx-sha256`은 설치 전에 고정한 값이고 `.install`, `.restore`는 CARLA 플러그인 교체 및 원상 복구 결과다. 실행마다 새 이름과 빈 출력 디렉터리를 쓴다.

RB1 Host 소스는 `4f6ee3db`, NX 소스는 `6e5a049d`다. Host는 `STRATADRIVE_M12_WALL_RUNTIME=ON`으로 `m12_remote_wall_plant`, NX는 Release·`STRATADRIVE_SOMEIP_PILOT=ON`으로 `someip_front_adapter`를 빌드한다. 실제 SHA-256은 각각 `f7be979932f6205755fc9811655865b5d8ba8dc7b6f12eb623f1bb145b8fc739`, `0d557a6f87fae7e9ecd516f50d0259f9895cfebb2c4d55aae559006774e7349e`다. v3의 Low/NullRHI·EarlyZPass=2 모듈을 사용했고 정상 저속 NX는 Git에 있는 2.5초 fixture를 사용했다.

같은 장비의 0.5m/s 30초 직선 예시는 다음과 같다. `NEW_ID`는 동일 Host/NX의 이전 시험명과 겹치지 않도록 지정한다.

```bash
(
  set -e
  source build/m12-2-host/local.env
  export M12_REMOTE_PLANT=/e/stratadrive-m12-rb/m12_remote_wall_plant
  export STRATADRIVE_M12_NX_SOURCE=src-rb1 STRATADRIVE_M12_NX_BUILD=build-rb1
  export STRATADRIVE_BOUNDED_CLOCK=1 STRATADRIVE_CARLA_STREAM=1 STRATADRIVE_M12_RECORDING=runtime
  export STRATADRIVE_M12_GAME_PRIORITY=10 STRATADRIVE_M12_TUNNEL_PRIORITY=8
  export STRATADRIVE_M12_WAL_ROOT=/home/alswoghd/stratadrive-m12-curve/wal
  export STRATADRIVE_M12_SPOOL_ROOT=/d/shin/stratadrive-m12-2r-v3-retained/spool
  export STRATADRIVE_M12_WIRE_ROOT=/d/shin/stratadrive-m12-2r-v3-retained/wire
  export STRATADRIVE_WALL_TICKS=4900 STRATADRIVE_PLATEAU_MS=30000 STRATADRIVE_TARGET_MPS=0.5
  export STRATADRIVE_PROOF_DELAY_US=0 STRATADRIVE_CARLA_ACTUATOR_2MS=0
  unset STRATADRIVE_M12_ROUTE STRATADRIVE_WALL_FAULT STRATADRIVE_CARLA_COMPONENT_FAULT
  id=${NEW_ID:?new run ID required}
  out=/e/stratadrive-m12-rb/$id
  module=(python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE"
          --source "$CARLA_SOURCE" --output /e/stratadrive-m12-2r-review/final-build/module)
  "${module[@]}" --install
  trap '"${module[@]}" --restore' EXIT
  bash deploy/m12_2r/run_integrated.sh orin stratadrive/m12-2r-164048f5 "$out" "$id"
  python3 deploy/m12_2r/runtime_verdict.py "$out" --ticks 4900 --plateau-ms 30000 --profile runtime
)
```

8초 직선은 800/500, 30초 곡선은 4900/30000과 `STRATADRIVE_M12_ROUTE=curve`를 사용한다. 대표 고장은 800/500에서 `STRATADRIVE_WALL_FAULT=actuation`이다. Audit은 같은 바이너리로 `STRATADRIVE_M12_RECORDING=audit`, publication 시각과 양쪽 wire writer 비용을 함께 측정하는 Debug는 `debug`를 사용한다. `check_recording_replay.py RUN --ticks N --plateau-ms M`으로 동일 입력에서 원본과 선택 CSV를 제외한 보존 집합을 독립 재감사한다. [변경 전 원본 재현](m12-v3-acceptance.md)

## 실제 Host–Orin NX 결과 · 2026-12-07

| 조건 | 봉인 v3 joint | RB1 Runtime joint | 최초 회차부터 확인한 결과 |
| --- | ---: | ---: | --- |
| 0.5m/s 8초 직선 | 3/3 | **3/3** | 각 800 frames, 정상 목표 대역 0.610초, 정차·정산·정상 종료 |
| 0.5m/s 30초 직선 | 1/3 | **3/3** | 각 4,900 frames, 연속 목표 대역 30.170–30.180초, WAL 9,800/9,800 |
| 0.5m/s 30초 곡선 | 1/3 | **2/3** | 첫 두 회차 정상. 세 번째는 19.580초 목표 대역 후 보호, EndAck 미완료 |
| 움직이는 중 actuation 공급 단절 | 기존 R4 별도 | **대표 고장 1/1** | 주입→검출 13.190ms, zero torque 14.016ms, zero torque와 1MPa 동시 달성 218.735ms, 물리 정지 629.476ms |

세 반복군 모두 독립 session 세 개, 같은 실행물 및 설정임을 재감사했다. Audit 및 Debug 단회는 위 분모에서 제외한다. 곡선 첫 회차는 실제 곡선 대역 30.20초에 횡방향 오차 p95 0.00296m, 방향 오차 p95 0.0910°였다. 세 번째는 정상 명령 2,263 frames, Host 보호 2,555 frames였고 전체 4,900 frames 원본과 EV 정산 및 UE 정상 종료를 회수했다. 주입 회차는 0.1770m/s에서 시작해 632개 보호·570개 정지 frames를 기록했다. 고장 전용 감사의 9개 항목을 통과했다. RB1 전체 R4 인수는 별도다. [세션·분야별 판정 및 원본 식별자](m12-rb-results.json)

### 기록 비용과 원본 대조

- 같은 RB1 실행물의 8초 첫 Audit은 publication 13,321행·962,064B, 최고 대기열 4, 최장 pickup 1.417ms·포맷 0.067ms였다. Runtime은 13,317건의 publication을 계수하고 해당 상세 파일에 0B를 썼다. 양쪽 모두 정상 선택 472 frames와 최종 EndAck를 확인했다. 두 실행의 active simulation/wall은 1.000298과 1.000314였으며 Host Plant 평균 CPU는 각각 9.83%와 10.25%였다. 단회 CPU 차이로 비용 절감을 추정하기 어렵다.
- 49초 물리 기준 v3 long02에서 약 5.95MB였던 publication은 RB1 long01에서 81,657건 계수·0B가 됐다. 같은 RB1 회차의 독립 Host/NX wire는 각각 314,421,429B(6.42MB/s), WAL의 최종 SQLite 파일은 70,819,840B(1.45MB/s 상당), trace는 648,293,853B(13.23MB/s 상당)였다. SQLite 최종 파일 크기에는 반복 commit 쓰기량이 나타나지 않는다. WAL 최고 대기열 2/64, 최장 pickup 1.054ms·commit 8.843ms였다. v3 long02에서는 6/64, 9.998ms·19.994ms였다.
- 같은 원본을 사용하는 재생 대조에서 Audit short01의 13,321행, v3 long01의 24,932행을 각각 제외했다. 원천 복구와 선택 P05, 원래 시각·만료, 보호, 실제 물리·정산 값 및 기존 joint가 각각 일치했다. v3 long01의 3,404개 보호 frames도 보존했다. 두 원본에서 필수 물리 receipt의 누락·중복·역순을 모두 거부했다. Debug 선택 writer의 열기·쓰기 실패와 Audit의 필수 실패는 별도 native 검사에서 검증했다.
- 별도 Debug 8초 직선이 정상 종료했다. 각 wire에서 21,531개, 50,685,441B를 기록했고 파일 크기와 카운터가 일치했다. Host/NX 각각 최초→마지막 enqueue 약 8.12초, 생산량 각각 6.24MB/s, 최고 대기열 모두 10/512였다. 최장 pickup은 Host 1.428ms·NX 3.212ms, 최장 개별 쓰기는 1.024ms·2.499ms였다. Debug publication은 13,322행, 누락 0, 최고 대기열 3이었다. Host `031719ef`의 SHA-256은 `ff9f16f5ca432fac5a36d79d8ecfcc8e021fc2d96c249ed912e0de4bc4418cf0`, NX `417879ed`는 `96d6b0c08f2ff6032fe0704b0fd12a160e391a7135865baf1ca87775ba69f407`이다.

### 실제 M12-3 비영상 성능

RB1 long01의 10ms 물리 활성 구간에서 simulation/wall은 1.000038이었다. bind→close 전체는 0.3167로 준비·종료 구간을 포함한다. 정상 목표 대역 MAE는 0.0155m/s였다. 세 actuator의 선택 원천 10,290개를 NX 적용 상한에서 측정해 command age p95 6.340ms·최대 6.565ms, Actual age p95 5.717ms·최대 5.924ms를 확인했다. 정상 선택 3,430회의 최소 admission margin은 1.170ms였다. NX SDK send p95는 Central 0.0178ms, Front 0.0279ms, Rear 0.0169ms였다. Host의 pump→admission, admission→stage, stage→prephysics p95는 각각 0.0429·0.0370·0.0035ms였다.

NX tegrastats 55개 표본에서 보드 RAM 최대 1,649MB, GPU 최대 0%, CPU 코어 평균 점유의 최고치 30.875%, TJ 최고 60.656°C, 입력 전력 평균 8.951W·최고 9.595W였다. Host UE/Plant 평균 CPU는 해당 프로세스 기준 21.49%/8.81%, RSS 최고 3,183,919,104B/12,320,768B였다. 요청 후 첫 양의 제동압 73.6ms, 차체·네 바퀴 정지 1.134초, 요청 후 첫 위치부터 0.303m, 양 Zone Stop ACK 1.278초, 접촉기 개방 관측 1.324초, Complete 1.877초로 측정했다. 별도 원본 재생에서 첫 StopLease 전에 차체와 네 바퀴가 연속 정지한 물리 표본 15개를 확인했다. clock 불확실성을 차감한 표본 간 지속시간 하한은 139.415ms였다.

### 최초 실행 결손과 M12-4 작업 순서

1. 곡선 세 번째의 최초 확인 경계는 NX Front(CPU 2) slot 11731이었다. 원천 release와 4ms deadline은 NX ns 272835971257631·272835975257631, 본문 start/end는 0, 독립 검출은 272835975271204였다. 0.328ms 뒤 Power(CPU 6) slot 11820도 start/end 0으로 검출됐다. 각 후속 슬롯이 실행됐지만 첫 누락은 원래 분모에 남는다. 두 직전 루프의 wall/CPU 구간은 각각 3.684/0.075ms, 3.670/0.029ms였다. 원본만으로 해당 구간의 커널 대기 원인은 특정할 수 없다. publication writer는 없었고 WAL 최고치는 2/64였다.
2. M12-4의 첫 비교에서는 같은 곡선·속도·빌드에서 Front/Power의 예정 wake와 실제 스케줄 전환, 해당 CPU의 IRQ를 짧은 구간에 수집한다. 2ms release, 4ms 감시와 원래 만료를 유지하고, 확인한 원인 한 곳만 바꾼 새 revision에 독립 3회를 배정한다. Central 원천·grant와 Host staging은 당회 최초 경계에 대한 증거가 생기면 비교한다. wire와 trace의 추가 축소 후보는 선택 원천·결손·보호를 독립 재생할 수 있을 때 시험한다.
3. 비영상 제어와 별도로 영상은 2K M960의 192.35ms 처리 및 C2 전달 187.64ms를 분리 측정한다. 품질·원본 age·동시 부하를 만족하는 shadow 후보에 한해 실제 저속 연결을 검토한다. 전체 AI wall-clock 폐루프, 300초 정상 내구, 동일 actor 복귀 및 전체 M12-5 인수는 OPEN이다.

### 1.0/2.0m/s 직선 개발 시험

0.5m/s 직선의 3/3을 근거로 M8의 고정 Town06 직선 경로만 단계적으로 시험했다. Host는 RB1 Runtime, NX는 `m12-rb-stop-observer`의 `417879ed`를 썼다. 0.5m/s 곡선이 2/3이므로 상위 속도 곡선은 보류했다. 각 속도는 독립 개발 1회다.

| 속도 | 실제 정상 대역 | 요청→물리 정차 / 이동 거리 | 종료 및 판정 |
| --- | ---: | --- | --- |
| 1.0m/s | 30.180초 | 2.164초 / 1.136m | 단계별 **PASS**. Complete 2.917초로 legacy joint **FAIL** |
| 2.0m/s | 1.330초 | 정상 정차 요청 전 보호 전환 | 단계별·legacy 모두 **FAIL**, EndAck 미완료 |

1.0m/s에서 첫 정차 표본 속도는 1.012m/s였다. StopLease 전 연속 물리 정지 표본 15개의 시간 하한 139.834ms, 두 Zone ACK 2.308초, PowerDown 진입→Complete 0.609초였다. 최종 BMS 원본은 Off·접촉기 개방·28.3V를 보고했다. 4,900개 물리 프레임과 최종 durable EndAck, 양단 정상 종료를 확인했다. 시험 전 고정한 관찰 한도·판정기는 각각 `b9005c67` 및 `288d7773`에서 추적한다.

2.0m/s에서 Host는 `Plant wire writer full` 후 링크 상실을 기록했다. 최초 보호 frame 2210의 속도는 2.063m/s였다. NX 시계로 환산한 Host 보호 선택은 273627339968286–273627340469302ns, 후속 Drive HV dependency 만료 검출은 273627355607599ns로 선택 상한보다 15.138ms 늦었다. 당시 dependency age는 30.014ms였다. watchdog 최초 결손은 보고되지 않았다. 정상 1,840개·Host 보호 2,979개를 포함해 4,900개 물리 프레임과 WAL 9,800개를 정산했지만 필수 wire writer·종료 정산 인수는 실패했다. Runtime이 생략한 publication은 32,006건이었다. 같은 v3 속도에서도 Host wire 수용 실패가 관찰됐다. 해당 Runtime 회차는 wire writer의 정확한 점유 및 스레드 대기 시간을 기록하지 않는다.

12월 13일 M13 핵심 범위에는 0.5m/s 곡선 첫 결손의 개선과 동일 설정 재검증을 우선한다. 2.0m/s 재시도 전에는 두 번째 독립 병목인 Host 필수 wire의 enqueue·pickup과 매체 쓰기 지연을 Debug에서 비교한다. 필수 원본 두 끝과 원래 보호 예산을 유지한 상태로 저장 부하를 줄일 방안을 검토한다. 속도별 인수와 M14의 20→40→60km/h 목표는 각각 추적한다.

### 검증 및 재감사

- Release native 1,715/1,715 및 M4AsyncRuntime 17/17을 통과했다. 별도 wire 형식 검사는 4/4, WAL의 header·receipt·settled·duplicate·lock·clean 중단/복구 검사는 6/6이었다. publication 4개 검사를 ASan+UBSan 및 TSan에서 재실행했고, Debug wire도 양 sanitizer 구성에서 64건·3,072B를 끝까지 기록했다. 이 호스트에서 TSan 첫 실행은 프로세스 주소 배치 충돌로 시작하지 못했고 `setarch x86_64 -R`로 실행해 통과했다.
- `runtime_verdict.py`의 `recording`은 검증 가능한 원래 packet과 모든 물리·WAL 입력·commit, 필수 writer 상태를 판정한다. 종단 EndAck·HV-off·정상 종료는 `shutdown`에서 확인한다. 곡선 세 번째는 정산 기록을 회수했지만 정상 종료 ACK가 없어 전체 FAIL이다. 두 wire는 발신·수신 원본의 전달 일치를 검증하는 데 사용한다.
- [RB1 재현 도구](m12_2r/run_integrated.sh)에서 저장한 원본에 아래 명령을 실행한다. `RUN`은 해당 시험의 디렉터리다. 속도 확장 비교 명령의 예시는 1.0m/s 직선이다. `--observe-dwell`은 첫 StopLease 전에 연속된 차체·네 wheel 정지 표본의 보수적 시각 차이를 추가한다. Central의 60ms 내부 확인 설정과 외부 물리 관측을 각각 볼 수 있다.

```bash
python3 deploy/m12_2r/endurance_metrics.py "$RUN" --target-mps 0.5
python3 deploy/m12_2r/selected_clock.py "$RUN"
python3 deploy/m12_2r/host_stage_report.py "$RUN"
python3 deploy/m12_2r/audit_repeats.py "$RUN1" "$RUN2" "$RUN3" --ticks 4900 --plateau-ms 30000
python3 deploy/m12_2r/stop_envelope.py "$SPEED_RUN" --target-mps 1 --phased-route "$SPEED_RUN/route-audit.json" --observe-dwell
```

실측 후 14개 회차의 설치·복원 영수증과 현재 설치 경로의 실제 파일을 대조했다. 시험 중 CARLA 모듈 SHA-256은 `4a405bc2d74f20f0a62a5557acf805fea04173b465f0f180bf0ea0ad055d7e9b`, 마지막 원상 복원 SHA-256은 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`였다. 최종 재감사 소스는 `35e4b213`이다. JSON에는 회차별 session·바이너리와 원본 판정 파일의 해시, 실제 분모, 관측 범위를 함께 남겼다. [실측 데이터](m12-rb-results.json)
