# 저속 CARLA Controller 50Hz와 100Hz 비교

**50Hz를 기본값으로 유지하고 100Hz는 운영 후보로 남긴다.** 100Hz는 상위 명령의 공급 공백을 줄였고 비영상 두 회차 모두 30초 정속을 달성했다. 카메라·AI에서는 30초 정속이 0/2회였다. 같은 조건의 50Hz는 전체 3회 중 1회, 정상 진입한 2회 중 1회 달성했다. 독립 보호는 양쪽 모두 성립했으나 반복 주행과 종단 여유가 함께 개선되지 않아 최종 직선·곡선 각 3/3 인수를 진행하지 않았다.

## 구현과 시간 예산

기준 커밋은 `5f22558d`다. CARLA의 기본 50Hz와 별도로, 저속 경로 시험에서 `STRATADRIVE_M12_CONTROLLER_HZ=100`으로 선택하는 후보를 구현했다. Controller만 10ms 고정 release를 사용한다. 종방향 CARLA PI의 연속 이득은 Kp 1.4, Ki 0.08이다. 목표 속도 변화율·적분·가속도 slew를 선택 주기로 계산한다. 가속도 변화 한도는 2m/s³이므로 100Hz에서 한 번에 최대 0.02m/s²다. Pure Pursuit은 새 pose에서 경로 진행도와 곡률을 갱신하고 1rad/s 조향 slew를 한 슬롯당 0.01rad로 적용한다. [SpeedPI](../central/longitudinal/speed_pi.cpp) · [Pure Pursuit](../central/lateral/pure_pursuit.cpp)

Controller는 현재 DriveReceiver의 wheel 및 원래 물리 frame·source를 가진 pose, 같은 epoch에서 살아 있는 grant를 사용한다. 이미 처리한 유효 wheel 또는 pose가 다시 보이면 해당 슬롯의 PI·조향 상태를 유지한다. 이때 새 parent와 새 expiry가 생기지 않는다. 다음 두 입력이 각자 전진했을 때만 한 슬롯분을 계산한다. 곡선 root의 입력 시각은 두 취득 시각 중 이른 값이다. 지연·누락으로 10ms 슬롯 전체를 놓치면 기존 fault 경로로 간다. Central에는 다음 예정 release를 전달한다. Allocation의 10ms 격자·grant 대기, 원래 Front 송신의 ACK를 받은 뒤 Rear로 보내는 순서, 이전 배치가 끝나기 전 새 parent의 교체를 보류하는 규칙을 그대로 쓴다. [Runtime](../tests/integration/someip/front_adapter.cpp) · [Central 배분과 ACK](../central/coordinator/async_coordinator_port.cpp)

원래 parent의 마지막 승인 시작은 최대 `release + 18ms`다. 상위 명령 30ms에서 물리 10ms와 reserve 2ms를 뺀 값이다. 50Hz에서는 다음 생성까지 이미 2ms 공백이 있다. 100Hz에서는 두 슬롯 모두 새 입력을 얻은 경우 최대 8ms를 새 parent의 Zone 송신·세 Leaf의 Actual·NX/Host 전달·UE 승인에 쓸 수 있다. 한 슬롯을 보류했거나 wheel·grant가 먼저 만료되면 이 예산은 줄어든다. 4ms proof 신선도와 독립 보호도 따로 적용된다. [기준 시간 예산](m12-end-to-end-budget.md)

## 시험 조건과 측정법

Host–Orin NX–CARLA에서 Town04_Opt 곡선 0.5m/s, 4,900 물리 구간, 30초 정속을 목표로 비영상과 카메라·AI shadow를 각각 비교했다. 비영상은 NullRHI, 영상은 RGB·depth 960×576@10Hz, deferred GPU readback, 동일한 D-FINE Nano 수신기를 사용했다. 기본 위상, 조기 Outputs 비활성, 320 solver, wheel/HV 30/30ms, 동일한 bounded clock·watchdog과 독립 보호를 적용했다. Planner 주기는 50ms(20Hz)이며 이 시험에서 AI는 shadow로 동작한다.

