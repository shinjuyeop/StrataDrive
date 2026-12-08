# M12 Central의 Controller·wheel·배분 위상

2026-12-08. 기준은 `f741d2f0`이다. NX의 50Hz Controller가 실제로 낸 상위 명령, BMS grant의 발행·수신, 10ms 배분 슬롯, 물리 wheel의 취득·전달을 대조했다. 주행은 Town04_Opt 0.5m/s 곡선, 4,900 물리 프레임, RGB·Depth 960×576 10Hz 및 NX D-FINE Nano 640 동시 실행이다. 이번 캠페인의 모든 곡선에서 `STRATADRIVE_M12_EAGER_OUTPUTS=0`을 사용했다. [직전 명령 공급 실측](m12-command-supply.md)

**판정.** 동일한 최종 실행물의 각 3회에서 생성→배분 p95의 중앙값은 10.401ms에서 8.812ms로 줄었다. NX 첫 발행 여유 p05의 중앙값은 4.472ms에서 2.763ms로 감소했고, UE admission 여유의 일관된 개선은 확인되지 않았다. 0.5m/s에서 30초 정속과 정상 종료는 대조 0/3회, 변경 1/3회였다. 위상 변경은 명시적 선택 옵션으로 유지한다.

## 기존 대기 4.798ms와 6.015ms

두 배분은 같은 Controller 명령을 사용하는 두 번째 10ms 슬롯이었다. 표의 시각은 각 상위 명령의 원래 release를 0으로 한 NX 단조시계 ms다. wheel 취득 시각은 기존 bounded clock이 실제 물리 원천 시각에서 계산한 NX 값이다. grant 수신 확인은 같은 grant가 Central의 수신 검사를 통과한 것이 처음 나타난 준비 사유 5의 시각이다.

| 원래 사건 | auth-b1 · Outputs 16156 | auth-e3 · Outputs 11467 |
|---|---:|---:|
| Controller 명령을 Central이 수용한 직후 | +0.231 | +0.183 |
| 두 번째 배분 슬롯 도래 | +7.984 | +7.965 |
| 새 grant 발행 기록 | +8.995 | +8.977 |
| 같은 grant 확인, wheel 대기 진입 | +9.995 | +9.981 |
| 이때 마지막 Outputs의 wheel 나이 | 13.592 | 13.410 |
| 다음 wheel의 실제 취득 시각 | +9.930 | +11.716 |
| 이 wheel을 담은 첫 NX wire 수신 | +13.819 | +14.955 |
| Rear Drive가 이 wheel을 보유한 첫 release | +14.070 | +15.114 |
| Central이 배분한 시각 | +14.795 | +15.998 |
| 이전 명령 만료 / 보유 wheel의 최대 만료 / 실제 새 명령 만료 | +20.763 / +26.403 / +30.000 | +20.827 / +26.571 / +30.000 |

첫 사례에서는 새 wheel이 이미 취득됐지만 NX까지 오는 중이었다. 두 번째에서는 grant를 확인할 때 다음 wheel이 아직 취득되지 않았다. 두 경우 모두 직전 wheel은 30ms 안에 있었고 이전 명령보다 오래 쓸 수 있었다. 그러나 그 wheel로 바로 배분하면 새 명령은 각각 최소 3.597ms, 3.429ms 일찍 만료된다. 물리가 다음 후보를 검사하는 시각까지 보장하려면 그 차이를 따져야 한다.

NX fixture에서 실제로 작동한 것은 `require_remote_wheel_headroom`의 ‘wheel 나이 10ms 이하’ 조건이다. 별도 Host functional rig의 `enable_wheel_renewal_wait`는 이전 명령의 원래 만료까지 연장할 수 없는 wheel을 기다리는 정책이다. 두 정책은 준비 사유 5를 공유하지만 NX는 후자를 켜지 않았다. [NX fixture](../tests/integration/someip/front_adapter.cpp) · [Central 준비 판정](../central/coordinator/async_coordinator_port.cpp)

## 수정 과정

