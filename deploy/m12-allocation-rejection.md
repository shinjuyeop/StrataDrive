# Central 배분 대기와 첫 물리 승인 실패

기준은 `72a5ef30`이다. 동일한 0.5m/s 카메라·AI shadow 곡선에서 첫 보호를 일으킨 Outputs 9295와 9565를 비교했다. 양단의 원래 패킷, 세 Leaf의 command·root, Central의 grant와 배분 슬롯, 원래 wheel·pose와 UE 물리 receipt를 연결했다. [이전 소켓 계측](m12-plant-socket-timing.md) · [원본 연결 분석기](m12_2r/allocation_rejection.py) · [측정값](m12-allocation-rejection.json)

## Central이 기다린 구간

| 구간 (ms) | Outputs 9295 · frame 740 | Outputs 9565 · frame 767 |
|---|---:|---:|
| 배분 슬롯 → grant 최초 수신 확인 | 2.018 | 2.446 |
| grant 최초 수신 확인 → 다음 wheel의 Central 수신 | 4.806 | 3.571 |
| 다음 wheel의 Central 수신 → 배분 | 0.007 | 0.010 |
| 배분 슬롯 → 배분 | 6.831 | 6.026 |
| 배분 → NX Outputs | 2.728 | 3.744 |

9295의 새 wheel은 grant 수신 확인 **0.208ms 뒤** 취득이 시작됐다. 이 wheel의 NX 수신까지 **3.886ms**, NX 수신부터 Rear Drive와 Central을 거쳐 배분까지 **0.719ms**였다. 9565의 새 wheel은 grant 확인 **0.604ms 전** 취득이 시작됐고, NX 수신까지 **3.299ms**, 이후 배분까지 **0.886ms**였다. 두 회차 모두 새 wheel 수신 직후 배분했다. 정상 종료에 성공한 이전 receipt R01의 wheel 대기는 188/3,304 슬롯에서 관측됐고, 대기한 슬롯의 p95는 2.009ms였다.

## 이전 wheel과 Controller의 승인 한계

- **보유 wheel로 즉시 배분.** 다른 원천의 만료와 배분·전달 비용을 모두 제외하고, UE의 다음 예정 물리 시작에서 원래 wheel의 30ms 유효기간만으로 10ms 물리와 2ms reserve를 덮을 수 있는지 계산했다. NX 시계 범위를 가장 유리하게 적용해도 9295에서는 **0.842ms**, 9565에서는 **0.707ms**가 부족했다. 보유 wheel이 Central에서 아직 유효하더라도 다음 물리 구간에는 부족했다.
- **새 wheel을 기존 Controller 슬롯에서 사용.** NX가 사용한 9295의 wheel·pose source는 예정 Controller release의 **5.822µs 뒤**, Central 수신은 **4.605ms 뒤**였다. 9565의 source는 예정 release의 **0.172ms 전**이었으나 Central 수신은 **4.003ms 뒤**였다. 9295는 필수 source 순서와 4ms 재확인 창을 모두 넘었고, 9565는 재확인 창을 약 **3µs** 넘었다. 두 슬롯은 이전 Controller 상태를 유지했고, 같은 wheel·pose는 다음 10ms 슬롯에서 사용됐다.
- **새 root를 가정한 상한.** 당시 확인된 grant를 그대로 사용하면 더 새 root가 있어도 expiry 증가폭은 9295에서 최대 **0.763ms**, 9565에서 최대 **1.049ms**다. 이 수치는 기존 grant가 정한 한계이며 새 root 승인과 Zone·Leaf 전달에 드는 시간은 포함하지 않는다.

## 물리 취득 지연

9295에 사용된 frame 739의 UE 적용→`AfterTick`은 **4.180ms**였다. 직전 두 프레임은 **1.002ms**, **0.963ms**였다. 9565에 사용된 frame 766에서는 **3.812ms**였고 직전 두 프레임은 **1.231ms**, **1.059ms**였다. 그 뒤 취득 완료→receipt 게시에도 두 프레임에서 각각 **2.039ms**, **1.778ms**가 걸렸다. `AfterTick`은 UE 물리 전용 타이머와 구별되는 엔진 콜백이다. 이 기록으로 물리 worker, 렌더, OS 스케줄링 각각의 기여도를 단정할 수 없다.