- **공급 공백**은 앞 parent의 마지막 승인 시작에서 세 명령 모두 다음 parent 또는 이후 parent를 담은 첫 NX Outputs까지의 양수 차이다. 겹치면 0으로 센다. held 슬롯에 걸친 전이도 포함한다. grant·Actual·Host 전달을 더하면 실제 공백은 더 길 수 있다.
- **NX 발행 여유**는 첫 시퀀스 일치 배치의 최단 원래 expiry에서 NX wire 발행·12ms를 뺀 값이다. **UE admission 여유**는 실제 선택된 물리 프레임의 보수적 clock 상한과 같은 원래 expiry를 사용한 staging 여유다. 실패 후보는 같은 물리 프레임·후보 번호·expiry로 별도 대조한다.
- **Actual 처리량**은 각 Controller 배분에서 세 Leaf가 수용한 명령, Front→Rear ACK 순서, 세 Actual 모두 원래 명령 이후에 취득되고 causal sequence가 일치한 첫 wire 배치를 센다. 목표 속도 유지 구간, NormalStop까지의 정상 물리 구간, 보호 전환을 구분한다.

[명령 공급 감사](m12_2r/command_supply.py) · [원본과 물리 구간 대조](m12_2r/end_to_end_budget.py) · [Controller release 대조](m12_2r/controller_releases.py)

## 회차별 실측

각 행은 독립 실행이다. p05·p95는 그 회차에서 계산했으며, 정상 시간은 첫 정상 적용부터 마지막 연속 정상 물리 구간의 끝까지다.

| 조건·회차 | Hz | 정상 / 정속 (s) | 공동 판정 | 공백 발생 / 관측 전이 | NX 첫 배치 p05 (ms) | UE staging 최소 / p05 (ms) | Controller→UE 상한 p95 (ms) |
|---|---:|---:|:---:|---:|---:|---:|---:|
| 비영상 A | 100 | 34.29 / 30.17 | 통과 | 1 / 3,302 | 6.168 | 1.932 / 2.952 | 6.254 |
| 비영상 A | 50 | 34.28 / 30.17 | 통과 | 1,651 / 1,651 | 5.203 | 1.717 / 1.865 | 16.123 |
| 카메라·AI A | 50 | 5.50 / 2.45 | 실패 | 275 / 275 | 4.555 | 2.092 / 2.216 | 15.770 |
| 카메라·AI A | 100 | 23.21 / 20.14 | 실패 | 117 / 2,206 | 4.169 | 0.638 / 2.346 | 6.640 |
| 비영상 B | 50 | 34.28 / 30.18 | 통과 | 1,651 / 1,651 | 5.433 | 2.044 / 2.205 | 15.782 |
| 비영상 B | 100 | 34.30 / 30.18 | 실패 | 0 / 3,303 | 5.680 | 2.445 / 2.991 | 5.880 |
| 카메라·AI B | 100 | 8.01 / 4.92 | 실패 | 68 / 734 | 3.931 | 1.446 / 1.913 | 16.073 |
| 카메라·AI B | 50 | 0 / — | 진입 전 실패 | — | — | — | — |
| 카메라·AI C | 50 | 34.29 / 30.17 | 통과 | 1,651 / 1,651 | 4.674 | 1.123 / 2.660 | 15.326 |

## Central과 Zone·Leaf의 처리량

발행률은 첫 parent부터 마지막 parent까지 원래 release로 계산했다. ACK는 같은 epoch·token·원래 source와 expiry로 대조했다. Actual은 원래 명령 이후 취득된 세 샘플이 모두 NX wire에 실린 배치 수다. 집계 구간은 Controller가 만든 root이며 NormalStop은 제외한다.