첫 후보 C1은 보유 wheel이 슬롯 시작 후 18ms의 지원 예산을 덮고 이전 명령보다 오래가면 바로 배분했다. 두 번째 배분의 지연은 p95 9.586ms였지만 프레임 389·후보 3252는 preview에서 1.360ms 부족했다. 배분된 명령은 상위 release 후 26.063ms에 만료됐다. 현재 wheel이 유효하다는 사실과 다음 물리 release까지 사용 가능한 권한이 남는다는 조건을 따로 검증해야 했다. C1의 실패와 대조 B2를 보존했다.

다음 후보 A1은 보유 wheel이 상위 명령과 grant 중 먼저 만료되는 쪽을 끝까지 덮을 때만 10ms 대기를 생략했다. 시작 위상도 조정했으나 최초 배분이 한 슬롯을 넘겼다. 첫 Controller는 그 작업이 처음 예정된 시각에서 10.610ms 뒤, 실제 새 슬롯에서는 0.610ms에 시작했다. 기존 grant가 여전히 유효했다. 이 차이를 검출하는 회귀를 추가하고 최종 후보의 시작 계산을 수정했다.

최종 후보는 다음과 같이 실행한다.

1. 최초 Controller는 현재 10ms 슬롯의 중간점 이후, 해당 슬롯에서 발행되어 수신된 grant가 있고, 처음 기다리기 시작한 뒤 취득한 유효 wheel의 나이가 10ms 이하일 때 시작한다. 지연된 작업도 현재 슬롯을 다시 계산한다. 이후 release는 첫 시작에서 매 20ms이며 매 프레임 재설정하지 않는다.
2. 배분 직전, 다음 Controller release가 5ms 안에 있고 기존 명령이 그 release 이후 5ms를 넘겨 유효하면 새 상위 명령을 기다린다. 조건이 부족할 때는 기존 배분 기회를 그대로 사용한다. 차량 정지 시 fixture는 다음 Controller release를 해제한다.
3. 정상 운행 중 보유 wheel이 10ms보다 오래됐을 때만 추가 판단한다. wheel의 원래 30ms 만료가 원래 상위 명령과 grant의 공통 상한까지 닿아야 한다. 그 상한이 이전 명령의 만료보다 뒤이고, 배분 슬롯 기준 18ms 및 실제 판정 시각 기준 14ms(물리 10ms, 발송 2ms, staging 2ms)를 모두 초과해야 한다. 그 외에는 새 wheel을 기다린다. 실제 명령의 만료는 기존 allocator가 steering·brake·drive Actual, 입력 의존성, grant와 원래 상위 명령 등 전체 제한의 최솟값으로 정한다.

이 변경은 Central에서 원래 allocator를 언제 실행할지 선택한다. Controller 주기, grant의 수신·동일성 검사, 30/30ms 입력 계약, 10ms 물리, 2ms staging reserve, 4ms proof 신선도, 기존 watchdog, UE의 두 admission 검사와 독립 보호는 기존 경로를 사용한다. [위상·만료 판정](../central/coordinator/command_renewal.hpp) · [실제 만료 계산](../central/control_allocation/control_allocation.cpp) · [경계 회귀](../tests/unit/async_owner_test.cpp)

## 동일 실행물의 0.5m/s 곡선 비교

최종 NX 실행물 `0236b36a`로 R1 → K1 → K2 → R2 → R3 → K3 순서로 실행했다. R은 위상 변경을 켰고 K는 껐다. 모든 회차에 같은 Host·UE 실행물과 원래 expiry, 30/30ms 입력 계약을 적용했다. 각 분위수는 해당 회차 안에서 계산했다.

