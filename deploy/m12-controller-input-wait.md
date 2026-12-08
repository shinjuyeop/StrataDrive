# 100Hz Controller의 wheel·pose 수신 시점 대조

기준은 `6708e053`의 Host–Orin NX–CARLA 실행이다. 다음 UE 물리 프레임이 사용할 수 있도록, 이미 취득됐지만 아직 Central에 전달되지 않은 wheel·pose를 같은 Controller 슬롯에서 다시 확인하는 후보를 구현했다. [앞선 Drive HV 원천 검증](m12-normal-hv-source.md)

**판정.** 재확인 후보는 대기한 65슬롯 중 63슬롯에서 원래 release의 명령을 생성했다. 상위 명령 사이 양수 공백은 대조의 120/3,602건(3.33%)에서 후보의 1/1,465건(0.07%)으로 줄었다. 30초 정속과 정상 종료는 대조 1/2회, 후보 0/2회였다. 재확인은 기본값이 꺼진 비교 옵션으로 둔다. [실측과 원본 해시](m12-controller-input-wait.json)

## 원본에서 확인한 순서

기존 S2 프레임 468의 직전 Controller 슬롯을 0ms로 놓으면, wheel·pose 467은 **−0.169ms**에 취득됐고 직전의 466을 보유한 Controller는 **+0.200ms**에 슬롯을 보류했다. 467 wheel의 실제 Central 수신은 **+3.797ms**였고, 당시 배분은 10ms 전의 상위 명령을 사용했다. Controller는 467 pose와 wheel을 다음 슬롯 **+10.022ms**에야 사용했다. 당시 실제 배분에서 기존 root expiry (이 슬롯 기준 +20ms)가 한계였다. 같은 원래 grant가 유지되면 root를 제때 바꿔도 원래 권한의 만료 차이는 grant가 제한하는 **최대 0.889ms**다. 이는 기록된 grant로 계산한 상한이며 새로운 root를 전달하고 배분하는 비용은 포함하지 않는다. [S2 원본과 후보](m12-normal-hv-source.json)

## 실행 방식

기존 100Hz 후보에서 `STRATADRIVE_M12_CONTROLLER_INPUT_WAIT=1`을 지정하면 첫 상위 명령 생성 이후, 다음 예정 release에서 중복·엇갈린 wheel·pose가 보이는 슬롯을 최대 4ms 동안 기존 Central 실행에서 다시 확인한다. 4ms는 S2에서 관측한 3.797ms를 포괄하도록 선택한 비교값이다. 같은 원래 취득 시각을 가진 새 입력이 예정 release까지 실제로 취득되고 재확인 창 안에 Central에서 준비됐을 때 기존 PI·Pure Pursuit를 한 번 실행한다. 시간이 지나면 기존 Controller 상태를 보류한다. 시점이 어긋난 입력은 다음 슬롯의 신원 검사 대상이 될 수 있다.

새 명령은 원래 10ms release와 원래 입력의 시각으로 유효기간을 계산한다. 그동안 루프의 배분, grant 수신, watchdog은 계속 수행한다. 50Hz Reference, 100Hz 기본 동작, 독립 보호, 10ms 물리와 2ms reserve, 기존 30/30ms와 4ms proof 신선도 검사를 유지한다. [재확인 조건](../central/coordinator/command_renewal.hpp) · [Controller 실행](../tests/integration/someip/front_adapter.cpp)

## 실측 방법

같은 ARM64 실행물에서 끔 → 켬 → 켬 → 끔 순으로 실행했다. Town04_Opt 0.5m/s 곡선, RGB·Depth 960×576@10Hz와 NX D-FINE Nano shadow, deferred GPU readback, 기본 배분 위상, 조기 Outputs 끔, 4,900 물리 구간과 320 solver를 사용했다.

Central 수신부터의 시간은 배분 준비 검사에서 사용된 원래 wheel을 담은 Drive Actual의 수신 시각에서 잰다. 첫 완전 배치는 같은 배분의 명령 번호를 가진 세 Actual이 모두 배분 이후 취득된 첫 발행이다. Host 상한은 이 발행의 정확한 수신을 기존 bounded clock으로 환산한다. UE staging은 실제 승인된 배치의 시각이고, 최초 보호 프레임의 거부 후보도 같은 원래 패킷과 만료로 대조한다. [분석기](m12_2r/end_to_end_budget.py)

| 회차 | 재확인 후 생성 / 대기 | 공급 공백 / 전이 | 정상 / 정속 (s) | NX 발행 / UE staging 여유 p05 (ms) | 공동 판정 |
|---|---:|---:|---:|---:|---|
| C01 | — | 12 / 406 | 4.165 / 1.081 | 4.415 / 2.804 | 실패 |
| R01 | 49 / 50 | 1 / 923 | 9.225 / 6.170 | 5.064 / 2.850 | 실패 |
| R02 | 14 / 15 | 0 / 542 | 5.427 / 2.373 | 4.983 / 2.844 | 실패 |
| C02 | — | 108 / 3,196 | 34.311 / 30.170 | 4.529 / 2.681 | 통과 |