| 회차 | 실발행 Hz / held | 발행 parent / 배분 사용 parent | 배분 | Front / Rear 명령 ACK | 실제 세 Actual 배치 | Controller→배분 p95 (ms) | 배분→세 Actual NX p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| n100a | 99.97 / 1 | 3,303 / 3,303 | 3,304 | 3,304 / 3,304 | 3,304 | 0.306 | 2.916 |
| n50a | 50.00 / 0 | 1,652 / 1,652 | 3,303 | 3,303 / 3,303 | 3,303 | 10.197 | 3.188 |
| c50a | 50.00 / 0 | 277 / 276 | 552 | 552 / 552 | 552 | 10.184 | 3.549 |
| c100a | 94.97 / 117 | 2,208 / 2,208 | 2,325 | 2,324 / 2,324 | 2,324 | 10.083 | 3.815 |
| n50b | 50.00 / 0 | 1,652 / 1,652 | 3,303 | 3,303 / 3,303 | 3,303 | 9.798 | 3.024 |
| n100b | 100.00 / 0 | 3,304 / 3,304 | 3,304 | 3,304 / 3,304 | 3,304 | 0.221 | 3.172 |
| c100b | 91.53 / 69 | 736 / 736 | 804 | 804 / 804 | 803 | 10.423 | 3.466 |
| c50c | 50.00 / 0 | 1,652 / 1,652 | 3,303 | 3,303 / 3,303 | 3,303 | 9.408 | 3.487 |

카메라에서 50Hz의 양수 공백은 관측 전이 1,926/1,926건, 100Hz는 185/2,940건(6.29%)이었다. 반면 NX 첫 배치 여유 p05는 50Hz 4.555·4.674ms, 100Hz 4.169·3.931ms였다. UE staging 여유 p05도 회차별 범위가 겹쳤다. 물리 입력에서 UE staging까지의 상한 p95와 원래 grant·wheel·명령을 포함한 프레임별 최단 만료는 비교 데이터에서 확인할 수 있다. 8개 정상 진입 회차 모두 만료 정상 적용은 0건이었다. 카메라 세션 5회 모두 490/490쌍이 원래 물리 프레임과 일치했다.

100Hz의 실발행은 비영상에서 약 100Hz였으나, 카메라에서는 94.97Hz와 91.53Hz였다. 중복 입력으로 각각 117·69슬롯을 보류했다. 모든 비교 회차에서 Front ACK 전 Rear 송신이나, 현재 parent와 불일치한 명령의 Zone 수용은 0건이었다. 카메라 100Hz B는 804배치 모두 양쪽 ACK를 받았지만 세 Actual이 함께 확인된 배치는 803개였다. 따라서 ACK를 물리 피드백 공급으로 간주하면 보호 경계의 마지막 한 배치를 과대 계상한다.

## 보호 직전의 원래 입력과 후보

- **카메라 100Hz A, 물리 프레임 2625.** Controller가 이미 사용한 wheel·pose로 한 슬롯을 보류했다. 후보 40739는 Host wire에서 0.557ms가 남았지만 Steering·Brake·Drive Actual이 모두 배분보다 0.964ms 앞서 UE preview에서 거부됐다. 후보 40740은 세 Actual이 배분보다 3.031ms 늦고 Host 도착 여유가 0.036ms였다. 같은 expiry·같은 프레임으로 ingress에서 0.015ms, preview에서 0.011ms가 남았다. 도착 0.077ms 후 실제 staging 재검사에서는 −0.041ms가 되어 보호로 전환했다. 이후 Front가 거절한 마지막 parent와 명령의 ACK는 정상 공급 중 손실로 집계할 수 없다. Front 거절 뒤 해당 Rear 명령 송신도 없었다.
- **카메라 100Hz B, NX에서 먼저 보호.** Drive가 보유한 frame 1082의 wheel/HV 취득 후 경과 시간은 17.680ms였지만 HV의 원래 의존성은 30.175ms였다. 30ms 계약으로 Drive가 fault 5를 기록했고 Host의 첫 경계는 `NX_authority`였다. 직전 배분의 Front와 Rear ACK는 모두 수용됐다. Controller release를 앞당겨도 실제 HV 의존성 시각은 전진하지 않는다.
- **비영상 100Hz B.** 정상 구간 3,431개, 정속 30.180초, NormalStop 1.887초를 기록했다. 마지막 정상 프레임은 4181이었다. 정지 상태 173프레임 후 frame 4355에서 보호로 전환했고 Front native watchdog에는 deadline 초과가 기록됐다. 공동 판정은 실패다. 이 회차는 정상 Controller 후보의 공급 공백으로 분류할 수 없다.
- **카메라 50Hz A.** Frame 846에서 cutoff 전 Host에 있었던 10890~10898은 처음 검사할 수 있는 순간에도 원래 명령의 12ms 여유가 모두 음수였다. **카메라 50Hz B**는 Controller parent를 발행하기 전에 NX 보호가 선택됐다. 원본 물리 receipt는 정상 0개·보호 4,878개이고, 세션의 `central.runtime.json` 미수집으로 기존 통합 감사도 불완전하다. 이 회차는 전체 시도 수에 포함하고 지연·여유는 결측으로 표시했다. 동일 설정 50Hz C를 한 번 추가했고 정상 3,430프레임과 정속 30.170초, 공동 판정 통과를 확인했다.