| 회차 | Controller 위상 ms | 첫 배분 p95 ms | 두 번째 배분 p95 ms | 전체 생성→배분 p95 ms | NX 발행 p05 ms | Host 수신 p05 ms | UE admission p05 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R1 | 5.004 | 0.217 | 8.834 | 8.815 | 2.905 | 2.282 | 2.187 |
| K1 | 2.000 | 0.420 | 10.417 | 10.401 | 4.133 | 3.391 | 1.988 |
| K2 | 2.027 | 0.401 | 10.186 | 10.008 | 4.801 | 4.164 | 1.957 |
| R2 | 5.019 | 0.228 | 9.010 | 8.812 | 2.554 | 1.940 | 1.819 |
| R3 | 5.006 | 0.221 | 7.260 | 7.216 | 2.763 | 2.125 | 1.986 |
| K3 | 1.806 | 0.815 | 10.617 | 10.608 | 4.472 | 3.842 | 1.846 |

Controller 위상은 배분 10ms 격자 안에서의 원래 release 위치다. 상위 생성→배분은 권한의 기준인 scheduled release에서 실제 배분까지다. NX·Host는 이전 정상 명령과 구별되는 완전한 배치를 처음 발행·수신한 시점의 여유다. UE는 정상 적용된 후보의 실제 staging 시각에 원래 만료에서 물리 10ms와 reserve 2ms를 뺀 보수적 여유다. 거부 후보의 음수 여유는 이 분포에 포함되지 않으며 프레임별 gate 기록에 남는다.

| 회차 | wheel 취득→NX p95 ms | NX→Central Actual 수신 p95 ms | release→Controller 수용 p95 ms | grant 발행→최초 확인 p95 ms | Controller 수용→배분 p95 ms | wheel 대기 슬롯 / 전체 | 10ms 초과 wheel로 조기 배분 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R1 | 3.134 | 3.152 | 0.056 | 1.012 | 8.795 | 43 / 351 | 1 |
| K1 | 2.958 | 1.015 | 0.227 | 1.204 | 10.196 | 122 / 1670 | 0 |
| K2 | 2.775 | 1.155 | 0.219 | 1.211 | 9.977 | 26 / 800 | 0 |
| R2 | 2.934 | 3.516 | 0.225 | 1.206 | 8.617 | 521 / 3303 | 0 |
| R3 | 2.807 | 3.171 | 0.218 | 1.035 | 7.179 | 109 / 1390 | 0 |
| K3 | 2.754 | 1.111 | 0.232 | 1.204 | 10.456 | 42 / 884 | 0 |

| 회차 | Controller 원천→release p95 ms | Controller 원천→배분 p95 ms | 배분에 사용한 wheel 취득→배분 p95 ms | 배분 슬롯 도래→배분 p95 ms | grant 발행→배분 p95 ms | wheel 대기 발생 시 p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R1 | 6.623 | 15.076 | 6.660 | 5.055 | 4.033 | 3.817 |
| K1 | 3.721 | 13.921 | 4.070 | 2.419 | 1.216 | 2.190 |
| K2 | 13.288 | 14.053 | 3.953 | 2.412 | 1.227 | 2.588 |
| R2 | 6.707 | 15.345 | 6.883 | 5.244 | 4.220 | 2.200 |
| R3 | 6.680 | 13.782 | 6.758 | 5.223 | 4.188 | 1.983 |
| K3 | 13.313 | 23.509 | 4.041 | 2.425 | 1.216 | 1.969 |

Central Actual 수신은 배분 준비 검사에서 실제 보유한 Drive Actual 봉투의 수신 시각이다. 하나의 wheel을 여러 Actual이 전달할 수 있다. grant 최초 확인은 동일 grant가 준비 검사에서 일치한 최초 시각이다. wheel 대기 슬롯은 준비 사유 5가 양의 시간 동안 유지된 슬롯이며 최초 Controller release 전의 대기도 포함한다.

| 회차 | 위상 | 정상 프레임 | 연속 정상 s | 0.5m/s 대역 s | 만료 정상 적용 | 최초 Host 보호 · 물리 프레임 | Runtime |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| R1 | 켬 | 349 | 3.486 | 0.441 | 0 | CARLA_server_trip · 649 | FAIL |
| K1 | 끔 | 1668 | 16.676 | 13.632 | 0 | CARLA_server_trip · 1957 | FAIL |
| K2 | 끔 | 798 | 7.975 | 4.930 | 0 | CARLA_server_trip · 1101 | FAIL |
| R2 | 켬 | 3428 | 34.271 | 30.179 | 0 | 없음 | PASS |
| R3 | 켬 | 1388 | 13.871 | 10.830 | 0 | CARLA_server_trip · 1684 | FAIL |
| K3 | 끔 | 881 | 8.801 | 5.760 | 0 | CARLA_server_trip · 1167 | FAIL |

