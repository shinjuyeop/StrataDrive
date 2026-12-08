# CARLA 비동기 Wheel·HV 전달 비교

기준 커밋은 `c62500fe`다. `receipt-rlate02`의 원본 NX 패킷 6894에는 frame 872의 Wheel과 HV가 함께 있었다. NX wire 기록은 Drive 고장보다 0.108ms, 기존 HV dependency의 만료보다 0.069ms 앞섰다. 새 HV의 dependency age는 고장 시점 기준 16.406ms였다. Drive는 기존 HV age 30.039ms로 보호됐고, 새 HV는 이후 3.813ms에 첫 Drive 제어 기록에 나타났다. [이전 회차와 실행 조건](m12-controller-late-input.md)

NX Plant는 Actual을 복호화하고 시계·원천을 확인한 뒤 동일 패킷에서 얻은 Wheel·HV를 기존 공유 입력에 게시한다. 파일 슬롯에 경합이 있으면 다음 쓰기 기회에 최신 패킷으로 재시도한다. Drive는 보호 검사 직전에 최신 입력을 다시 읽는다. 새 묶음은 사용 시점의 원래 source·dependency·sequence 검사를 모두 통과해야 한다. 이전 묶음과 새 묶음의 유효기간이 NX 검증 시점에 겹칠 때만 Drive 실행 시점의 교체를 허용한다. 명령·grant 만료 검사는 현재 시각으로 실행한다. NX 검증 시각은 공유 입력에만 기록하며 물리 원천이나 wire 권한에 사용하지 않는다. [NX 수신](../tests/integration/someip/carla_plant.cpp) · [Drive 입력 검사](../vecu/drive/drive_controller.cpp)

두 시험에서 이전 곡선과 같은 Town04_Opt 0.5m/s, RGB·Depth 960×576@10Hz, D-FINE Nano shadow, Controller 100Hz, 기본 배분 위상, 조기 Outputs 비활성, deferred GPU readback, 10ms 물리·320 solver와 2ms reserve를 사용했다. 첫 회차는 30/30ms Reference다. 비교 회차는 이미 정의된 `m12-wall10-hv50-v1`을 사용한다. 이 프로파일은 bounded clock과 streaming을 사용하는 0.5m/s CARLA 지정 경로에서만 HV dependency를 50ms로 설정한다. Wheel과 HV source 검사는 각각 30ms다. [기존 50ms 계약 및 상실 시험](m12-4-contract-qualification.md)

**30ms 회차의 첫 보호는 UE에서 발생했다.** frame 1470의 첫 preview는 `native_wheel_interval`로 거부됐다. 후보 21448의 전체 admission 여유는 −7.557ms였으며 가장 가까운 후보 21453도 −1.391ms로 BMS 허가가 다음 물리 구간을 덮지 못했다. 직전 frame 1469의 물리 취득 시점은 Controller 슬롯 +1.027ms, NX wire 도착은 +4.789ms였고, Controller는 4.5ms 대기 후 슬롯을 보류했다. UE는 Drive의 HV dependency 만료보다 5.250~5.782ms 앞서 보호했다. 다음 frame 1470의 물리 취득 자체가 Drive 고장보다 1.072~1.620ms 늦었고 NX wire는 5.551ms 뒤였다.

기존 패킷이 만료되는 경계에서 시각을 그대로 둔 두 회귀를 검증했다. 새 묶음이 정확히 30ms 경계에 검증됐으면 교체되고, 1ns 뒤면 이전 입력의 만료가 보호로 이어졌다. 관련 Native 회귀 118/118과 ARM64 빌드가 통과했다.

**50ms 비교 회차는 정속 구간을 지나 NormalStop 중 보호됐다.** UE의 첫 보호는 frame 3687에서 발생했다. 이 프레임의 ingress 기록에는 `native_ingress_context` 거부가 있으며, 해당 NX proof의 나이는 인증된 시계 범위에서 3.471~4.083ms였다. UE 보호는 Central의 후속 `NormalStopFault::FeedbackUnavailable`보다 14.505~15.118ms 앞섰다. 정차 시작 전 Drive 제어 기록의 최대 HV dependency age는 23.632ms였고, 정차 시작부터 Central 보호까지는 25.227ms였다. 이 기록으로는 50ms가 정속 주행에 필요했는지 확인할 수 없다. 기존 상실 시험에서 50ms는 coil 검출 지연을 23.74ms에서 43.94ms로 늘렸다.

| 회차 | HV dependency | 정상 / 정속 | 생성→배분 p95 | NX 첫 배치 여유 p05 | UE 정상 승인 여유 p05 | 인수 |
|---|---:|---:|---:|---:|---:|---|
| `receipt-rasync01` | 30ms | 11.775s / 8.721s | 0.408ms | 5.276ms | 2.838ms | 실패 |
| `receipt-rasync02-hv50` | 50ms | 34.012s / 30.180s | 0.625ms | 4.706ms | 2.552ms | 실패 |

두 회차 모두 4,900개 물리 프레임, 영상·AI 490/490, 만료 권한의 정상 적용 0건과 보호 전환을 확인했다. Watchdog miss 기록은 두 회차 모두 0건이었다. 50ms 회차에서도 정상 정차 완료와 matching EndAck 인수는 실패했다. Drive가 읽을 때 이미 만료된 이전 표본을 NX에 제때 검증된 새 표본으로 교체한 실측 횟수는 두 회차 모두 0건이다. 50ms의 정상 주행 반복성 개선은 입증되지 않았으며 기본 프로파일은 30/30ms다.

50ms 회차의 보호 receipt에 인증된 NX 적용 시각이 없어 기존 정상 정차 감사가 중단됐다. 보호 receipt에서 정차 시간 집계를 끝내도록 수정하고 원본 기록으로 재감사했다. 인증 시각을 요구하는 정상 receipt의 검사는 유지된다. 두 회차의 시작·복원 해시와 원본은 `/e/stratadrive-m12-4/m124-hs-curve-receipt-rasync01` 및 `/e/stratadrive-m12-4/m124-hs-curve-receipt-rasync02-hv50`에 있다. 실행 wrapper, 최초 감사 결과, 재감사 결과와 후보별 판정은 같은 root의 `async-hv-c62500fe`에 있다. 두 시험 종료 후 원래 UE 모듈의 SHA256 복원을 확인했다.
