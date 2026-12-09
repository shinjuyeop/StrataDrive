# M12 배분 대기와 UE 렌더 동기화

`07fb17de`의 0.5m/s Host–Orin NX–CARLA 영상 곡선을 기준으로 Central의 배분 대기와 UE의 물리 프레임 사이 대기를 다시 측정했다. 모두 카메라·AI shadow, Controller·Allocation 100Hz, BMS 100Hz와 Leaf 원본 ACK, 10ms 물리, 320 solver, 50/70/8ms 계약, 2ms 예비 시간, 2/4ms 독립 감시를 사용했다. [기준 시험과 신호별 여유](m12-ordered-feedback.md)

## 기준 회차에서 피할 수 있었던 배분 대기

영상 곡선 `rordered10`에서 처음 거부된 Outputs 11662는 조향·제동·구동 명령 593을 담고 있었다. 첫 거부 4.183ms 전 Central은 새 BMS 권한 675를 수신해 확인했다. 그 순간 마지막 Wheel은 취득 후 25.467ms였고 이미 적용 중인 명령의 기한은 7.937ms 남았다. 기존 Wheel의 50ms 원래 만료, 새 grant 만료와 상위 명령 만료 중 가장 이른 값까지는 24.533ms가 남아 있었다. 이는 실제 세 Leaf 명령이 언제 도착했을지에 대한 실측과 구별되는 배분 시점의 상한이다.

Central은 새 Wheel을 기다린 뒤 2.992ms 후 배분에 들어갔다. Front에 먼저 발행한 뒤 Rear를 발행하기까지 0.592ms가 걸렸다. 첫 거부 1.341ms 후 도착한 묶음에는 새 명령이 두 역할에만 있었고, 2.009ms 후 세 역할과 이에 맞는 Actual이 함께 도착했다. 그 원본의 도착 시점 여유는 6.325ms였다. 직전 staging부터 거부까지는 33.395ms였고, 이 중 UE 프레임 종료 동기화가 23.607ms였다. 이미 적용한 명령의 만료는 거부 시점의 인증된 NX 시각 상한보다 15.194ms 앞섰다.

## 두 가지 단독 비교

관전자 화면만 끈 `rviewport01`에서는 실제 RGB·Depth 490쌍과 AI 결과가 물리 프레임과 일치했다. 정상 주행 32.938초와 정속 29.881초 후 보호로 전환했다. 첫 거부 전에 UE가 프레임 종료 동기화에 29.109ms를 썼고 그중 게임 스레드 CPU 사용은 1.011ms였다. 그 대기 중 피드백 15건이 검증됐다. 프레임 3583의 첫 staging 거부에서 Wheel과 세 Leaf 명령의 원래 유효기간이 0.111ms 부족했고 BMS 권한에는 0.218ms가 남았다. 이 회차에서는 정상 정차와 종료까지의 인수를 통과하지 못했다.

`eb6131c6`의 별도 후보에서는 이미 주행 중이고 다음 배분이 새 권한을 확인한 경우, 최근 10ms 이내 Wheel이 없으면 마지막으로 검증한 Wheel을 검사한다. 후보 기한은 Wheel 원래 만료, 새 grant, 상위 명령 만료 중 가장 이른 값으로 제한한다. 그 기한이 기존 명령보다 뒤이며, 배분 슬롯에서 18ms, 실제 검사에서 14ms를 각각 넘겨야 대기 없이 기존 할당기를 실행한다. 할당기와 Zone·Leaf·UE가 다른 원천과 원래 만료를 계속 확인한다. 비교 회차에는 기준과 같은 관전자 화면을 사용했다.

기존 Wheel 재사용 후보 `rheld01`은 정상 적용 1,042프레임, 정상 주행 10.495초 후 프레임 1328에서 첫 보호로 전환했다. 최초 거부에서 Wheel은 23.664ms 남았고, BMS 권한과 세 Leaf 명령은 8.920ms 부족했다. 상위 요청과 pose 원래 만료도 각각 7.009ms, 2.756ms 부족했다. 직전 staging부터 거부까지 18.296ms 중 프레임 종료 동기화는 8.230ms였다. 이 회차에서 변경 피드백 6,679건을 모두 순서대로 처리했다.

Central의 실제 권한 1127은 `PowerInput`의 원래 만료를 사용했다. Outputs 19301 시각을 기준으로 Central은 4.681ms 전에 해당 권한을 만들었다. Power는 그보다 1.593ms 뒤에 16.164ms 더 최근의 전원 원천을 확인했다. BMS가 같은 원천을 읽은 시각은 Central 발행 3.904ms 전이었다. 이 기록에 따라 별도 비교에서 Power 위상만 enable + 5.5ms에서 +2.5ms로 앞당겼다. 실행 간격 10ms, 원천 검사, 독립 보호 시간과 발행 주기는 동일하다.

## Power 위상 비교 결과

| 영상 곡선 | 정상 주행 (s) | 정속 (s) | NX 발행 여유 p05 (ms) | UE 승인 여유 p05 (ms) | 생성→실제 적용 p95 (ms) |
|---|---:|---:|---:|---:|---:|
| 기준 `rordered10` | 5.969 | 2.915 | 12.710 | 10.965 | 5.927 |
| 관전자 화면 생략 `rviewport01` | 32.938 | 29.881 | 13.008 | 11.062 | 6.199 |
| 기존 Wheel 재사용 `rheld01` | 10.495 | 7.441 | 13.884 | 11.096 | 6.177 |
| Wheel 재사용 + Power 실행 3ms 앞당김 `rearlypower01` | 34.301 | 30.180 | 12.944 | 11.095 | 5.969 |