개발 단계의 기준선과 중간 후보도 같은 영상·곡선에서 실행했다. 아래 회차는 최종 실행물의 반복 수에 합산하지 않았다.

| 회차 | 실행물 | 위상 | 두 번째 배분 p95 ms | NX 발행 p05 ms | UE admission p05 ms | 정상 s | 대역 s | 최초 Host 보호 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B1 | 7b91d33c | 끔 | 10.198 | 4.349 | 2.154 | 4.796 | 1.752 | NX_authority · 766 |
| C1 | 37d2f749 | 켬 | 9.586 | 4.870 | 2.428 | 0.961 | 0.000 | CARLA_server_trip · 389 |
| B2 | 37d2f749 | 끔 | 10.030 | 4.544 | 1.926 | 1.965 | 0.000 | CARLA_server_trip · 486 |
| A1 | f2bb813d | 켬 | 11.826 | 2.594 | 0.670 | 4.785 | 1.740 | CARLA_server_trip · 768 |
| D1 | f2bb813d | 끔 | 10.605 | 4.153 | 1.900 | 5.887 | 2.843 | CARLA_server_trip · 882 |

**기다린 위치가 바뀌었다.** 같은 Controller 명령으로 하는 두 번째 배분 p95는 대조 10.186~10.617ms, 위상 변경 7.260~9.010ms였다. 실제 Controller 수용 이벤트 기준으로도 전체 배분 p95가 줄었다. 반면 이미 발행된 grant가 배분될 때까지는 p95 1.216~1.227ms에서 4.033~4.220ms가 걸렸다. R1 후보 2989는 원래 grant가 만료 상한이었고 NX 첫 발행 여유는 1.509ms였다. 세 회차 각각의 NX p05가 대조보다 낮았다. Controller의 원천(사용한 wheel과 pose 중 이른 취득 시각)부터 배분까지의 지연도 회차별로 겹쳤다.

준비 사유 5의 wheel 대기는 대조 3,354슬롯 중 190개, 위상 변경 5,044슬롯 중 673개에서 관측됐다. 변경 후 보유 wheel의 나이가 10ms를 넘어도 기다림을 생략한 배분은 R1의 한 건이었다. 나이 11.569ms, wheel 원래 만료 346758556229832ns, grant와 실제 명령의 원래 만료 346758555794669ns였다. 따라서 이번 단축의 주된 기여는 Controller와 두 번째 배분 슬롯의 시간 관계다. wheel 대기 빈도 자체는 줄지 않았다.

모든 최종 회차에서 4,900개 물리 receipt와 영상 490/490쌍을 회수했다. 정상 적용 8,512프레임 중 만료 적용은 0이었다. 정상 적용에 성공한 후보의 UE admission p05는 대조 1.846~1.988ms, 변경 1.819~2.187ms로 겹쳤다. 변경 중 보호된 두 회차의 최초 보호 프레임에서는 R1 후보 7529와 R3 후보 25053이 첫 실패 검사인 preview에서 각각 3.774ms, 7.200ms 부족했다. 최종 여섯 회차 중 30초 정속과 정상 종료를 모두 통과한 회차는 R2 한 번이다. 연속 정상 주행의 반복 인수는 미충족이다.

## 독립 보호와 회귀

별도 직선 800프레임에서 위상 변경을 켜고 조기 Outputs를 끈 채 실제 wheel 입력을 끊었다. 당시 속도는 0.177m/s였다. 아래 시간은 각 실행의 주입 기준 Host 단조시계 ms다. 최초 감지와 보호 선택은 같은 시각이었다.

