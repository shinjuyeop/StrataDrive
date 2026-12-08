# M12 원래 권한으로 다음 물리 구간을 공급할 수 있는 시간

기준은 `00b77dc9`다. Orin NX와 Host CARLA 사이의 실제 wire, Central·Zone·Leaf 기록, UE 물리 receipt를 같은 명령·Actual·물리 프레임으로 연결했다. **현재 계약으로 30초 정상 주행은 가능하다. 모든 10ms release에서 반복적으로 정상 적용할 수 있다는 보장은 확보하지 못했다.** 같은 실행물과 설정으로 새로 실행한 두 번 중 한 번은 정상 종료했고 한 번은 보호로 전환했다.

## 왜 정상 명령 사이에 빈 시간이 생기는가

Controller 원래 release를 `r`, 원래 패킷 전부의 가장 이른 배타적 만료를 `E`, UE staging의 Host 시각을 `t`라고 하자. 적용 가능하려면 해당 세대 clock 인증의 보수적 상한으로 `max(U(t)+12ms, U(t+12ms)) < E`여야 한다. 12ms는 물리 10ms와 reserve 2ms다. 여기에 별도로 원본 proof 관측 4ms 신선도, 세 Actual의 수용·인과관계, permission, release와 credit가 모두 필요하다. Host와 NX 시각을 상수 오프셋으로 빼지 않았다. [UE 원래 검사](../tools/carla/m7_nodrive/native_admission.hpp) · [clock 상한 계산](m12_2r/frame_authority.py)

상위 명령 한 개로 시작할 수 있는 가장 늦은 NX 시각은 정수 ns 기준 `r+18ms`다. 상위 명령 최대 만료가 `r+30ms+1ns`이기 때문이다. 다음 Controller release는 `r+20ms`다. **다음 명령이 생성되는 순간에 발행돼도 최소 2ms 동안 어느 상위 명령도 새로운 전체 물리 구간을 승인할 수 없다.** 다음 세 Leaf 명령이 새 상위 명령을 가리키는 첫 NX 발행까지 `L`이 걸리면 이 공백의 하한은 `2ms+L`이다. grant나 wheel이 먼저 만료되거나 Actual이 명령보다 오래됐거나 Host 도착이 늦으면 실제 공백은 더 길다. 이미 승인되어 실행 중인 물리 구간은 별도다.

물리는 10ms 격자에서만 새 권한을 요구한다. UE는 release에서 부적격이면 이전 물리 권한이 살아 있는 동안 재검사하고, 기존 cutoff는 `min(release+10ms, 이전 Host 권한 만료)`다. 따라서 공백이 있어도 정상 적용이 가능하고, 다음 release와 겹치는 위치가 달라지면 결과가 달라진다. 이전 성공 R2는 물리 release 1,432개가 이 보수적 NX 공백 안에 있었어도 30초 정속과 정상 종료에 성공했다. [UE 재검사와 보호](../tools/carla/m7_nodrive/M7NoDrivePort.cpp)

| 경로 | 실행 시각·주기 | 다음 단계가 요구하는 원본 |
|---|---|---|
| 물리 wheel·pose → NX Drive → Central | 실제 10ms 물리 취득. Host actuator 모델과 NX Steering·Brake·Drive body는 1ms | 물리 frame·취득시각·실제 값. wheel/HV 의존성 각각 30ms |
| Controller | 첫 실제 시작에서 20ms 주기. 곡선의 입력 시각은 wheel·pose 중 이른 값 | 원래 상위 명령은 release+30ms와 파생 입력 원래 만료 중 이른 값. 모델 입력 지원은 최대 60ms+1ns |
| BMS grant 경로 | Vehicle Management는 10ms 격자, BMS 외부 runnable은 20ms. 수신된 동일 원본 grant와 BMS 응답 확인 | lifecycle 원본, 확인된 power request, Zone health 및 Actuator Actual 30ms, BMS source 50ms와 dependency 70ms 등이 grant를 제한 |
| Allocation → Front → Rear | 배분 10ms. 준비된 grant 지원이 슬롯에서 18ms를 초과해야 함 | 배분은 상위·grant·입력의 최단 만료를 명령에 기록. Front의 두 송신 결과 성공 후에만 Rear drive 송신 |
| Leaf → Actual → NX Outputs | 실제 Leaf 명령 수용, 물리 샘플을 담은 Actual의 Zone 전달 및 Central 수신. 기본 Outputs heartbeat 0.5ms | 각 P05 Actual의 causal sequence와 원래 명령, Actual source ≥ 명령 source. 살아 있는 8역할 service/release와 7개 동일 credit 세대(원래 lease 60ms) |
| Host → UE | wire 수신·공유 전달, 실제 UE pump에서 ingress·preview·staging, 마지막 prephysics 검사 | 원래 실제 패킷과 bounded clock으로 검증. Host wire 시각은 UE에서 읽은 시각보다 앞설 수 있음 |

