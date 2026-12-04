# M12-2 Host CARLA–Orin NX 분산 기능 연결

기준은 `60eeddcc`의 M12-1C와 기존 M11 Simulation-time Functional Integration이다.
이번 시험은 원본 2560×1536 RGB·Depth 10Hz, D-FINE-M960 CUDA ORT FP32, GNSS 10Hz,
IMU·EKF 100Hz, GRU 4202 + 4204, Planner 20Hz, Controller 50Hz를 사용했다.
최대 목표 속도는 2m/s였고 시뮬레이션 소스 기한, 2ms 실행 기회, 4ms 감시 계약은
기존 M11 논리 스케줄을 따랐다. M10의 wall-clock 수용은 OPEN이다. M10 6-region
독립 품질은 P94.14/R96.06%, 현재 단일 뷰는 P84.98/R82.16%로 기록한다.
[M12-1C 실측](m12-1c-orin-nx.md) · [M11 기능 기준](../docs/test-plan/m11-functional-protocol.md)

## 실행 경계와 소유권

- **Host.** CARLA가 월드, 렌더·센서·차량 물리와 320-bin solver work를 생성한다.
  기존 single tick writer가 원본 native P05 proof를 검사하고 가상 actuator를 적용한다.
  별도 Host `m12_plant_owner`가 기존 actuator response, HV·배터리·SOC 및 단일
  EV 정산을 소유한다. 기존 Host GT는 독립 감사에만 저장된다.
- **NX.** 고정 가중치 검사를 거친 CUDA 인지 worker가 실제 RGB를 추론한다.
  NX 제어 어댑터는 IMU/GNSS/Wheel, Host 모델 응답, 유효한 영상 pair의 참조를
  ARM64 native runtime에 전달한다. EKF·Metric World Model·Classical/GRU·Supervisor·
  Controller와 Central/Front/Rear/Leaf의 8-role 세션은 실제 보드에서 실행된다.
  폐루프 실행은 기존 typed owner와 로컬 CAN/P05 메시지 경로를 재사용한다.
- **연결.** 각각의 SSH TCP 연결에 제어/Actual, 영상, 역방향 Host plant를 배치했다.
  영상은 C2 RGB/C1 Depth를 사용한다. 양쪽에서 SHA-256을 확인하고 해상도·센서·
  capture frame·4-frame 제공 phase와 원본 timestamp를 보존한다. NX의 단일 pair
  슬롯은 복원한 Depth와 NX 검출을 한 번 소비한다. Host는 검출을 시각화와 증거에
  복사하며 제어 경로에는 pair 참조만 보낸다. 제어는 기존 native proof를 검증하는
  Host CARLA admission gate를 그대로 사용한다.
- **대기와 종료.** 제어·영상 채널의 프레임 수신은 5초, native 파이프의 결과 대기는
  4초로 제한했다. Host plant 트랜잭션에는 별도 타임아웃이 있다. 중간 연결 손실 시
  새로운 CARLA tick을 허용하지 않고 기존 pause/clear와 latched gate를 사용한다.
  이 시험에서 원본 trace 세션은 하나의 인증된 연결과 run ID에 귀속된다. 재연결은
  새 런처의 INIT부터 시작한다. 원래 epoch의 명령을 다시 보내 권한을 복구하는
  경로는 없다.

Host에만 실제 응답 모델을 만들도록 native rig에 typed plant port를 추가했다.
ARM64에서 Host 모델의 원래 조향각·제동 압력·토크·HV·battery acquisition과 work
transaction을 little-/big-endian ABI 구조 복사 없이 검증한다. 수치 필드는 network byte
order로 전송하고 operation 순서와 메시지 크기를 제한한다. CARLA·Host 모델·NX ECU가
각자 같은 차량의 상태를 별도 적분하는 경로를 만들지 않았다. 제어·인지 모두 실행
가능한 실시간 경로는 이번 런처에서 열지 않는다.

vSomeIP/SocketCAN의 별도 보드 시험은 완료했다. 현재 폐루프에서 그 실제 커널·SOME/IP
프로세스 배치를 되살리는 단계는 OPEN이다. 독립 vSomeIP fixture의 process restart
결과를 CARLA 폐루프에서의 자동 재가입으로 판정하지 않았다.

## ARM64 통신 및 회귀