| 회차 | 보호 선택 | wheel 토크 0 | 토크 0에서 제동 1MPa | 정지 |
|---|---:|---:|---:|---:|
| 기존 wheel | 23.143 | 23.937 | 227.896 | 638.447 |
| 직전 auth-wheel | 23.113 | 23.761 | 227.714 | 638.265 |
| 최종 phase-grid-wheel | 23.310 | 23.843 | 227.881 | 638.433 |

최종 시험은 정지 유지, 접촉기 개방, NX의 HV 차단 확인, 일치하는 EndAck까지 통과했다. 영상 곡선의 최초 Host 보호 사유와 이후 NX에서 보인 Drive 상태는 실측 JSON에 별도로 기록했다. 후행 Drive 상태만으로 최초 Host 보호의 원인을 단정할 수 없다.

Host native 1,722/1,722, 별도 M4 17/17, wire 4/4, bounded clock 8/8 및 WAL 중단·정상 종료 6/6을 통과했다. native에는 슬롯 경계와 보유 wheel의 원래 만료에 대한 새 회귀 두 개가 포함된다. NX fixture 빌드는 기존 사용자 작업 트리와 분리했다. 최종 시험 뒤 Host 설치 경로에서 원래 UE 모듈 `099f1527`의 전체 해시를 다시 확인했다.

## 원본과 재현

곡선 원본은 Host의 `/e/stratadrive-m12-4/m124-hs-curve-phase-<회차>`, NX의 `~/stratadrive/m12-2r-164048f5/results/m124-hs-curve-phase-<회차>`에 있다. Host 형제 파일에는 실행 환경, 두 실행물의 해시, UE 설치와 복구 결과가 있다. `central-f741d2f0`에는 빌드 로그·실행 스크립트·감사 결과를 보존했다. 제출한 JSON의 `raw_sha256`과 `derived_sha256`으로 원본과 재분석 결과를 확인할 수 있다. [회차별 실측과 해시](m12-central-allocation-phase.json)

Host에서 아래와 같이 서로 다른 이름으로 같은 실행물을 교차 시험할 수 있다. 영상 수신기가 준비되면 각 실행이 시작된다. `trial-sealed`의 두 번째 인자 0은 조기 Outputs를 끈다. 일반 진입점은 `deploy/m12_2r/run_integrated.sh`이고, 위상 옵션의 기본값은 0이다.

```bash
base=/e/stratadrive-m12-4
q="$base/central-f741d2f0"
STRATADRIVE_M12_WHEEL_PHASE=0 bash "$q/trial-sealed" repeat-k01 0 grid
STRATADRIVE_M12_WHEEL_PHASE=1 bash "$q/trial-sealed" repeat-r01 0 grid

out=$(mktemp -d)
run="$base/m124-hs-curve-phase-r1"
python3 deploy/m12_2r/allocation_phase.py "$run" "$out/slots.jsonl" > "$out/phase.json"
python3 deploy/m12_2r/command_supply.py "$run" "$out/gates.jsonl" > "$out/supply.json"
python3 deploy/m12_2r/allocation_phase.py "$base/m124-hs-curve-auth-b1" \
  "$out/b1-slots.jsonl" --focus 341588243577623 > "$out/b1-focus.json"
```

`allocation_phase.py`는 동일 wheel의 Host 물리 취득·NX 최초 수신·Rear Drive 최초 release와 Central이 보유한 Drive Actual 수신시각을 연결한다. 과거 실행에 Central 수신 계측이 없으면 해당 값은 비워 둔다. Controller release와 실제 수용 이벤트, grant 발행과 같은 grant의 최초 준비 판정은 서로 다른 열이다. `command_supply.py`는 NX와 Host 패킷, 물리 receipt의 동일 후보·원래 만료·staging 검사로 여유를 계산한다. [배분 분석](m12_2r/allocation_phase.py) · [종단 여유 분석](m12_2r/command_supply.py)

후속 시험은 성공·실패 회차에서 상위 명령 사이의 공급 공백과 실제 UE 보호 전 검사 기회를 대조했다. [종단 시간 예산](m12-end-to-end-budget.md)