[Controller](../central/longitudinal/speed_request.cpp) · [grant 지원 상한](../central/vehicle_management/vehicle_management.cpp) · [배분의 실제 최단 만료](../central/control_allocation/control_allocation.cpp) · [Front 실패 시 Rear 송신 금지 회귀](../tests/unit/async_owner_test.cpp) · [NX 발행](../tests/integration/someip/carla_plant.cpp)

## 고정 프로파일 실측

이전 기본 위상은 변경 위상보다 NX 첫 배치 발행 여유 p05가 컸고, UE p05는 두 조건에서 겹쳤다. 기본 위상·기본 Outputs·deferred GPU readback·reference wheel/HV 30/30ms를 선택했다. 새 시험은 두 번으로 제한했다. 두 회차 모두 Town04_Opt 0.5m/s 곡선, 4,900 물리, 960×576 RGB·Depth 10Hz와 같은 NX D-FINE Nano 실행으로 490/490쌍을 확인했다. NX 실행물은 `0236b36a`, Host Plant는 `1b459d95`, 계측 UE는 `ad3a850c`이며 두 회차 모두 원래 UE 모듈 `099f1527`로 복구했다. [직전 위상 비교](m12-central-allocation-phase.md)

| 새 회차 | 연속 정상 / 목표 대역 s | 정상 프레임 | 첫 완전 배치 NX 여유 p05 ms | UE staging 여유 최소 / p05 ms | 상위 명령 간 NX 공백 하한 p95 / 최대 ms | 결과 |
|---|---:|---:|---:|---:|---:|---|
| A1 | 11.487 / 8.442 | 1,149 | 4.271 | 0.172 / 2.015 | 5.308 / 8.508 | 프레임 1439 보호 |
| A2 | 34.281 / 30.180 | 3,429 | 4.315 | 0.961 / 1.891 | 5.275 / 6.251 | 정상 종료 |

실패한 A1의 정상 적용 p05가 오히려 더 높았다. 이 분위수는 성공한 물리 적용만 집계하므로 보호 직전의 공급 공백을 함께 봐야 한다. 두 회차 모두 만료 정상 적용은 0이었다. 이전 기본 위상의 성공 auth-B2는 정상 3,430프레임·UE p05 2.164ms, 변경 위상의 성공 phase-R2는 3,428프레임·1.819ms였다. 설정이 다른 과거 회차는 새 반복 수에 포함하지 않았다.

### 같은 물리 프레임에서 소비한 예산

각 회차에서 UE staging 여유가 가장 작았던 정상 프레임이다. NX 열의 0은 해당 명령의 Controller release다. Host의 시각은 당시 clock 인증 범위 또는 상한으로 표시했다. 두 열은 개별 실측 궤적이며 서로 다른 프레임의 분위수를 더하지 않았다.

| 동일 후보의 사건 · ms | A1 frame 1171 / Outputs 16456 | A2 frame 2197 / Outputs 33520 |
|---|---:|---:|
| Controller 원래 입력 취득 / release / 실제 수용 기록 | −3.406 / 0 / 0.214 | −3.507 / 0 / 0.023 |
| 배분에 사용한 wheel 취득 / 첫 NX wire / Drive 첫 release | 6.376 / 13.296 / 13.440 | 6.466 / 7.821 / 7.960 |
| Central 보유 Drive Actual 수신 / grant 발행 / 배분 | 14.009 / 9.017 / 14.017 | 8.807 / 9.014 / 10.007 |
| Front dispatch / Zone 수신 / Steering·Brake Leaf 수용 | 14.024 / 14.373 / 14.514·14.610 | 10.016 / 10.554 / 10.653·10.657 |
| Rear dispatch / Zone 수신 / Drive Leaf 수용 | 14.811 / 15.132 / 15.254 | 11.201 / 11.657 / 11.785 |
| 적용된 세 Actual의 원래 source (Steering·Brake·Drive) | 14.217·14.217·15.215 | 10.086·10.086·11.084 |
| 같은 Actual 패킷의 Central SDK 수신 | 15.664·15.670·16.756 | 12.069·12.084·12.334 |
| 선택된 NX Outputs 발행 / Host wire의 NX 인증 범위 | 17.116 / [17.108, 17.664] | 14.869 / [14.907, 15.506] |
| UE staging 시각 상한 / 다음 구간 끝+reserve 상한 | 17.814 / 29.828 | 16.012 / 28.026 |
| 원래 최단 만료 / UE admission 여유 | 30.000 / 0.172 | 28.987 / 0.961 |
| staging→실제 적용 (Host 경과) | 0.043 | 0.055 |