기존 UE 게임 스레드 계측을 M12 wall streaming에서 선택할 수 있게 했다. 종료 이후 원래 receipt의 형제 필드에 게임 스레드 wall·CPU 시간과 문맥 전환 횟수를 보존한다. 실행 시 `STRATADRIVE_M12_STATE_PATH=1`로 선택하는 진단이며, 실측은 기존 권한 기준과 같은 0.5m/s 카메라·AI shadow 조건에서 진행했다.

## 새 계측 적용 회차

회차 `receipt-rstate03`은 **9.987초 정상 주행 / 6.933초 정속**을 기록했다. 4,900개 물리 receipt·게임 스레드 기록과 카메라·AI 490/490을 보존했고, 만료 정상 적용은 0건이었다. 첫 보호는 frame 1296의 `NX_authority`였다. Drive가 보유한 HV의 원래 의존성이 **30.013ms**에 도달했다. Frame 1296의 실제 취득은 Drive 보호 **14.438~15.105ms 뒤**에 시작했고, 그 frame의 Actual 11303은 Drive 보호 **18.024ms 뒤**에 NX에 기록됐다. 정상 종료와 30초 정속 인수는 실패했다.

| 프레임 | BeforeTick → AfterTick | 게임 스레드 CPU | wall − CPU |
|---|---:|---:|---:|
| 정상 999프레임 p95 | 1.139ms | 0.995ms | 0.171ms |
| 1294 | 3.910ms | 3.512ms | 0.399ms |
| 1295 | 3.845ms | 3.463ms | 0.382ms |
| 1296 보호 | 6.202ms | 5.410ms | 0.792ms |

Frame 1295 receipt의 처리 완료에서 다음 `PumpWall` 진입까지 별도로 **22.879ms**가 걸렸다. 이 구간의 게임 스레드 CPU 시간은 **3.297ms**, wall에서 CPU를 뺀 시간은 **19.581ms**였다. 자발적 문맥 전환 21건과 비자발적 전환 0건을 기록했다. 이 밖의 코드를 실행하는 동안 물리 release 시각이 지나갔다. 다음 확인 구간은 **receipt 처리 완료 후 다음 `PumpWall` 진입 전**이다. CARLA의 월드 스냅샷 발행과 센서 post-physics 처리, 엔진의 프레임 종료 대기에서 같은 시각을 기록하면 스레드가 기다린 지점을 확인할 수 있다. 한 계측 회차의 결과이며 내부 대기 대상은 추가 검증이 필요하다.

첫 준비 회차는 기존 5ms endurance 계측 플래그의 바인딩 검사에서 종료했다. 이어진 준비 회차는 그 시도의 카메라 수신기가 포트를 점유한 동안 시작을 중단했다. 두 시도를 보존했고, 새 M12 진단 플래그와 수신기 정리 이후의 `receipt-rstate03`을 본 시험에 사용했다. 본 시험 뒤 원래 UE 모듈을 복원했다.

## 재현

```bash
base=/e/stratadrive-m12-4
study="$base/allocation-72a5ef30"
run="$base/m124-hs-curve-receipt-rsocket02"
python3 deploy/m12_2r/allocation_phase.py "$run" "$study/replay-slots.jsonl"
python3 deploy/m12_2r/allocation_rejection.py "$run" "$study/replay-slots.jsonl" \
  "$base/socket-e21e8a3a/receipt-rsocket02-supply.json" 9295
python3 deploy/m12_2r/audit_host_supply.py "$base/m124-hs-curve-receipt-rstate03" \
  --game-thread-only --frame 1296
```

UE 모듈 빌드, 기존 Native 회귀 27/27, bounded-clock 9/9 및 원래 두 실패 후보의 재생 검사를 통과했다.
