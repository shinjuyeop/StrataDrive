# M12-4 보호 정차와 독립 전원 종료

2026-12-08. 기준 `bdd31901`, 구현 `0c55e18b`. 실제 CARLA Host와 Orin NX에서 기본 30/30ms 조건으로 검증했다. 최종 실행물의 Wheel·HV·coil 입력 상실은 각각 1/1로 물리 정지, HV-off, 필수 정산과 EndAck를 통과했다. 보호용 전기 관측도 함께 차단한 대조 회차는 물리적으로 정지한 채 약 400V를 유지하고 `shutdown_blocked`를 보고했다. [회차별 수치, 원본 SHA-256 및 실행물](m12-4-protected-hv-off.json) · [이전 계약 검증](m12-4-contract-qualification.md)

## 400V가 유지된 이유

기존 Host는 주행 권한이 사라지는 즉시 NX 출력 전체를 제외하고 로컬 제동을 선택했다. 따라서 보호를 선택한 뒤에는 NX Power가 새 코일 출력을 발행해도 물리 출력에 적용할 수 없었다. 이 구간의 실제 코일을 제어한 구현은 Host의 `ActuatorElectrical::advance_response` watchdog이었다. 여기서 전원 개방은 실제 모터 토크 절댓값 0.1Nm 미만, 팩 전류 절댓값 5A 미만, Power source/dependency 50/70ms 및 저전류 유지 조건을 사용했다.

당시 Host의 전류, 버스 전압, 접촉기 위치는 매 물리 구간을 정산한 회로 모델에서 관측됐다. 그러나 공개하는 EV 관측 묶음의 dependency는 실제 actuator, 구간 시작 wheel 및 마지막 코일 명령 source 중 가장 이른 시각이었다. 보호 전환 후에도 마지막 정상 코일 명령이 이 묶음에 계속 남았다. 기존 30ms 입력 상실 원본에서 토크·전류가 모두 낮아진 첫 Host Actual을 재생한 결과는 다음과 같다.

| 기존 상실 회차 | 물리 frame | 토크 Nm | 팩 전류 A | 센서 source age ms | dependency age ms | 이후 개방 요건을 동시에 만족한 공개 Actual 수 |
|---|---:|---:|---:|---:|---:|---:|
| Wheel | 500 | 0 | 0.375 | 7.12 | 82.93 | 0 |
| HV | 628 | 0 | 0.375 | 3.24 | 79.07 | 0 |
| coil | 589 | 0 | 0.375 | 6.81 | 83.22 | 0 |

세 회차 모두 처음부터 70ms dependency 한도를 넘었고 최종 접촉기 피드백은 bits 3, 버스는 399.979V였다. **최초로 막힌 조건은 개방 전 저전류 20ms를 증명하는 조건**이었다. 이후의 접촉기 응답과 방전에는 도달하지 못했다. 이전 로그에는 NX Power의 매 tick 내부 phase가 없어, 이 표는 Host에서 물리 개방을 막은 경계에 대한 재구성이다.

## 변경한 실행 책임과 관측

| 구간 | 실행 책임과 원천 |
|---|---|
| 정상 주행·정상 정차 | 기존 NX Power, 원래 CAN 명령·expiry 및 EV의 가장 오래된 dependency를 사용한다. |
| Host 보호 선택 | 정상 출력 경로를 닫고 Host에 종료 전용 `PowerController`를 한 번 시작한다. 해당 세션은 `WaitCurrent`에서 시작하고 구동 허가를 발행할 수 없다. 기존 로컬 제동·토크 차단·watchdog은 계속 실행한다. |
| 보호 중 물리 정산 | UE가 실제 적용한 보호 sample을 Host의 원래 코일 bits·명령 source, sample 시각, 보호 선택 시각, application과 대조한다. 연속 물리 frame, 0Nm 적용 및 해당 frame의 정산이 입증되면 회로 모델의 팩 전류·버스 전압·실제 접촉기 위치를 원자적으로 읽는다. |
| 전원 종료 판정 | 독립 관측의 source는 그 frame의 원래 acquisition begin이며 dependency는 실제 보호 출력 sample과 구간 시작 wheel 중 이른 시각이다. 결정 tick이나 네트워크 수신 시각을 source로 사용하지 않는다. 1ms 토크·전류 검사와 기존 Power의 10ms 주기, source/dependency 50/70ms, 서로 다른 관측의 20ms dwell을 적용한다. 개방 후 모든 접촉기가 열린 것을 확인하고 방전한다. 모든 접촉기가 열리고 버스가 30V 이하일 때 `Off`에 들어간다. |

코일 **명령**과 실제 접촉기 **위치**를 따로 검증했다. Host의 전원 결정에 사용된 전류·버스·위치를 동일 frame과 source의 NX Actual 원본 바이트와 대조했다. 일반 EV Actual의 기존 dependency도 별도로 검증했다. 원래 Drive 30/30ms, 2ms ECU 기회와 4ms watchdog, 10ms 물리·320 solver, 1ms actuator 및 bounded clock이 적용됐다. 소프트웨어의 전기 관측은 이 CARLA 시험의 EV 회로 모델에서 나온 값이다.

## 최종 Host–NX–CARLA 결과

0.5m/s 목표의 비영상 직선에서 실제 속도 약 0.177m/s일 때 입력을 상실시켰다. 아래 시간은 독립 보호 선택부터의 경과 시간이다. 물리 정지는 차체·바퀴 속도 및 sleeping으로, 접촉기 개방은 세 접촉기의 피드백으로, HV-off는 그 뒤 버스 관측으로 판정했다.