A1의 상한은 원래 Controller 명령, A2의 상한은 확인된 power request가 제한한 grant였다. 같은 frame에서 Controller가 읽은 원천과 배분 때 보유한 wheel은 다를 수 있다. Actual source는 모델의 실제 샘플 시각이며 Leaf가 명령을 읽거나 Central SDK가 패킷을 받은 시각과 구분했다.

## 보호 직전 한 프레임의 공급 창

각 실패에서 이전 적용의 실제 Host 만료와 UE release로 cutoff를 계산했다. release 직전에 Host wire에 와 있던 마지막 Outputs부터 각 후속 Outputs가 다음 패킷으로 교체될 때까지의 시간을 조사했다. 각 패킷이 그 창에서 처음 쓰일 수 있는 시각에 **Host가 즉시 UE에 넘겼다고 가정**하고 원본 인과관계, service·credit·release, proof 신선도와 구간 여유를 검사했다. 이 값은 wire에서 볼 수 있는 기회다. 최종 합격 여부에는 UE가 실제로 검사한 후보와 시각을 사용했다.

| 최초 보호 프레임 | release→첫 UE pump ms | release→기존 cutoff ms | 창 안 정상 Outputs | 원본 관계가 맞는 후보 중 최대 구간 여유 ms | 시간·형태를 함께 충족한 후보 |
|---|---:|---:|---:|---:|---:|
| 이전 phase-K1 · 1957 | 6.885 | 4.135 | 8 | −1.093 | 0 |
| 이전 phase-K2 · 1101 | 0.459 | 4.110 | 8 | +0.037 | 1 |
| 이전 phase-K3 · 1167 | 0.002 | 5.073 | 9 | −0.652 | 0 |
| 이전 phase-R1 · 649 | 6.492 | 4.940 | 10 | −0.171 | 0 |
| 이전 phase-R3 · 1684 | 0.003 | 4.813 | 10 | −0.092 | 0 |
| 신규 A1 · 1439 | 5.401 | 5.193 | 10 | −0.749 | 0 |

- **신규 A1.** 후보 20977의 배분은 release 후 0.258ms, NX 발행은 release의 NX 시각 상한 대비 +2.180ms, Host 도착은 +2.929ms였다. 원래 권한으로 허용되는 마지막 시작은 NX 기준 약 +2.198ms였다. 이 배분은 wheel 1437로 5.994ms를 기다린 뒤 여전히 wheel 1437을 썼다. 그 대기만 없앴더라도 실제 첫 UE pump(+5.401ms)까지 이 후보를 유효하게 만들 수 없다. 새 root의 배분은 +4.47ms였다.
- **이전 K3.** 모든 Leaf가 새 명령을 가리키는 16443은 Host 도착부터 0.652ms 부족했다. 다음 배분에 사용된 wheel 1167은 보호가 적용된 바로 그 프레임에서 취득됐다. 그 물리를 승인하기 위해 같은 물리의 결과를 기다리는 것은 인과적으로 불가능하다.
- **이전 R3.** 25056~25058은 숫자로만 보면 여유가 양수였다. 25056에서는 Steering Actual의 실제 source가 배분보다 0.047ms, Brake·Drive는 1.046ms 앞섰다. 세 실제 샘플이 모두 명령 이후인 25059가 도착했을 때는 0.092ms 부족했다. 명령 번호가 같다는 이유로 원래 Actual을 새로 취득한 것으로 취급할 수 없다.
- **이전 K2.** 15047은 Host wire에서 0.037ms가 남은 유일한 후보였다. 실제 첫 preview는 수신 0.109ms 후 permission 구간 검사에서 거부됐다. 즉시 UE 검사가 가능한 것으로 계산한 경우와 실측 결과의 차이가 가장 작은 사례다.

여섯 실패 중 다섯은 마지막 창에 Host에서 이미 적격 후보가 없었다. 나머지 하나도 실제 preview 전에 여유가 소진됐다. 반대로 과거 성공과 신규 A2는 동일한 원래 계약으로 이 창을 연속해서 넘겼다. 따라서 관측된 정상 궤적의 실행 가능성, 매 release에서의 공급 보장, 30초 주행의 반복 인수는 각각 다른 결과다.

