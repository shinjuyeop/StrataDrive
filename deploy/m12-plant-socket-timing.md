# Host–NX Plant 소켓과 첫 권한 거부

기준은 `e21e8a3a`다. 앞선 카메라 곡선 시험에서 Outputs 26559는 NX 발행 여유 +1.729ms를 가지고 출발했고, Host 수신 기록까지 4.337~4.706ms가 걸렸다. 이번에는 양쪽 Plant 프로세스의 소켓 호출과 수신 루프의 재개 시각을 기록했다. [이전 시험](m12-receipt-publication.md)

## 시험과 계측

`STRATADRIVE_M12_PLANT_SOCKET_TIMING=1`은 원래 Actual·Outputs의 kind와 sequence에 송신 요청, 첫 `send()` 호출, 마지막 쓰기 완료, 최신 `recv()`의 호출·복귀, 프레이밍 완료, 직전 EAGAIN, 직전 대기와 재개 시각을 붙인다. 서비스 중에는 미리 확보한 메모리에 저장하고 종료 때 CSV로 기록한다. 기본값은 0이다. 분석기는 양단 wire의 세션·레코드 크기·원본 내용이 일치하는 쌍만 사용한다. 호스트 간 비교에는 기존 bounded clock을 사용한다. 쓰기 완료→읽기 완료에는 SSH 양쪽의 전달과 수신 소켓이 읽힐 때까지의 대기가 포함된다. `ppoll` 복귀는 Host가 읽기를 재개할 수 있게 된 시각을 보여주며, 소켓이 커널에서 처음 준비된 시각은 별도 관측이 필요하다. [Plant 소켓](m12_2r/plant_link.hpp) · [분석기](m12_2r/audit_plant_socket.py)

세 회차 모두 Town04_Opt 0.5m/s 곡선과 RGB·Depth 960×576@10Hz, D-FINE Nano shadow를 사용했다. Controller 100Hz와 같은 슬롯 재확인, 기본 배분 위상, 조기 Outputs 비활성, deferred GPU readback, 간결 receipt를 공통으로 적용했다. 동일한 Host·NX 실행 파일과 UE 모듈에서 소켓 계측만 1·2회차에 켰다. 각 회차에서 물리 4,900프레임과 카메라·AI 490/490을 수집했고, 만료된 정상 권한의 적용은 0건이었다. [회차별 측정값](m12-plant-socket-timing.json)

| 회차 | 정상 주행 / 정속 | 첫 보호 | 공동 인수 |
|---|---:|---|---|
| 계측 1 | 1.808s / — | Drive의 30ms HV 의존성 검사, UE frame 477에서 보호 | 실패 |
| 계측 2 | 4.535s / 1.480s | UE frame 740에서 원본 명령 구간 거부 | 실패 |
| 계측 끔 | 4.715s / 1.660s | UE frame 767에서 원본 명령 구간 거부 | 실패 |

## 실패 후보

- **계측 1, Actual 2779.** Drive가 보유한 HV의 원래 의존성 age는 **30.192ms**였다. 새 frame 476은 UE 취득 완료→receipt 게시에 **1.866ms**, 게시→Host 읽기에 **0.233ms**, 읽기→EV 정산 완료에 **0.226ms**, 정산 완료→Host wire에 **0.570ms**가 걸렸다. 정산 완료 뒤 새 HV는 다음 1ms 전기 모델 취득에서 나왔다. Host wire→NX wire는 **0.166~0.690ms**, 소켓 쓰기 완료→읽기 완료는 **0.154~0.678ms**였다. NX 수신 루프는 예정 시각보다 **0.003ms** 뒤에 재개했다. 새 Actual은 첫 Drive 보호 **0.109ms 뒤**에 NX wire에 기록됐다. NX 연결 종료 당시 마지막 Host 시계 교환 1개는 NX에 기록되기 전이었다. 이 회차의 비교는 양측 기록이 일치하는 구간을 사용했고, 통합 감사의 정상 종료 기준은 충족하지 못했다.
- **계측 2, Outputs 9295.** 세 Leaf 모두 command 454와 root 453을 사용했다. 마지막 allocation 예정 시각→실제 배분은 **6.831ms**, 배분→NX wire는 **2.728ms**였다. Central은 이 구간 중 새 입력을 기다리는 상태를 기록했다. 가장 여유가 있는 실패 후보의 발행 여유는 **+0.660ms**였다. NX wire→Host wire가 **0.176~0.664ms**, 소켓 쓰기 완료→읽기 완료가 **0.156~0.645ms**였다. Host 수신 여유 **−0.019ms**, UE preview 여유 **−0.089ms**로 기존 명령 구간 검사에서 거부됐다. UE preview의 proof 신선도 여유는 **+3.236ms**였다.
- **계측 끔, Outputs 9565.** 후보의 NX 발행 여유는 **+0.244ms**, NX wire→Host wire는 **0.193~0.528ms**, Host 수신 여유는 **−0.299ms**였다. 같은 회차의 UE frame 767에서 더 이른 후보들도 원본 명령 구간에서 거부됐다. 이번 대조에서도 종단 여유를 소진한 상태로 정상 주행이 끝났다.

두 계측 회차를 합쳐 원본 Actual **8,359개**와 Outputs **14,335개**를 양단에서 맞췄다. 정상 주행 중 NX→Host wire 지연 상한 p99는 **1.287~1.328ms**, 최댓값은 **1.538ms**였다. Host→NX Actual의 긴 구간은 두 회차에서 **2.355~2.821ms**, **2.634~3.077ms**로 소켓 쓰기 복귀와 읽기 복귀 사이에 남았다. 해당 두 레코드의 NX 수신 재개 지연은 **0.006~0.009ms**였다. 회차별 관측으로는 SSH 전달 내부의 원인까지 특정하기 어렵다. 이 긴 Actual 레코드는 각 회차의 첫 보호를 일으킨 레코드보다 앞서 도착했다.

이번 재현에서는 원래 HV 취득이 보호 시각에 근접한 사례와 NX 출력 시점에 이미 여유가 부족한 사례를 각각 확인했다. 앞선 Outputs 26559의 4ms대 전달 지연은 재현되지 않았다. 소켓 계측을 진단 옵션으로 반영한다. 다음 검증에선 첫 보호 직전의 UE 물리 적용·취득 지연과 동일 프레임의 Controller 입력 대기, 원래 root 선택 및 NX 도달 시각을 함께 비교할 수 있다.

계측을 켠 직선 wheel 상실 시험에서 원래 주입 시각의 Host 하한 기준으로 **24.177ms**에 검출, **25.039ms**에 토크 0, **639.350ms**에 정지했다. 정지 거리 2.809cm, 접촉기 개방, NX HV-off, 최종 물리 정산과 일치하는 EndAck를 확인했다. 원래 UE 모듈을 복원했다. [보호 시험 데이터](m12-plant-socket-timing.json)

## 재현

```bash
base=/e/stratadrive-m12-4
study="$base/socket-e21e8a3a"
python3 deploy/m12_2r/audit_plant_socket.py "$base/m124-hs-curve-receipt-rsocket01" --diagnostic-prefix --frame 476
python3 deploy/m12_2r/audit_plant_socket.py "$base/m124-hs-curve-receipt-rsocket02" --supply "$study/receipt-rsocket02-supply.json" --frame 739
```

Host와 ARM64 빌드, 소켓의 분할 읽기와 원본 바이트 일치 확인, 관련 native 회귀 133개와 bounded-clock 회귀 9개를 통과했다.