기존 Wheel 재사용 회차에서 보유 명령의 기한이 5ms 넘게 남았는데 10ms보다 오래된 Wheel로 배분한 사례 5건을 기록했다. Wheel 원천 나이는 14.989~20.340ms였고, 새로 발행한 명령은 기존보다 3.707~16.767ms 뒤에 만료됐다. 같은 집계에서 기준과 관전자 화면 생략은 0건이었다.

최종 곡선에서 실제 BMS→Power 실행 간격 중앙값은 5.497ms에서 2.435ms로 줄었다. 주행 중 Central의 권한 발행이 `PowerInput`에 의해 제한된 관측은 1,049개 주기 중 9건에서 3,430개 중 1건으로 줄었다. 4,900프레임, RGB·Depth 및 AI 490쌍, 정상 정차 1.897초와 최종 정산 응답을 확인했다. UE는 피드백 변경 원본 26,207개를 모두 순서대로 검증했고 32개는 렌더 대기 중에 처리했다. 정상 적용 중 최종 구동 명령의 최소 여유는 0.947ms였다. Wheel은 22.068ms, pose는 25.670ms, 세 Actual은 28.030ms, 상위 명령은 11.212ms, BMS 권한은 8.673ms가 최소였다. 만료 적용과 독립 제동은 0건이었다.

곡선의 전체 인수에는 실패했다. 원래 10ms 실행 기회를 2회 건너뛰었고, 정상 물리 취득 간격 15.037ms와 17.980ms가 각각 프레임 2529와 2534에서 관측됐다. 긴 구간에서 프레임 종료 동기화가 12.549ms였다. 세 명령의 권한 공급 개선과 물리 실행 시각의 안정성을 함께 확인해야 기본 프로파일을 승격할 수 있다. [회차별 시각, 신호 여유와 원본 판정](m12-allocation-and-render.json)

같은 최종 빌드의 `rearlypower02-coil`에서 실제 coil 피드백을 끊었다. 58.365ms에 보호가 단절을 검출했고 268.177ms에 제동압이 1MPa에 도달했다. 679.117ms에 3.399cm를 이동한 뒤 정지했고, HV 차단·접촉기 개방·최종 정산 응답을 확인했다. 예정된 물리 실행을 한 차례 건너뛰어 기준상 고장 시험 전체는 실패했다. 수신 순서와 원본 946개는 모두 일치했다.

짧은 영상 직선 `rearlypower03-smoke`에서는 프레임 852에서 558개 정상 적용 후 보호가 걸렸다. 직전 staging부터 거부까지 51.396ms 중 UE 프레임 종료 동기화는 41.409ms였고 게임 스레드 CPU 시간은 1.128ms였다. 렌더 대기 중에도 수신 스레드는 21개 변경 피드백을 검증했다. 물리 실행이 재개될 때 Wheel은 9.170ms, BMS 권한은 6.780ms, 상위 명령과 최종 Leaf 명령은 각각 9.286ms 부족했다. 정상 주행 5.606초 후 보호로 전환했고 실제 카메라·AI 220쌍은 모두 일치했다. 정상 적용의 만료 초과는 0건이었다.

최종 후보는 곡선 정상 주행·정상 종료 1회, 짧은 직선과 coil 단절 각 1회를 기록했다. 기존 시간표 전체를 충족한 회차는 0회다. 다음 비교의 기준은 게임 스레드가 렌더 동기화로 10ms 물리 기회를 놓치는 횟수와, 그 시점에 다음 구간을 승인할 원래 권한이 남아 있는지다. 직선·곡선 각 3/3 인수와 기본 프로파일 승격은 보류했다.

## 재현

```bash
deploy/m12_2r/profiles/prepare_joint_timing.sh joint50-hv70-ordered-bms100-ack-held-wheel /tmp/m12-held-wheel
deploy/m12_2r/profiles/prepare_joint_timing.sh joint50-hv70-ordered-bms100-ack-held-wheel-early-power /tmp/m12-early-power
python3 /tmp/m12-held-wheel/deploy/m12_2r/renewal_boundary_audit.py "$RUN"
```

비교 기준 NX는 `joint50-hv70-ordered-bms100-ack`로 전개한다. `rviewport01`의 관전자 화면만 생략할 때는 기존 `STRATADRIVE_M12_SKIP_SPECTATOR_DRAW=1`을 쓴다. 원본은 `/e/stratadrive-m12-4/m124-hs-{curve,straight}-receipt-r{ordered10,viewport01,held*,earlypower*}`에 보관했다. 첫 거부 분석기는 원본 UE 시각, 당시 인증된 NX 시계 범위, 완성된 NX 묶음의 Host 도착, 장치별 원래 만료 및 Central의 실제 배분 대기를 대조한다.

배분 경계·BMS·원본 Leaf ACK 집중 검증은 4/4였다. 넓은 구성요소 회귀는 직전 후보와 같은 66/69였다. Power 위상 후보의 Power·BMS·원격 Leaf·배분 경계 관련 시험은 117/117이었다. 기존 비동기 Owner 회귀에서 남은 세 실패는 `EvCapabilityDependencyKeepsItsOriginalSeventyMillisecondBudget`, `FeedbackServicesThisIterationBeforeTakingTheManagementSnapshot`, `HostWheelRenewalWaitKeepsTheSettledCommandAndItsOriginalExpiry`다.