| 범위 | 관측 |
|---|---|
| vSomeIP / Boost | vSomeIP 3.7.6, Boost 1.85.0 filesystem ARM64 Release를 NX 프로젝트 경로에 빌드. Central·Front·Rear 프로세스의 정상, command-loss, restart-live 각각 PASS. |
| SocketCAN FD | 분리한 front/rear vCAN에서 Zone/Leaf 5건 PASS. 원래 command metadata, 수신과 deadline 이후 보호, Front/Rear 분리를 검사했다. |
| CAN/P05 | 실제 vCAN actuator fixture 40건 PASS. CRC/sequence·silent timeout·overflow·재시작 뒤 이전 counter 거부를 기존 checker로 검사했다. |
| Host 회귀 | 기존 M7 functional 43건, wheel 48건, external plant 23건 PASS. 신규 wire의 payload SHA-256, truncated/duplicate/order/old-run/source phase 검사 4건 PASS. |

vCAN과 vSomeIP namespace는 실제 보드의 시험 중에만 생성했다. 보드 링크 설정과
MAXN·동적 클록, 기존 JetPack은 유지했다. [vSomeIP 3.7.6](https://github.com/COVESA/vsomeip/releases/tag/3.7.6)

## 실제 F01·F04

| 실행 | 원래 CARLA/EV 영수증 | M11 기존 주행 기준 | 실제 Learned 사용 | ARM64 계획 재생 |
|---|---:|---|---:|---:|
| F01 seed 11 | 1300/1300 | 진행 15.151m, 3초 속도 MAE 0.0064m/s, 최고 2.034m/s | 499/512, 97.46% | 216/216 |
| F01 seed 29 | 1300/1300 | 진행 15.151m, 3초 속도 MAE 0.0064m/s, 최고 2.034m/s | 507/512, 99.02% | 216/216 |
| F04 seed 11 | 2300/2300 | 속도차 MAE 0.0476m/s, 최소 간격 3.519m, plateau 간격 p95 4.091m | 99.51% | 416/416 |
| F04 seed 29 | 2300/2300 | 속도차 MAE 0.1155m/s, 최소 간격 3.525m, plateau 간격 p95 4.350m | 970/1012, 95.85% | 416/416 |

네 정상 실행에서 예정된 7,200개의 CARLA 물리 work를 각각 한 번씩 정산했고 예상치 않은 보호 및 정상 정차는 0건이었다. 실제 vehicle/GT로 측정한 주행
수치와 운용 중 NX 계획 provenance를 기존 M11 auditor로 함께 대조했다.
x86_64 호스트의 bit-exact 계획 replay는 첫 행에서 달랐다. 입력과 gate를 바꾸지 않고
동일 ARM64 replay executable로 독립 재현한 뒤 기존 기준이 통과했다. 이 판정은
Host–NX 이종 아키텍처의 비트 단위 동등성을 보증하지 않는다.

지연과 상태 정보는 다음 clock에서 계측한다. CARLA source·planner release·Actual
권한은 원래 시뮬레이션 도메인이다. acquisition callback과 ACK는 Host monotonic,
복원과 인지 단계 및 native 호출은 NX monotonic이다. 애플리케이션 clock bridge는
독립 연결에서 네 timestamp를 교환해 NX−Host 오프셋 구간을 남긴다. 현재 오프셋을
과거 봉인 재생 캡처의 Host monotonic에 적용하지 않는다. 원격 wall-clock normal
authority는 이 기능 런처에서 허용되지 않는다.

## 지연·자원·GUI

봉인 F04 RGB·Depth 16쌍은 양쪽에서 바이트 SHA가 일치했다. NX M960 검출 수와 클래스가
Host 기록과 같았고 최대 confidence 차이 3.58×10⁻⁷, 좌표 차이 0.00025px였다.
실제 live CUDA profile에서도 CUDA 노드와 GPU 실행을 확인했다.

| p95, ms | F01 seed 11 | F04 seed 11 |
|---|---:|---:|
| Host C2/C1 압축 | 71.81 | 63.67 |
| Host 압축 종료→NX 검출 ACK 왕복 | 643.12 | 595.14 |
| Host 압축 시작→NX 검출 ACK | 700.00 | 655.45 |
| NX RGB·Depth 복원 합계 | 70.63 | 70.64 |
| NX 전처리 / GPU 추론 / 후처리 | 17.47 / 335.73 / 1.87 | 17.50 / 266.61 / 2.10 |
| NX 인지 전체 | 353.91 | 283.57 |
| NX 제어 barrier 왕복 처리, Host plant RPC 포함 | 52.54 | 53.25 |

상기 p95는 동시 시험 부하가 있었던 장비 전체의 분산 기능 계측이다. NX 복원 표는
검증 SHA의 별도 비용을 포함하지 않는다. Host ACK에는 왕복 통신과 변환·복원·추론 등이
포함된다. Host 실제 물리 loop 시작부터 마지막 receipt/정산까지 F01은 약 217.65초,
F04는 372.70초였다. simulation/wall 비율은 각각 0.060×, 0.062×다.
벽시계 10Hz·100ms 인지·40ms 전달은 FAIL이다.

NX tegrastats 250ms 표본에서 F01 CPU/GPU 평균은 8.46/18.38%, F04는
6.75/13.78%였다. GPU 최대는 두 실행 99%, 시스템 RAM 최대는 약 7,435MiB,
CPU/GPU 온도 최대는 65.91/66.31°C였다. 보드 입력 전력은 F01 평균/최대
8.53/18.91W, F04 7.93/19.11W였다. 역할별 wall 처리시간과
부하를 고정한 GUI on/off 비교는 후속 계측에 남긴다.

clock bridge 왕복 24회(봉인 재생)와 60회(실제 동시 주행 부하)의 오프셋
구간 최소 폭은 각각 0.858ms, 0.904ms, p95 폭은 5.546ms, 2.335ms였다.
실제 부하에서 1ms 이내는 1/60회였다. 모든 구간의 1ms 불확실도 목표는
충족하지 못했다. 원격 두 monotonic의 직접 차분으로 편도 지연을 계산하지 않았다.

Host X11 데스크톱에서 별도 Tk Live View를 열고 실제 F01/F04 원본 RGB에 동일
frame/source/hash의 NX box가 표시되는 것을 확인했다. GUI 창 크기는 원본 카메라
전송 해상도와 독립이며, 별도 SSH 로그 구독으로 NX 차량·계획 상태를 읽는다.
서로 다른 frame인 인지와 차량 상태는 표시에서 frame ID를 별도로 제시한다.
실시간 지도/전체 계획 궤적 및 보드 자원 overlay는 OPEN이다.

## 고장과 복구

- 제어 채널을 200번째 완료 물리 barrier 다음에 끊었다. 그 전에 119개 정상 적용
  구간을 확보했다. Host의 no-tick, latch 및 새 INIT 강제 검사가 PASS였다.
  종료 시 CARLA의 완료 영수증 200개 중 Host EV 정산은 199개였다.
  최종 미결제 1개에 가짜 ACK를 만들지 않았다. 단절 시 완료된 마지막 work의
  독립 정산과 원활한 전체 재가입은 OPEN이다.
- 카메라 pair 여섯 개를 차단한 시험에서 NX가 기존 scene 만료에 따라 보호를
  선택했다. 최초 보호 Actual 뒤 200ms에 제동 압력 1MPa와 구동 토크 1Nm
  이하를 확인했고 최종 속도는 0m/s였다. 카메라가 다시 들어온 뒤에도 정상
  적용은 0건이었다. 복구 시험은 영상 연결에 상태 확인 메시지만 보내며 빠진
  프레임의 source·expiry를 갱신하지 않았다. 최초 시도에서 영상 TCP까지
  유휴 timeout으로 닫힌 기록도 보존했다.
- F01 seed 29의 GRU timeout 시험에서 NX Supervisor가 Classical을 골랐고,
  첫 fallback Actual은 약 8.0ms simulation 시간 후 적용됐다. 이후 유효
  Learned 결과 3회 확인 뒤 Learned 경로에 복귀했다. 보호·예상치 않은 정차
  0건, 1300/1300 정산, 기존 차량 동역학·계획 재생 기준 PASS였다.
- 종료된 시험의 이전 run ID를 실제 Host–NX 제어 채널의 새 연결에 재전송했다.
  NX는 native 프로세스를 실행하기 전에 거부했다. 새 런처로 시작한 seed 29는
  기존 INIT 경로에서 새 차량 세션을 성립시켰다.
- 최초 연결 실패 두 가지는 CARLA 스트리밍 포트 중복과 cold GPU 추론 중
  quiescent plant socket 3초 만료였다. 터널 포트를 분리하고, 짧은 plant
  프레임을 한 write로 보내고, 실제 수락 전에 NX CUDA를 warmup했다.
  이후 Host plant의 독립 유휴 대기 상한은 5초다. 기존 source/scene 및
  ECU 스케줄 기한은 그대로 적용했다. 실패 기록은 보존했다.

## 종료 판정

| 기준 | 결과 |
|---|---|
| 1. ARM64 vSomeIP·SocketCAN | PASS, NX 독립 프로세스·커널 시험 |
| 2. 실제 분산 구성 | OPEN, Host plant–NX 인지·8-role 제어는 실행했고 inline vSomeIP·SocketCAN 전환이 남음 |
| 3. Host–NX 센서·제어·Actual | PASS, 실제 CARLA 왕복 및 독립 P05 proof 감사 |
| 4. RGB·Depth 무결성·시간 | PASS, 선언한 simulation-time 범위. Wall clock bridge 1ms 목표는 FAIL |
| 5. 실제 ARM64 인지·판단·제어 | PASS, CUDA profile과 ARM64 plans/Actual |
| 6. F01 | PASS, seed 11·29 |
| 7. F04 | PASS, seed 11·29 |
| 8. 단절·만료·재가입 및 보호 | OPEN, no-tick·latch·카메라 만료·GRU timeout·이전 run 거부 PASS, 마지막 work 독립 정산·통합 서비스 재가입 미완료 |
| 9. Host Live View | PASS, 실제 X11 RGB+NX boxes와 별도 상태 telemetry |
| 10. 기존 Host SIL·안전 회귀 | PASS, 관련 native 114건과 신규 framing 4건 |
| 11. 실제 지연·병목 | FAIL, 10Hz/인지/전송 wall 목표. 역할별 wall 단계 지연은 OPEN |

M12-3에서 같은 Reference로 단독 부하와 GUI on/off를 분리하고, NX 추론·
1GbE 전송·복원·plant 호출 지연을 각각 측정한다. 기능 경로에 실제 vSomeIP·
SocketCAN 전송을 연결하고 bypass 없이 기존 8-role INIT/P05 및 중단 뒤
미결제 work를 검증하는 작업은 남아 있다. M11 simulation-time 기능 판정은
유지한다. M10 wall-clock 정상 정차·인계·HV-off·Complete는 별도 OPEN이다.

## 실행과 보존

Host에서 기존 CARLA SDK·렌더러와 ORT 헤더를 사용해 독립 빌드 디렉터리에
`m7_wheel_shadow`, `m12_plant_owner`를 빌드한다. NX에는 `src` 소스 스냅샷을
공급하고 기존 M12-1 reference, ORT CPU·CUDA·OpenSSL·GTest 및 검증된 C2 라이브러리를
참조한다. [NX 의존성과 빌드](m12_2/build_nx.sh)

Host에서 `CARLA_ENGINE`, `CARLA_SOURCE`, `CARLA_PY`, `CARLA_FIXTURE`,
`DFINE_REFERENCE`, `HOST_LEARNED_MANIFEST`, `HOST_BUILD`, `HOST_CODEC`에
절대 경로를 지정한다. 기존 검증된 NVIDIA 라이브러리 경로가 필요한 Host에서는
렌더러 프로세스에만 해당 overlay를 적용한다. SSH alias는 로컬 설정을 사용한다.

```bash
deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$NEW_RUN" f01 11 "$CARLA_RPC_PORT"
"$CARLA_PY" deploy/m12_2/view.py "$NEW_RUN/trial" --telemetry "$NEW_RUN/telemetry.jsonl"
```

뷰어를 별도 터미널에서 실행하면 NX 검출과 같은 frame/시각/해시를 가진 원본 영상만
표시한다. GUI 없이도 동일 런처를 사용한다. CARLA RPC 포트의 +1/+2는 CARLA 전용,
+10/+11/+12는 실험 연결 전용이다. Ctrl+C 또는 오류 시 Host CARLA owner의 정리 루틴이
먼저 동작하고 런처가 자신이 만든 터널만 종료한다. 보드 주소·인증·대형 기록은 Git 밖에
유지한다.

서로 다른 실험 경로에서 `STRATADRIVE_M12_CUT_AFTER=200`은 control transport를
닫고 `STRATADRIVE_M12_DROP_CAMERA_FROM=55`는 영상 pair 여섯 개를 생략한다.
고장 결과는 `deploy/m12_2/audit_fault.py control-cut` 또는 `camera-loss`에
해당 run의 `trial` 경로를 넘겨 확인한다. 의도한 고장 자체를 정상 주행 성공으로
분류하지 않는다. NX와 Host의 Git 밖 시험 기록은
각각 `~/stratadrive/m12-2-60eeddcc`, `build/m12-2-host`에 보존한다.

```bash
export M12_AUDIT_HOST="$SSH_ALIAS" M12_AUDIT_ROOT="$NX_ROOT"
python3 tests/integration/carla/audit_m11_classical.py "$NEW_RUN/trial" \
  --output "$NEW_RUN/audit-arm64" --native-replay "$PWD/deploy/m12_2/replay_arm64.sh"
python3 tests/integration/carla/audit_m7_1r_work.py "$NEW_RUN/trial" \
  --output "$NEW_RUN/solver-audit.json" --mutation-index 250
```
