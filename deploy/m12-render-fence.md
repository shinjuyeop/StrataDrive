# M12 렌더 펜스와 10ms 물리 실행

비교 기준은 `af9b6f53`에 기록한 기존 Wheel 재사용 및 Power 위상 조정 후보이다. 0.5m/s, 960×576 RGB·Depth와 Orin NX AI shadow, Controller·Allocation·BMS 100Hz, 물리 10ms와 320 solver, 50/70/8ms 시간 계약, 2ms 예비 시간, 2/4ms 독립 감시를 사용했다. [인계 결과](m12-allocation-and-render.md)

## 원본 프레임 재확인

시간은 해당 물리 프레임의 원래 예정 시각을 0으로 둔 Host `CLOCK_MONOTONIC` 기준이다. NX 발행 여유와 Host 도착 여유는 명령 원본 기한에서 10ms 물리 구간과 2ms 예비 시간을 차감한 값이다. Host 여유 계산에는 해당 시점에 확인된 NX 시계 상한을 사용했다.

| 회차·프레임 | 직전 취득 이후 물리 간격 | UE 프레임 동기화 시작→끝 | 첫 예정 슬롯 확인 | 선택된 NX Outputs의 Host 도착 | NX 발행 / Host 도착 / UE 승인 여유 |
| --- | ---: | ---: | ---: | --- | ---: |
| 곡선 2528 | 12.121ms | −0.390 → +4.275ms | +4.786ms | 39277 · +4.907ms | 17.178 / 16.350 / 16.095ms |
| 곡선 2529 | 15.037ms | −8.477 → −3.727ms | +0.004ms | 39302 · −0.178ms | 20.181 / 19.418 / 19.027ms |
| 곡선 2534 | 17.980ms | −5.366 → +7.184ms | +7.591ms | 39399 · +7.366ms | 4.580 / 4.004 / 3.520ms |
| 직선 852 | 53.022ms | −0.210 → +41.199ms | +41.878ms | 11164 · +41.470ms | −7.862 / −8.669ms / 거부 |

곡선 2528은 동기화 직후 시작해 해당 슬롯의 +10.064ms에 receipt 처리를 끝냈다. 다음 예정 슬롯을 건너뛴 후 2529는 새 예정 시각에서 0.004ms 뒤에 시작했다. 2534는 물리 취득 종료부터 이미 예정 시각보다 10.631ms 늦었고, 2535 앞에서 슬롯 하나를 추가로 건너뛰었다. 두 프레임 모두 원래 명령이 승인됐다.

직선 852의 첫 거부는 `preview/native_wheel_interval`이었다. 41.409ms 동기화 호출의 게임 스레드 CPU 시간은 1.128ms였다. 그 사이 변경 피드백 21건을 수신 순서대로 검증했다. 12ms 예정 구간을 검사했을 때 Wheel, BMS 권한, 최종 Leaf 명령의 원래 기한은 각각 9.170ms, 6.780ms, 9.286ms 부족했다.

## 계측과 격리 후보

`FFrameEndSync::Sync` 안에서 펜스 제출과 대기를 따로 기록했다. 별도 VulkanRHI 빌드는 큐 제출, 제출 힌트, viewport 표시 및 GPU 펜스 대기 호출 중 0.25ms 이상 걸린 범위를 같은 Host 시계에 기록한다. Camera의 노출, 렌더 처리, 복사와 readback 완료 역시 기존 원본 시각을 사용한다. [시간축 감사](m12_2r/audit_render_release.py) · [VulkanRHI 빌드](../tools/carla/m7_nodrive/build_m12_vulkan_timing.py)

후보는 원격 wall 물리 receipt를 발행한 뒤 다음 UE 프레임 종료에서 동작한다. 네 개의 UE 동기화 인스턴스를 순서대로 사용해 각 인스턴스가 기존 방식으로 자기 펜스를 기다린다. 프레임 동기화에 대한 물리의 대기는 네 프레임까지 미룰 수 있다. 주행 구간을 벗어날 때 기본 동기화로 밀린 렌더를 모두 처리한 뒤 추가 펜스를 해제한다. 후보는 `--wall-render-lead` 빌드에서 선택한다. [후보 빌드 옵션](../tools/carla/m7_nodrive/build_endurance.py) · [펜스 순환](../tools/carla/m7_nodrive/wall_render_lead.hpp)