| 최종 고장 | 개방 명령 ms | 접촉기 개방 확인 ms | 물리 정지 ms | HV-off ms | 주입 후 정지거리 cm | EndAck |
|---|---:|---:|---:|---:|---:|---|
| Wheel 입력 고정 | 120.45 | 140.45 | 614.94 | 660.45 | 2.81 | 확인 |
| HV 입력 고정 | 110.05 | 140.05 | 619.59 | 670.05 | 2.78 | 확인 |
| 정상 코일 출력 proof 고정 | 120.97 | 150.97 | 615.42 | 670.97 | 2.86 | 확인 |
| Wheel 입력 고정 + 보호용 전기 관측 차단 | 발행 없음 | 닫힘 유지 | 615.50 | 차단 | 2.81 | 확인 |

세 성공 회차의 개방 명령 시점에는 모두 접촉기 bits 3, 팩 전류 0.375A, 버스 약 399.98V였다. 개방 피드백은 bits 0이었다. 방전을 거쳐 29.70~29.71V에서 `Off`에 진입했고 최종 NX 관측은 세 회차 모두 0.001V 미만이었다. 감속 중 토크와 전류가 먼저 개방 요건을 충족했고, 차체가 완전히 멈춘 뒤 버스가 Off 한도를 통과했다.

Wheel과 HV 주입은 NX Drive에 전달되는 해당 채널의 값과 원천을 고정했다. coil 주입은 정상 코일 명령 proof를 고정했으며, 보호 전환 후에는 독립 출력의 물리 적용과 회로 관측이 가능했다. 별도 대조 회차에서는 일치한 보호 readback 634건을 전원 종료 경로에 전달하지 않았다. 컨트롤러는 보호 선택 후 300.99ms에 `shutdown_blocked`를 보고하고 `WaitCurrent`에 머물렀다. NX 독립 기록의 최종 전류는 0.375A, 접촉기 bits는 3, 버스는 399.979V였다. 이 회차의 관측 상실 보호는 통과했고 HV-off 판정은 실패다.

최종 네 회차 모두 800개 물리 receipt·정산·durable frame·EndAck가 일치했다. CARLA 및 Host Plant, NX Plant·Central·Front·Rear의 실제 종료 코드는 모두 0이었다. Leaf 5개는 종료 기록과 NX에서 해당 PID의 소멸을 대조했다. 부모가 Leaf 개별 wait status를 보존하지 않아 각 Leaf의 종료 코드는 미확인이다. 정상 주행용 NX 상위 시험기는 조기 보호를 포함한 이 회차들에서 종료 코드 1을 기록했다. 그 시험기의 정상 종료 정산 판정도 실패로 보존했다. 표의 EndAck는 실제 Plant/WAL과 양단 ACK에 근거한다.

초기 실행물 v1의 세 회차도 별도 보존했다. v2에서는 Power 결정 사이의 1ms tick에서 전류 또는 토크 조건을 잃어도 저전류 유지 판정을 끊도록 했다. 최종 표와 분모는 v2 실행물만 사용한다. 이 범위에서 미확인인 경우는 실제 접촉기 용착이나 물리 배선 고장이다. 별도의 센서·부품 고장 검증 시나리오가 필요하다.

## 재현과 회귀

보관 원본 루트는 `/e/stratadrive-m12-4`이며 기존 원본과 다른 `m124-hvoff-straight-*` 라벨을 사용했다. 실행물은 Host `190fea90d0b33296bdfb73f6c71397f7340d8e09e1de01fd3a61c4d0871405b2`, NX `c03a384eefd59051d2acd5f894cbcd89c75c3d00836e249b38c0cfec43880918`이다. 변경은 Host에 배포했다. 모든 회차가 끝난 후 설치된 CARLA 모듈을 재해시해 원본 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`와 일치함을 확인했다.

```bash
q=/e/stratadrive-m12-4/shutdown-v1
# 장비의 보존된 wrapper는 빈 새 라벨을 요구하며 시험 종료 시 원본 모듈을 복원한다.
STRATADRIVE_M12_HV_PROFILE=reference STRATADRIVE_M12_SENSOR_LOSS=hv \
  bash "$q/run-v2" runtime straight hv-new01
STRATADRIVE_M12_HV_PROFILE=reference STRATADRIVE_M12_SENSOR_LOSS=wheel \
  STRATADRIVE_M12_TERMINAL_FEEDBACK_LOSS=1 bash "$q/run-v2" runtime straight blind-new01
python3 deploy/m12_2r/audit_fault.py /e/stratadrive-m12-4/m124-hvoff-straight-hv-v2
ctest --test-dir build/m12-2b-host/native -R 'M7CarlaClock|PowerLifecycleTest|PowerControllerTiming' --output-on-failure
```

공개 실행 경로는 `deploy/m12_2r/run_integrated.sh`이다. 기존 장비 환경과 위 Host 바이너리를 사용하고 Reference·직선·800 ticks·runtime 기록·reference solver means를 지정한다. 관측 차단 대조에서는 fault audit가 종료 코드 1로 HV-off 실패를 반환하며 JSON의 `verified_observation_loss_block`이 참이다. [통합 장비와 경로 설정](m12-4-contract-qualification.md#재현-회귀와-m12-5-진입)

회귀는 native **1,720/1,720**, M4 **17/17**, wire **4/4**, WAL **6/6**, bounded clock **8/8**을 통과했다. native에 포함된 Power·CARLA clock 관련 40개도 개별 재실행했다. 신규 component 시험은 닫힌 회로에서 단 한 번 받은 보호 관측을 반복 사용해도 개방할 수 없으며, 전류만 누락되거나 접촉기 위치만 누락된 경우에도 차단됨을 확인한다.