## 구현 판단과 시간 계약 제안

새로 반영한 구현은 같은 후보·세대·프레임에서 권한 예산을 검증하는 분석기다. 이번 측정은 실행 경로의 대기를 일괄 제거하는 근거를 주지 않았다. 두 Zone의 순서를 풀면 Front 송신 실패 후에도 Rear가 구동 명령을 받을 수 있다. 실제 Actual보다 먼저 적용하거나 이전 proof를 재사용하면 원래 인과관계와 독립 보호가 달라진다. 10ms 이하 wheel을 기다리는 정책에는 A1처럼 실제로 소득 없는 대기가 있었으나, 해당 후보가 실제 pump에 도착했을 때의 음수 여유까지 해소하지 못한다. 기존 데이터로 더 일찍 발행한 이전 후보는 오히려 원래 wheel 만료가 당겨져 실패한 이력도 있다. 이 근거로 실행 프로파일과 원래 시간 계약을 유지했다.

**별도 설계 제안.** 모든 위상에서 새 구간을 시작할 수 있어야 한다면, 바꿀 후보는 먼저 Controller의 생성 주기다. 원래 30ms 상한에서 물리·reserve 12ms를 뺀 18ms 안에 **다음 생성 주기 + 새 root로부터 최초 물리적으로 유효한 세 Actual·Host/UE staging까지의 최악 지연 및 clock 비용**이 들어와야 한다. 현재 20ms 주기는 이 필요조건을 단독으로 초과한다. 10ms 생성이라면 해당 경로에 최대 8ms가 남지만 grant·wheel의 더 이른 만료와 proof 신선도는 그대로 적용된다. 10ms로 바꾸려면 PI의 이산 적분·곡률 갱신, 입력당 중복 계산, 두 Zone의 parent 교체·ack 순서, CPU·버스의 최악 부하, 기존 watchdog을 다시 검증해야 한다. 이번 실행에서 이 변경이나 expiry 연장은 적용하지 않았다.

요구가 실제 10ms 격자에서의 반복 주행이라면 주기 변경은 필수가 아니다. 그 경우에는 매 물리 release부터 기존 권한 cutoff까지 실제 새 후보가 하나 이상 도착·검사될 수 있도록 공급 마감과 UE 실행 기회를 함께 명세해야 한다. 이번 측정은 그 최악 시간을 보증하지 않는다. 새 성공 1/2를 반복 인수나 장시간 주행의 증거로 사용하지 않는다.

## 원본과 재현

Host 원본 루트는 `/e/stratadrive-m12-4`다. 신규 회차는 `m124-hs-curve-budget-a1`과 `m124-hs-curve-budget-a2`이며, 같은 프로파일로 재현하려면 기존 `central-f741d2f0/trial-sealed`에 새 회차 이름과 `0 grid`를 주고 `STRATADRIVE_M12_WHEEL_PHASE=0`을 지정한다. 프레임별 전체 시간축은 `budget-00b77dc9/verified/*-selected.jsonl`에 보존했다. 아래 명령은 원본을 읽어 새 디렉터리에 시간축을 만든다. 합격 프레임 수와 staging 여유의 최소·p05·p50·p95·최대가 기존 독립 명령 공급 분석과 아홉 회차 모두 일치했다. 공백 계산 경계 회귀 3개와 bounded clock 회귀 8개를 통과했고, 다른 회차의 배분 슬롯을 입력하면 원본 대조에서 거부됐다. [회차별 원본 해시·최단 여유 프레임·보호 창 패킷](m12-end-to-end-budget.json) · [시간축 분석기](m12_2r/end_to_end_budget.py)

```bash
run=/e/stratadrive-m12-4/m124-hs-curve-budget-a1
out=$(mktemp -d)
python3 deploy/m12_2r/allocation_phase.py "$run" "$out/slots.jsonl" > "$out/phase.json"
python3 deploy/m12_2r/end_to_end_budget.py "$run" "$out/slots.jsonl" "$out/selected.jsonl" > "$out/budget.json"
python3 deploy/m12_2r/command_supply.py "$run" "$out/gates.jsonl" > "$out/supply.json"
```

후속 시험에서 별도의 저속 100Hz Controller로 원래 입력·만료와 물리 예산을 유지한 상태의 공급 공백 및 반복성을 측정했다. [50Hz와 100Hz 실장 비교](m12-controller-100hz.md)