초기 회차 뒤 UE Launch가 기본 한 프레임 펜스에 맞춰 렌더 리소스를 해제한다는 점을 확인했다. 보완 후보는 그 정리 목록을 펜스 순서와 같이 최대 세 프레임 더 보관한다. 마지막에 기본 펜스로 동기화하고 보관 목록을 해제한다. Launch 연결이 없는 경우 preload는 기본 동기화를 호출한다. 보완 계측은 다른 렌더 펜스, 렌더 명령 flush와 viewport draw의 범위도 기록한다. [Launch 빌드](../tools/carla/m7_nodrive/build_m12_launch.py)

정리 시점만 함께 맞춘 후보의 두 번째 짧은 직선 `c04`는 프레임 425에서 보호로 전환했다. 동기화는 0.025ms였고 그 앞의 별도 `FlushRenderingCommands`에서 108.085ms, 내부 펜스에서 108.047ms를 기다렸다. `q02`와 `c04` 서버 로그는 Slate 그리기 버퍼 대기를 기록했다. Slate의 기본 버퍼는 3개이며 버퍼를 얻지 못하면 전체 렌더 명령을 동기화한다. 최종 비교 빌드는 Slate 버퍼를 6개로 늘려 네 프레임 펜스 깊이를 수용한다. 기존 viewport 그리기, 카메라 해상도와 노출 시각을 사용한다. [Slate 빌드](../tools/carla/m7_nodrive/build_m12_slate.py)

## 짧은 영상 직선 비교

정상 프레임 동기화 통계의 범위는 첫 승인부터 마지막 정상 물리 취득까지다. 보호 전환 프레임의 긴 대기는 별도 열에 적었다. NX 발행과 UE 승인 여유는 완성된 명령 묶음의 원래 유효기간으로 계산한 p05다.

| 회차 | 정상 주행 / 정속 (s) | 정상 동기화 p95 / 최대 (ms) | 보호 직전 최대 대기 (ms) | 슬롯 누락 | NX 발행 / UE 승인 p05 (ms) | 첫 거부 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 원본 직선 `rearlypower03-smoke` | 5.606 / 2.551 | 1.412 / 7.200 | 41.409 | 53 | 13.145 / 11.073 | 852 · `native_wheel_interval` |
| 재실행 기준 `b01` | 5.198 / 2.143 | 1.266 / 3.998 | 39.585 | 54 | — | 806 · `native_wheel_interval` |
| 계측 기준 `t05` | 12.321 / 8.210 | 1.260 / 5.914 | — | 0 | 13.440 / 10.923 | — |
| 후보 `c01` | 12.331 / 8.210 | 0.085 / 0.141 | — | 0 | 13.407 / 10.980 | — |
| 후보 `c02` | 12.331 / 8.210 | 0.092 / 0.170 | — | 0 | 13.064 / 11.026 | — |

`t05`의 정상 프레임 1428 직전에는 동기화 5.914ms 중 5.857ms를 펜스 대기에 썼다. 같은 구간에 depth readback이 걸쳐 있었고, 기록 하한을 넘는 Vulkan 호출은 겹치지 않았다. 신호 송수신과 원래 시간 계약은 세 정상 종료 회차에서 모두 검증됐다. 각 회차의 실제 카메라·AI 결과 220쌍은 모두 원래 물리 프레임에 대응했다.

`b01`에서는 NX의 브레이크 감시 4ms 지표도 실패했다. Host 보호 선택 시각과 Plant의 최초 경계 기록이 일치하지 않아 전체 발행·승인 p05는 산출하지 않았다. 최초 거부 후보 10440의 NX 발행 여유는 −6.213ms, Host 도착 여유는 −6.999ms였다.

## 피드백 단절 첫 회차