| 회차 | Central wheel 수신 → 배분 p95 (ms) | → NX 첫 세 Actual 발행 | → Host 수신 상한 | → 선택된 UE staging 상한 |
|---|---:|---:|---:|---:|
| C01 | 1.814 | 4.844 | 5.540 | 7.503 |
| R01 | 1.453 | 4.736 | 5.269 | 7.386 |
| R02 | 2.029 | 4.873 | 5.516 | 7.688 |
| C02 | 2.013 | 4.902 | 5.510 | 7.604 |

전체 4회에서 만료 명령의 정상 적용은 0건이었다. 100Hz 재확인으로 NX 발행 여유의 p05가 두 회차 모두 늘었다. Central wheel 수신부터 UE staging까지의 p95는 대조 범위 양쪽에 걸쳤고, 첫 보호 프레임의 음수 여유는 남았다. 각 분위수는 회차별 표본으로 산출했다. 정상 적용 시간과 표본 수가 달라 집단 최악 지연이나 장시간 주행을 이 수치로 보증할 수 없다.

### 후보의 최초 거부

- R01의 새 wheel 1214는 해당 다음 Controller release 뒤 0.659ms에 취득됐다. 배분은 이전 슬롯의 root와 wheel 1214를 사용했다. 세 Actual을 처음 담은 후보 17136은 배분 후 2.960ms에 발행됐고 NX에서 이미 0.347ms, Host에서 1.182ms 부족했다. 첫 UE 검사는 예정 시각보다 2.632ms 늦었으며 보호는 UE에서 먼저 선택됐다.
- R02는 정상 명령의 상위 root 간 공급 공백이 542개 전이에서 0건이었지만, frame 838의 원래 HV dependency가 30.119ms에 도달해 Drive가 먼저 거부했다. 다음 frame 839는 이 거부보다 3.493~4.174ms 먼저 물리 취득을 완료했다. 그 뒤 Host 읽기까지 2.339ms, EV 정산 0.197ms가 걸렸다. 같은 Actual(6510)은 Drive 거부보다 0.912~1.598ms 앞서 Host wire에 기록됐고, NX wire에는 거부 이후 0.670ms에 도착했다. 도착한 값의 원래 HV dependency는 앞선 거부 시각 기준 16.921ms였다. 이 프레임은 이미 끝난 물리 결과를 NX Drive에 전달하는 경로에 개선 여지가 있음을 보여 준다. 1.582~2.269ms의 양단 wire 차이는 전송 전후의 실행 대기와 기존 clock 오차를 포함한다.

후속 시험에서 frame 839의 Host 읽기 전 시간을 UE 게시까지와 게시 이후로 나눠 검증했다. [receipt 게시와 NX 전달 실측](m12-receipt-publication.md)

## 보호와 재현

후보를 켠 별도 0.5m/s 직선 회차에서 실제 속도 0.1765m/s일 때 wheel 입력을 끊었다. 주입 후 **23.042ms에 검출**, 23.904ms에 토크 0, 638.434ms에 정지했고 정지 거리는 0.02811m였다. 정지 유지, 접촉기 개방, NX HV-off 및 물리 정산과 일치하는 EndAck를 확인했다. 물리·전원 보호 판정은 통과했다. NX의 정상 주행용 검사는 예정된 보호 전환을 포함해 종료 코드 1을 기록했다. 이 단계의 고장 주입은 1회다. [기존 비교 기준](m12-controller-100hz.md#wheel-loss와-독립-보호)

관련 native 회귀 80/80과 bounded clock 8/8, 공급 공백 경계 4/4를 통과했다. 곡선 네 회차에서 4,900개 물리 receipt, 490/490 카메라·AI shadow를 대조했다. 다섯 번 모두 시험 종료 뒤 원래 UE 모듈을 복원했고 SHA-256을 검증했다. 실제 시험에 사용한 실행물·원본 해시는 비교 JSON에 기록했다.

```bash
base=/e/stratadrive-m12-4
run="$base/m124-hs-curve-wheel-r02"
out=$(mktemp -d)
python3 deploy/m12_2r/allocation_phase.py "$run" "$out/slots.jsonl" > "$out/phase.json"
python3 deploy/m12_2r/end_to_end_budget.py "$run" "$out/slots.jsonl" "$out/selected.jsonl" > "$out/budget.json"
python3 deploy/m12_2r/command_supply.py "$run" "$out/gates.jsonl" > "$out/supply.json"
python3 deploy/m12_2r/audit_normal_hv.py "$run"
python3 deploy/m12_2r/audit_fault.py "$base/m124-hs-hvoff-straight-wheel-r-loss"
```

현장 wrapper와 전체 감사 출력은 원본 루트의 `wheel-release-6708e053`에 있다.
