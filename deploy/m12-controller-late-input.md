# 100Hz Controller의 늦은 Wheel·pose 처리

기준은 `8e00f8c1`이다. 100Hz Controller의 예정 release 뒤에 실제로 취득한 Wheel·pose를 같은 슬롯에서 사용할 수 있는지 0.5m/s CARLA 곡선에서 검증한다. 구현은 `STRATADRIVE_M12_CONTROLLER_INPUT_WAIT=2`로 선택한다. [이전 물리 취득 실측](m12-physical-input-timing.md)

## 보존된 최초 실패

시각은 해당 Controller의 예정 release에서 잰 NX 단조시계 ms다. grant에 따른 추가 승인 여유는 기존 후보의 실제 만료에 기록된 grant 만료를 적용한 상한이다. 새 명령 생성과 전송에 드는 시간은 별도로 검증한다.

| 후보 | 원래 Wheel 취득 | Central 수신 | 실제 배분 | UE 최초 승인 부족 | grant에 따른 추가 여유 상한 |
|---|---:|---:|---:|---:|---:|
| Outputs 17827 | +1.545ms | +4.011ms | +4.020ms | 0.008ms | 0.956ms |
| Outputs 9748 | +0.064ms | +4.200ms | +4.207ms | 0.277ms | 1.122ms |

두 Wheel 도착을 포함하는 비교값으로 4.5ms를 선택했다. Central 수신과 기존 배분의 간격은 8.6µs와 7.4µs였다. 새 root를 실제 배분에 사용할 수 있는지는 Controller 관측과 배분 순서에 좌우된다. [이전 공급 경로 원본](m12-physical-input-timing.json)

## 구현

Controller는 예정 release부터 4.5ms 안에 모두 준비된 같은 시각의 새 Wheel·pose를 한 번 사용한다. PI와 Pure Pursuit의 계산 간격은 예정 10ms 격자에서 잰다. 늦은 원본을 사용하면 명령 source에 실제 관측 시각을 기록하고 expiry는 예정 release+30ms와 원래 입력 만료 중 이른 값으로 제한한다. 같은 회차에서 phase, 정상 10ms 물리와 2ms reserve, Wheel·HV 30/30ms, grant 및 watchdog 기준을 적용한다. 기존 모드 `0`과 `1`은 각각 기존 실행과 예정 release 이전 취득에 한한 4ms 재확인이다. [입력 판정](../central/coordinator/command_renewal.hpp) · [시간 검증](m12_2r/controller_releases.py)

## 곡선 실측의 보호 경계

Town04_Opt의 0.5m/s 곡선에서 RGB·Depth 960×576@10Hz와 NX D-FINE Nano shadow를 함께 실행했다. 조기 Outputs 비활성, deferred readback, 기본 배분 위상과 320 solver를 사용했다. NX 여유는 첫 정상 complete batch 발행 p05, UE 여유는 실제 정상 적용의 admission p05다.

| 회차 | Controller 발행 / 보류 | 재확인 후 발행 / 대기 | 실제 늦은 취득 사용 | 정상 / 정속 | NX / UE p05 | 인수 |
|---|---:|---:|---:|---:|---:|---|
| `receipt-rlate01` | 3,065 / 0 | 69 / 69 | 0 | 30.631s / 27.580s | 4.569ms / 2.855ms | 실패 |
| `receipt-rlate02` | 578 / 1 | 13 / 14 | 0 | 5.778s / 2.723s | 4.699ms / 2.924ms | 실패 |

- **첫 회차.** Frame 3357의 최초 Host 보호는 `NX_authority`였다. NX Rear Drive watchdog은 2ms 실행의 slot 15864에서 deadline까지 완료 기록을 받지 못했다. 감지는 deadline 82.317µs 뒤였으며 Drive의 첫 오류는 `UpstreamProtection`이었다. 당시 Drive의 HV 의존성 나이는 13.279ms였다. Rear Drive의 wake 기록에는 앞선 처리의 wall 2.497ms와 스레드 CPU 0.026ms가 남았다. [Native 실행 감시](../simulation/runtime/native_execution_watch.hpp)
- **두 번째 회차.** Frame 873의 최초 Host 보호도 `NX_authority`였다. 예정 Controller release부터 frame 872의 실제 Wheel 취득은 +2.773ms, NX wire 수신은 +6.152ms, 그 Wheel을 기록한 첫 Drive release는 +10.072ms였다. Controller는 4.5ms 창에서 새 입력을 받지 못해 슬롯을 보류했다. Drive는 예정 Controller release를 기준으로 +6.260ms에 보호됐고, 당시 보유한 원래 HV 의존성의 나이는 30.039ms였다. 새 Wheel은 그 보호보다 0.108ms 먼저 NX wire에 나타났고 Drive 기록은 보호 3.813ms 뒤였다. [이전 HV 원천 실측](m12-normal-hv-source.md)

두 회차 모두 물리 4,900개와 RGB·Depth 및 AI 관측 490/490을 검증했다. 만료된 권한의 정상 적용은 0건이었다. 늦게 취득한 Wheel·pose를 같은 슬롯에 적용하는 동작은 단위 검증에서 통과했고 두 실측에서는 해당 조건이 성립하지 않았다. 인수는 0/2회였다. 기존 실행 기본값을 사용하며 선택 모드의 성능 승격은 검증 대기 상태다.

관련 Native 회귀 68/68과 ARM64 Runtime 빌드를 통과했다. 원래 UE 모듈의 복원 해시를 두 회차에서 확인했다. 실측 원본은 `/e/stratadrive-m12-4/m124-hs-curve-receipt-rlate01`과 `m124-hs-curve-receipt-rlate02`, 실행 wrapper와 승인 감사 출력은 같은 root의 `late-input-8e00f8c1`에 있다.