`qcoil`에서 실제 coil 피드백을 끊은 후 58.665ms에 검출하고 268.453ms에 제동압이 1MPa에 도달했다. 679.358ms에 정지했고 이동 거리는 3.418cm였다. 최종 접촉기 개방, HV 차단과 일치하는 EndAck를 확인했다.

보호 진입 프레임 379에서 슬롯 하나를 놓쳤다. 예정 시각 +0.002ms에 UE가 그 슬롯을 확인했고 첫 preview에서 `native_permission_interval`을 기록했다. +11.300ms에 보호 물리를 시작해 +12.398ms에 실제 상태를 취득했다. 해당 경계의 프레임 동기화는 예정 시각 8.005ms 전에 시작했고 0.008ms가 걸렸다. 380 앞 슬롯이 건너뛰어져 고장 회차의 물리 판정은 실패했다.

## 첫 30초 목표 직선

`q01`은 초기 후보로 4,900개 물리 구간과 카메라·AI 490쌍을 기록했고 물리 슬롯 누락은 0회였다. 정상 구간 렌더 동기화 최댓값은 0.187ms였다. 3,040개 정상 적용과 정속 27.340초 뒤 프레임 3334에서 보호로 전환했다. 직전 렌더 동기화는 0.010ms였다.

NX Front 실행 슬롯 15622의 첫 4ms 마감 초과를 독립 watchdog이 검출했다. 해당 실행은 마감보다 1.210ms 늦게 시작했다. Host는 마지막 정상 프레임 3333 이후 `NX_authority` 경계를 기록했다. 프레임 3334의 첫 확인 시점에 보인 묶음에는 원래 명령 여유 11.200ms가 남았다. 정상 정차와 종료 인수는 실패했다.

초기 후보의 두 번째 회차 `q02`는 1671에서 `NX_authority`로 보호를 선택했다. 직전 CARLA post-tick 종료부터 UE end-frame까지 103.744ms 중 게임 스레드 CPU 사용은 3.781ms였다. 이 구간에서 기록된 `FFrameEndSync::Sync`는 0.028ms였다. 이후 80개 슬롯이 누락됐고, 첫 10개는 1672 앞이었다. 세 번째 직선 `q03`은 정속 30.170초, 물리 슬롯 누락 0회와 정상 정차·종료를 달성했다. 초기 후보의 실측은 보완 후보의 연속 인수 집계에서 제외했다.

## 재현과 회귀

회귀에서 Power·BMS·원격 Leaf·배분 117개와 Python 계측·원본 감사 16개가 통과했다. 초기 펜스 회귀는 13번의 기본 `Sync` 호출을 기록했다. 보완 회귀는 Launch 연결 없이 기본 동기화로 복귀하는 경우와 네 인스턴스 순환 및 정리 목록 전체 해제를 10번의 `Sync` 호출로 확인했다.

```bash
work=$(mktemp -d)
deploy/m12_2r/profiles/prepare_joint_timing.sh \
  joint50-hv70-ordered-bms100-ack-held-wheel-early-power "$work/source"
python3 "$work/source/tools/carla/m7_nodrive/build_endurance.py" \
  --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" --output "$work/module" \
  --wall-camera --wall-engine-timing --wall-render-lead
python3 "$work/source/tools/carla/m7_nodrive/build_m12_launch.py" \
  --engine "$CARLA_ENGINE" --output "$work/launch"
python3 "$work/source/tools/carla/m7_nodrive/build_m12_slate.py" \
  --engine "$CARLA_ENGINE" --output "$work/slate"
python3 "$work/source/deploy/m12_2r/audit_render_release.py" "$RUN" --frame 2534
```

Host 원본은 `/e/stratadrive-m12-4` 아래 `m124-render-*`에 보관했다. `render-fence-af9b6f53-me0k1E`에는 빌드·실행 로그, 양단 실행물과 모듈 복원 해시, 분석 결과 및 새 회차의 NX 원본 아카이브가 있다. NX 장치 저장소가 가득 차서 이후 회차는 시험 전용 tmpfs에 기록한 뒤 Host로 옮겼다. 첫 계측 빌드 회차와 준비 실패 세 건도 새 이름으로 유지했다. [회차 결과와 해시](m12-render-fence.json)