## Wheel-loss와 독립 보호

직선에서 원래 wheel 공급을 끊은 고장 주입은 50Hz와 100Hz 각 1회다. 두 회차 모두 물리 제동·정지 유지, 보호 latch, 접촉기 개방, HV-off, 일치하는 EndAck를 확인했다. 다음 시간은 각 회차의 원래 주입 시각부터의 경과 시간이다.

| Hz | 감지 (ms) | 토크 0 (ms) | 정지 (ms) | 정지 거리 (m) |
|---:|---:|---:|---:|---:|
| 50 | 23.800 | 23.955 | 639.237 | 0.02801 |
| 100 | 23.261 | 23.849 | 638.260 | 0.02811 |

주입 각 1회로 확인한 범위는 기존 보호 성립과 물리 응답이다. 1ms 미만 시간 차이만으로 보호 성능 향상을 입증할 수 없다.

## 회귀

Component 선행 시험 51/51, 전체 native 1,725/1,725, 별도 M4 17/17, wire 4/4, bounded clock 8/8, 공백 경계 4/4, WAL 장애·복구 6/6을 통과했다. 비영상과 영상 모두 같은 NX·Host·UE 실행물을 사용했다. 마지막 모듈 복원 후 설치 파일 SHA-256도 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`와 일치했다.

## 재현과 원본

후속 [정상 Drive HV 원천 대조](m12-normal-hv-source.md)는 동일 실행물로 카메라·AI 곡선을 두 차례 더 실행하고, 기존 5회 영상 원본과 함께 Drive와 회로 센서의 취득 시각 및 최초 거부 경계를 비교했다.

원본 루트는 `/e/stratadrive-m12-4`다. 정상 시험 원본은 `m124-hs-curve-hz-<회차>`, wheel-loss 원본은 `m124-hs-hvoff-straight-hz-wheel-{50,100}`에 있다. 각 회차의 환경, Host·NX 실행물 해시, UE 설치·복원 해시를 함께 보관했다. 실행 시 사용한 wrapper와 Component·전체 회귀·원본 조인 로그는 `controller-5f22558d`에 있다. 새 라벨과 전용 출력 디렉터리를 사용한다. 영상 시험은 같은 디렉터리의 campaign에 기록한 수신기를 시작하고 준비 신호를 확인한 뒤 실행한다. 회차별 원본 해시·두 Zone ACK·Leaf·보호 창 원자료는 [비교 데이터](m12-controller-100hz.json)에 있다.

```bash
run=/e/stratadrive-m12-4/m124-hs-curve-hz-c100a
out=$(mktemp -d)
python3 deploy/m12_2r/allocation_phase.py "$run" "$out/slots.jsonl" > "$out/phase.json"
python3 deploy/m12_2r/end_to_end_budget.py "$run" "$out/slots.jsonl" "$out/selected.jsonl" > "$out/budget.json"
python3 deploy/m12_2r/command_supply.py "$run" "$out/gates.jsonl" > "$out/supply.json"
```
