# Timing requirements and measurement contract

**NX 저속 Runtime RB1 적용 범위.** 첫 후보는 2ms 실행 기회·4ms watchdog, 50Hz Controller, 20Hz Planner, 물리 10ms·actuator 1ms·320 solver bin, HV 원천/의존 30/30ms, staging 2ms, clock 갱신 50ms를 고정한다. 개발 실측은 v3 인수 성공에 의존하지 않는다. Reference의 시간 목표, 보호 기한 및 원래 만료는 각각의 기준 프로파일로 추적한다. [실행과 판정](../../deploy/m12-runtime-rebaseline.md)

Status: **DEFINED / Reference Baseline와 후속 Host·CARLA 시간 계약**.
Host 주기·통신·실행 감시와 CARLA simulation/wall, 인지 stage 지연은 조건별로 부분 측정됐다.
전체 E2E 실시간·Target latency 수용은 미완료다. 최신 범위는 [프로젝트 상태](../project-status.md)를 따른다.
M1의 local CAN timeout/expiry fixture 부분 측정은 별도로 기록한다. Rate와 100 ms 검출
상한은 engineering starting point이며 production timing 보장이 아니다.

## M12 저속 bounded Runtime 후보

960×576 AI Shadow의 Host–Orin NX–CARLA 시험에 `bounded-v1`을 추가했다. 2ms 실행 기회와 각 원래 슬롯의 4ms 목표는 기록한다. 독립 보호는 제어 완료 공백 10ms와 감시 완료 공백 8ms를 별도로 판정한다. 늦은 완료는 이미 발생한 공백을 지우지 못한다. 기존 strict 프로파일은 원래 슬롯 기준으로 판정한다.

물리 모델의 스텝은 10ms다. bounded 인수에서는 실제 wall 실행과 취득 간격 각각 최대 25ms, 15ms 초과 실행 간격 연속 1개 이하, 누락률 0.5% 이하 및 RTF 0.97~1.03을 함께 검사한다. SYS-COM-001/003의 100ms 통신 상실 검출 상한, 실제 보호 선택·응답 상한, 원천·인과·만료, 12ms prospective 물리 권한 및 독립 감시 구조를 적용한다. [기준 비교와 인수 보고서](../../deploy/m12-runtime-qualification.md) · [ADR-0131](../archive/design-decisions.md#adr-0131)

## M13-0 정차 인계와 최종 프레임

`operating-v1`의 정차 인계 이후에는 원래 Brake, Drive/Wheel, BMS power status 각각의 유효성을 사용한다. 보호 상태, 물리 정차, 접촉기 및 실제 HV-off는 독립적으로 확인한다. 연속 100개 물리 프레임 동안 정상 정차가 증명되면 그 프레임의 실제 Actual, durable frame과 정산 개수를 NX에서 대조한 뒤 EndAck로 종료한다. 설정한 최대 wall 시험 길이는 종료 안전망과 저장량 산정에 사용한다.

운영 후보의 2차 실행 정책은 제어 완료 공백과 역할 서비스 증거의 한도를 20ms, 독립 감시 완료 공백을 8ms로 설정한다. 각 슬롯 4ms 완료는 성능을 측정하는 데 사용한다. 정상 proof의 8ms 기한, 별도 보호 proof와 만료 및 100ms 통신 손실 검출 상한은 각 원래 계약을 적용한다. [운영 인수 기준](../../deploy/m13-operating-runtime.md)

운영 경로의 NX 시계 신선도는 새 세대의 최대 수명 1초와 불확실성 폭 4ms를 함께 만족하는 마지막 시각의 보수적인 NX 하한으로 검증한다. 정상 proof의 8ms와 원래 센서·명령 수명은 이 시계 증명의 발행 시각과 별도로 유지한다.

Plant SSH 터널은 운영 프로파일에서 AES-128-GCM을 사용하고 인증된 Host key와 협상된 키 교환 한도를 적용한다. 새 수신 지연은 원본 proof와 적용될 물리 구간의 시간으로 검증한다. 정차와 전원 차단 이후 ECU 종료 확인은 상대 SDK 종료를 기준으로 하며, 내보내는 기록과 프로세스 종료는 별도 대기 한도를 사용한다.

정상 물리 적용은 각 역할에 대해 같은 명령을 가리키는 실제 원본과 구간 전체를 덮는 권한이 필요하다. Rear Drive 새 배치 수락 이후에도 기존 Actual은 자신의 명령 번호와 원래 만료를 따른다. 운영 후보는 현재 유효한 명령이 다음 물리 구간을 덮지 못하면 이전 권한의 보수적 만료와 직전 물리 적용부터 25ms 중 빠른 경계까지 새 후보를 기다릴 수 있다. 대기 후 예비 검사와 staging은 새 후보의 원래 권한으로 10ms 물리와 2ms reserve를 검증한다. [최초 거부 경계와 물리 응답](../../deploy/m13-operating-runtime.md#종료-순서-변경-후-5분-재시험)

카메라를 함께 실행할 때에는 정차 최종 프레임과 정산을 확인한 뒤 GPU에 남은 요청을 완료시키고 카메라 리스너를 닫는다. 영상 인수는 마지막 예정 노출까지 동일한 물리 프레임과 원래 취득 시각을 대조한다. [종료 및 영상 실측](../../deploy/m13-operating-runtime.md#종료-순서-변경-후-5분-재시험)

운영 실행기의 종료 코드는 사전에 선언한 운영 인수와 필수 증거 검사를 따른다. 기존 strict 판정은 회귀용 결과로 보관한다. [운영 인수 결과](../../deploy/m13-operating-runtime.md)

Host 기록 전송은 별도 세션과 3GiB NX 임시 저장을 사용한다. 기록은 주행 중 1.5GiB, 검증된 EndAck 이후 배출 중 2.5GiB에서 감시하며 전송 중단 한도는 10초다. 저장 감시의 종료 요청에는 기존 독립 Plant 보호 경로를 사용한다. 보호 선택 이후의 물리 응답에는 기존 230ms 상한을 적용한다. 자료를 확인한 뒤 임시 볼륨의 정리 여부와 운영 성공을 따로 판정한다. [기록 검증과 중단 조건](../../deploy/m13-endurance-runtime.md)

운영 Host는 EV 원장 동기화를 최대 20ms 동안 묶고, 256개 항목에서 기록 대기열을 제한한다. 정상 제어는 물리 결과와 EV 상태 전달로 동작하며, EndAck 전에 마지막 정산이 영구 저장됐는지 검증한다. 20ms는 기록 쓰기 집계 구간이고 차량 입력의 수명과 물리권한의 한도는 원래 계약을 따른다. [실측 원장 지연과 회귀](../../deploy/m13-endurance-runtime.md#15분-비영상-시도)

운영 기록의 Host 감사에서는 Watchdog 원본과 색인을 운행 중 전송하고 실제 NX 프로세스 종료 상태와 함께 Host에서 확인한다. 원래 2ms 슬롯, 4ms 측정 및 독립 감시와 보호 계약을 적용한다. 선택적 UE 전체 task-state와 프레임 동기화 계측은 60,000프레임 이내에서 사용한다. 더 긴 시험은 각 원본 물리 기록의 공급 단계 시각을 사용한다. 영상 100ms 처리 목표, Metric 장면의 원래 수명과 Planner 승인 뒤 10ms에 필요한 기한은 각각 기록한다. [검증과 재현](../../deploy/m13-host-audit.md)

## M13 분산 기능 SIL

검증된 solver 원본, 실제 센서 및 원래 명령 주기를 사용해 10ms 논리 물리 구간을 진행한다. 같은 원천·프레임의 RGB와 Depth를 4프레임 뒤에 전달하는 기능 구성에서는 Metric 장면의 200ms 유효기간, pose와 Wheel·IMU의 원래 기한을 논리 시계로 확인한다. Host와 NX는 전송·추론·실행 대기의 실제 시간을 별도로 측정하고, 연결·프로세스·기록 이상을 유한한 시간 안에 식별한다. 100ms wall-clock 영상 목표, 100ms 통신 상실 상한 및 독립 운영 Watchdog은 원래 운영 프로파일에서 판정한다. [기능 구성과 실측](../../deploy/m13-functional-sil.md)

GNSS의 원래 보정 시각에 150ms 자세 사용 한계와 250ms 측위 상실 한계를 적용한다. 기능 SIL에서 기본 10Hz와 실제 20Hz 센서 취득을 비교할 수 있다. 이상치와 누락은 보정 시각을 갱신하지 않으며, IMU·Wheel·장면의 원래 계약도 적용한다. [GNSS 실측과 보호](../../deploy/m13-functional-sil.md#town04-5분-기능-운행-후보)

## M13 실시간 AI Active 후보

50Hz Controller는 비동기로 도착한 최신 유효 계획을 사용한다. Learned 비교는 20Hz 입력 이력을 적용한다. Classical 후보는 실제 장면과 계획의 공급 여유에 따라 실행하며, 시도 간격을 30ms 이상으로 제한하고 10ms 안에 완료한다. 100Hz 물리, Zone, Leaf와 IMU, 10Hz 영상 및 Perception을 사용하며 20Hz GNSS를 별도로 설정한다. Metric 장면 200ms는 원래 노출, 계획 최대 80ms는 실제 Planner release를 기준으로 적용한다. Central은 현재 가용력과 원래 pose 원천, 다음 물리 구간의 권한을 다시 검증한다. 실시간 후보의 네이티브 Metric 승인과 Host 증거 확인 시각은 각각 기록한다. 100ms 영상 처리 목표 및 벽시계 지터는 계측한다. 독립 감시, 통신 상실 상한과 실제 보호 응답은 위 운영 계약을 적용한다. [권한 경계와 실측](../../deploy/m13-active-runtime.md)

| 목적 | 100Hz Active 후속 후보 |
| --- | --- |
| 안전 및 유효성 | Planner 결정, 독립 pose·Wheel·가용력, 요청·P05·물리 적용 순서와 원래 만료를 각각 확인한다. 명시적 권한 무효화와 원래 권한 만료는 보호 경로를 사용한다. 독립 Watchdog, 100ms 통신 상실 검출, 230ms 물리 보호 및 기존 물리 구간 승인 기준을 적용한다. |
| 제어 연속성 | 한 슬롯에서 기존 4.5ms 관측 창 안에 새 계획과 순서가 맞는 원본을 받을 수 있다. 기존 요청은 원래 만료까지 사용할 수 있다. 별도의 유효한 새 계획으로 교체할 때 동일한 원본 표본은 자신의 시각과 유효기간 안에서 재사용할 수 있다. 같은 Control 스레드에서 한 번 계산하며 PI와 조향 slew에 10ms 간격을 적용한다. |
| 성능 계측 | 10Hz 카메라에서 단계별 공급 지연, 200ms 장면 사이의 공백, Controller·P05·물리 적용의 시간과 목표 대역 유지 시간을 원본에서 대조한다. |

[실제 원본 재생과 운행 인수](../../deploy/m13-active-continuity.md)

### M13.1 Classical 물리 적용

100Hz Active 후보는 직전 명령과 요청이 같은 시각에 만료하고 10ms 이하가 남으면 해당 Allocation 작업에서 새 요청을 기다린다. 현재 계획과 만료가 동일하고 20ms 이하가 남았을 때는 기존 4.5ms Controller 관측 창 안에서 교체를 기다린다. 두 대기 중에도 독립 감시와 원래 만료가 적용된다. 같은 명령의 timestamp와 expiry를 갱신하지 않는다.

영상 주기 70ms와 FP32 CUDA Graph는 실측 후보 설정이다. Classical은 30ms 이상 간격을 두고 계획을 시도한다. 계산을 시작하기 전에 원본 자세와 가용력이 결정 상한 10ms까지 유효하고, 그 시점부터 장면 수명이 10ms 이상 남는지 확인한다. 입력을 기다리는 동안에는 30ms 시도 간격을 소모하지 않는다. 명시적 무효 입력은 네이티브 Supervisor의 보호 판단에 전달한다. 결정 시 원천의 경과 시간이 IMU는 20ms 이하, Wheel은 30ms 이하, GNSS는 150ms 미만인지 다시 확인한다. 장면 수명 200ms, 계획 수명 최대 80ms와 결정 상한 10ms는 유지한다.

휠 기준 목표 도달 뒤 요청한 시간에 100ms를 더 주행하고 정상 정차를 요청한다. 주행 인수는 세 P05 부모가 모두 해당 계획 권한인 연속 물리 프레임에서 전방 차체 속도 0.45~0.55m/s의 실제 유지 시간을 사용한다. 보호·정차·다른 권한의 프레임과 물리 기록의 누락은 구간을 끊는다. [초기 운행](../../deploy/m13-1-active-handoff.md) · [반복 운행과 입력 시각 대조](../../deploy/m13-1-classical-repeat.md)

### M13.2 실시간 감속과 재출발

Central의 동일 epoch에 기록된 단일 `carla-endurance-start`가 기준이다. 물리 적용 시각을 양단 교환으로 환산한 NX 시각의 하한과 상한이 모두 각 구간 안에 들어야 한다. 다음 상태를 구간마다 연속 2초 이상 확인한다.

| 임무 시작 후 구간 | 확인할 차체·구동 상태 |
| --- | --- |
| [7, 10)초 | 전방 속도 0.45~0.55m/s |
| [19, 22)초 | 전방 속도 0.25~0.35m/s |
| [31, 34)초 | 속도 절댓값 0.01m/s 이하, 구동 토크 절댓값 1Nm 이하, 제동압 100kPa 이상 |
| [41, 44)초 | 재출발 후 전방 속도 0.45~0.55m/s |

각 Active 프레임에서 원래 P05 부모 세 개의 계획 권한, 정상 구동과 HV 상태를 확인한다. 첫 Active 적용부터 마지막 적용 사이에 다른 권한이 섞이거나 프레임이 빠지거나 적용 간격이 0 이하 또는 25ms 초과이면 연속성은 실패한다. 25ms는 물리 기록의 연속성 판정에만 쓰며 원래 명령의 10ms 물리 구간 검사는 그대로 적용한다. 보호 전환은 별도 실패로 남긴다.

재출발 명령은 34초부터다. 재출발 확인 구간을 연속 2초 이상 포함하는 단일 목표 대역 구간에서 요청한 30초 또는 300초를 측정한다. 이후의 정상 정차와 HV-off, 최종 정산과 EndAck, 양단 종료는 별도로 검사한다. [실측 및 재현](../../deploy/m13-2-active-mission.md)

### M13.3 동일 요청의 반복 배정 보류

원격 바퀴 피드백을 쓰는 Host 10ms Active 정상 구동에서만 적용한다. 앞선 명령 묶음의 처리가 끝나고 현재 요청과 명령의 부모 순번 및 만료 시각이 같아야 한다. 정상 정차 중에는 적용하지 않는다. 현재 배정 기준 시각을 S, 검사 시각을 N, 다음 Controller 예정 시각을 C, 직전 명령 원천을 P, 공통 만료를 E라 할 때 다음 조건을 모두 만족하면 이미 도래한 배정 작업을 보류할 수 있다(`allocation-readiness` 9).

- P > 0이고 0 ≤ S − P < 20ms이다.
- S ≤ N ≤ C이고 C + 4.5ms < S + 10ms이다.
- N + 10ms < E ≤ S + 20ms이다.
- 도래한 작업의 최초 예정 시각 이후에 발급되고 현재까지 실제 수신한 정상 BMS 허가가 일치한다. 허가 만료는 S + 18ms보다 늦어야 한다.

보류 중에도 피드백, 요청 상실과 독립 보호 검사를 계속한다. 보류가 새 작업을 만들거나 기존 수명을 바꾸지 않는다. 발행 시 원래 작업의 예정 시각, 최신 실제 허가와 바퀴 피드백, 요청과 명령 수명을 재검사한다. 마지막 10ms의 기존 대기(8)와 Controller 처리 중 대기(6)는 별도로 유지한다.

Front 응답 수용 후 Rear를 전송한다. 같은 epoch, 토큰, 부모와 만료 시각을 확인하고 세 Leaf의 유효 입력과 실제 물리 적용을 구분한다. 물리 적용은 원본 대조를 마친 한 영수증에서 세 P05 부모가 같은 요청과 명령 원천에 연결되고 전체 물리 구간의 권한이 유효할 때만 인정한다. Supervisor가 보호를 선택하면 기존 명령에 잔여 시간이 있어도 새 주행 권한을 발급하지 않는다. [실측과 재현](../../deploy/m13-3-active-dispatch.md)

### M13.4 추적 상실과 측면 구조물의 재관측

960×576 센서의 표준 주행 통로에서 차량으로 한 번 검출된 상자가 사라지면 직전 관측의 원천, 만료, 위치, 관측 횟수를 유지한다. 검출 시점과 후속 장면 모두에서 상자와 그 밖의 측면까지 깊이로 확인해야 한다. 최초 검출부터 150ms까지, 원래 물체의 유효기간 안에서 취득한 깊이만 재관측에 사용한다. 매번 최초 두 끝점과 대조하며 중간에 증거가 끊기면 다시 빈 장면이 와도 이 관측을 구조물로 재분류하지 않는다.

주행 통로가 깨끗하고 추가 검출이 없을 때만 `ContinuousSideSurface`(6)를 기록한다. 물체 상태는 계속 `Unavailable`이다. 폐쇄 시험로의 속도 상한 0.5m/s, 현재 속도 0.6m/s 이하에서 경로와의 횡방향 분리까지 확인한다. 이 조건 밖에서는 기존 추적 상실 판정을 적용한다. 새 관측으로 차량 권한, 이전 후보 또는 추적의 수명을 연장하지 않는다. 장면 200ms, 계획 최대 80ms 및 Supervisor의 최종 검사를 유지한다. [기하 조건과 시험 근거](../../deploy/m13-4-side-surface.md)

### M13.5 자세 추정과 물리 원본의 도착 순서

실시간 Classical에서 같은 프레임의 자세 계산이 물리 원본보다 먼저 끝나면 NX가 투영 전 추정치와 해당 센서 시각 인덱스를 최근 네 프레임까지 보관할 수 있다. 물리 원본과 다음 UDP가 동시에 도착하면 먼저 기존 추정치를 원래 프레임에 결합한다. 실행·세션·epoch·차량·프레임과 각 센서의 시각을 대조한다. 아직 발행하지 않은 가장 최근의 유효한 자세만 전달하며, 위치 추정이 무효가 되면 대기 중인 추정치를 폐기한다.

재결합 시각으로 원본 시각을 갱신하지 않는다. Controller가 실제로 검사한 시각에서 IMU 20ms 이하, 바퀴 30ms 이하, GNSS 150ms 미만이어야 한다. 100Hz의 한 주기에서 4.5ms까지 도착을 관측하며 요청 발행과 물리 적용은 각각 감사한다. 장면·가용력·계획은 보관한 자세로 갱신할 수 없다. 제어 요청이 새로 발행돼도 원래 계획과 장면의 만료, 전체 10ms 물리 구간 검사를 유지한다.

Host 송신 완료, NX 사용자 공간 수신, 네이티브 계산 완료, 물리 원본 수신, Central 입력 수용과 실제 사용을 구분한다. 첫 검사 거부 후 같은 주기의 요청을 확인할 때는 실제 요청 원천 시각을 사용한다. 정차 전환에서는 마지막 물리 영수증의 세 역할별 P05 원천과 정차 패킷의 원천을 비교한다. 미선택 패킷 도착만으로 정차 적용을 인정하지 않는다. [원본과 지연 측정](../../deploy/m13-5-pose-pipeline.md)

### M13.6 물리 적용 확인과 계획기 수신

실시간 Active의 첫 NormalStop 전환에서 Central은 마지막 주행 명령을 양쪽 Zone이 처리했고 Host가 같은 명령을 실제로 적용했는지 확인한다. Host는 정산한 물리 프레임에 선택된 NX 증명의 원래 관측 시각을 해당 프레임의 Actual에 넣는다. NX는 같은 실행에서 직접 송신한 증명 중 최근 128건에서 세 P05 원천을 조회한다. 미선택 패킷의 도착이나 이후 명령의 수신만으로 이전 프레임의 적용을 인정하지 않는다.

조향·제동·구동의 세 인과 번호가 모두 현재 명령 번호와 같고 관측 시각이 명령 원천 이상이어야 한다. 새 명령은 직전 적용 확인을 지운다. 아직 확인되지 않은 상태에서 최초 StopLease를 전송하지 않는다. 원래 명령 또는 정차 요청의 유효기간이 끝나면 거부한다. 첫 전송 이후 응답과 재발행은 기존 정차 계약을 적용한다.

Classical은 NX의 물리 원본과 가용력 관측을 한 번에 최대 8건 읽는다. 모든 물리 원본을 각 프레임에 연결하고 가용력 철회도 포함해 가장 최근 관측을 사용한다. 위치 입력 처리 직후 새로 도착한 관측을 같은 한도로 한 번 더 확인한다. 실제 결합 시각에 전체 10ms 결정 구간을 보장하며 IMU 20ms, 바퀴 30ms, GNSS 150ms 미만, 장면 200ms, 계획 최대 80ms를 유지한다. [실측과 원본 대조](../../deploy/m13-6-physical-handoff.md) · [ADR-0145](../archive/design-decisions.md#adr-0145)

실시간 Classical은 물리 원본·가용력·승인된 장면이 모두 도착하고 직전 시도 이후 30ms 이상 지났을 때 같은 처리 주기의 자세 조회를 계획에 함께 사용할 수 있다. 조회 시작이 계획의 원래 시작이다. 자세 전송, 입력 결합과 네이티브 결정이 모두 10ms에 포함된다. 입력이 바뀌면 조회 결과를 재사용하지 않는다. 결정이 늦어 Supervisor가 보호로 전환할 때 보낸 무효화 패킷은 계획 발행에 포함하지 않는다.

영상의 다음 한 쌍을 미리 준비하는 시험에서는 현재 쌍의 물리·위치 입력을 보낸 뒤 해시와 압축만 겹친다. 현재 쌍의 추론과 Metric 응답을 확인하고 기존 수용 응답을 보낸 뒤 다음 쌍을 전송한다. 원래 프레임·취득 시각·센서 식별자와 각 쌍의 해시를 유지한다. 미리 준비한 쌍의 압축 완료부터 전송 시작까지의 대기를 별도 기록한다. Host 최대 성능 요청 70% 제한은 복원을 검증하는 비교 시험의 조건이다.

### M13.7 자세 전송과 Classical 결정의 순서

동일한 물리 프레임, 장면 승인과 가용력을 사용하는 조회에 한해 네이티브 계획 계산과 자세 전송을 겹칠 수 있다. 조회 시작 시각과 Supervisor의 10ms 결정 기한을 유지한다. 새 입력이 도착했거나 Metric의 갱신 잠금을 즉시 얻지 못하면 자세를 먼저 전달하고 계획 입력을 다시 확인한다. 한 번에 파이프에 넣을 수 없는 요청도 자세를 먼저 보낸다.

계산이 먼저 끝나더라도 같은 소켓에 기준 자세 이상의 프레임을 전달하고 원래 입력의 유효성을 확인한 뒤 계획을 발행한다. 조회에서 결정까지, 계산과 송신이 실제로 겹친 시간, 결정에서 발행까지를 구분한다. 100Hz Controller의 4.5ms 관측 창은 각 제어 주기의 시작과 실제 요청에 쓰인 원천 시각으로 검증한다.

Host의 실시간 Classical 자세 송신기는 원본 인덱스에 완전히 기록된 항목을 한 번에 최대 16개 읽는다. 실행·세션·차량·프레임 순서와 유효 구간을 검사하고 센서 대기 중인 프레임부터 다시 읽는다. 읽기, 재시도와 UDP 제출은 센서의 원래 취득 시각을 바꾸지 않는다. [설계 근거](../archive/design-decisions.md#adr-0146) · [측정 결과](../../deploy/m13-7-concurrent-planning.md)

### M13.8 정상 명령의 전환과 4302 실시간 결정

10ms Active 물리 적용에서는 직전 증거와 새 증거가 모두 정상이고 새 증거가 기존 구간 심사를 통과했을 때 세 명령의 부모를 비교한다. 서로 다르면 최초 예정 시각부터 최대 2.5ms까지 다음 수신을 기다릴 수 있다. 대기는 직전 원본의 보수적 만료와 직전 적용 후 25ms 중 이른 시각까지 남은 시간이 미리보기 여유보다 길 때만 허용한다. 대기 중 수신·보호 검사를 계속한다. 한도에 닿으면 기존 규칙으로 현재 증거를 다시 심사한다. 이전 명령을 연장하지 않는다.

실시간 Learned 후보의 결정 주기는 25ms, 각 모델 이력의 표본 간격은 50ms다. 한 모델과 한 작업자가 서로 25ms 떨어진 두 이력을 처리한다. 원래 10ms 결정 기한 안에서 추론 대기는 최대 9ms 시점까지다. 실제 결정 시각으로 최신성·남은 유효기간을 확인한다. 간격이 끊기면 이력을 초기화하고 복귀에는 100ms에 걸친 연속 5회 승인을 요구한다. 기능 SIL은 기존 50ms 주기와 연속 3회 승인을 유지한다. 장면 200ms, 계획 최대 80ms, 100ms 통신 상실 감지와 230ms 물리 보호 기준은 유지한다. [M13.8 실측](../../deploy/m13-8-active-handover.md)

4302 실시간 입력의 시작 위상은 세션 시작 후 2ms로 고정한다. 입력별 유효성 한도와 10ms 결정 기한 중 이른 시각에서 1ms를 빼고, 유효한 직전 제안이 있으면 그 만료 20ms 전까지로 추론 대기를 더 줄인다. 직전 제안은 수용된 제어 권한을 증명하지 않는다. 배정 준비 상태는 판단에 실제 사용한 단조 시각으로 기록한다.

주행 중 시간 초과 주입은 원래 Learned 계획, 주입 슬롯에서 나온 Classical 계획, 같은 모델로의 복귀가 각각 세 역할 모두에 적용된 원본으로 검사한다. 속도 절댓값 0.05m/s 초과, 연속 물리 프레임, 인접 간격 25ms 이하와 보호 0건을 요구한다. 이 검사는 차량의 속도·경로 판정 및 같은 권한의 연속 목표 대역 판정과 분리한다.

### M13.9 실시간 Learned 관측과 승인

M13.9 실시간 Learned는 위 M13.8의 25ms 두 이력을 10ms 간격의 다섯 이력으로 대체한다. 각 이력은 50ms 간격의 실제 표본 12개다. 세션 위상 2ms를 고정하고 주기가 끊기면 이력을 초기화한다. 복귀에는 100ms 동안 11회 연속 승인과 선택 이력 자체의 3회 승인이 필요하다. 기능 SIL의 50ms·3회는 유지한다.

주행 중 같은 장면에서 원래 Learned 계획과 현재 입력을 재검사한다. 정상 Classical 후보가 준비되고, Central에서 관측한 같은 모델의 요청과 직전 제안 모두에 20ms 초과 여유가 있을 때 이력만 갱신할 수 있다. 계획 만료가 장면 만료보다 이르면 직전 승인 후 30ms부터 다시 계산한다. 장면 변경, 여유 부족, 복귀 또는 시간 초과 주입 시에는 이력만 갱신할 수 없다. 이력 갱신은 승인 횟수·제어 요청·기존 만료를 바꾸지 않는다. 표본 검증이 실패하면 그 시각의 Classical 후보를 원래 기한 안에서 심사한다.

IMU 20ms, 장면 200ms, 계획 최대 80ms, 결정 10ms와 마지막 1ms 여유, 직전 제안 만료 전 20ms 대기 제한, 통신 상실 감지 100ms와 물리 보호 230ms를 유지한다. 실제 발행한 계획과 세 역할의 물리 적용을 대조한다. 차량의 목표 대역 유지와 Learned 단독 유지는 각각 판정한다. [측정과 미충족 조건](../../deploy/m13-9-learned-handover.md)

### M13.10 실시간 Learned 응답과 Controller의 재관측

한 번에 네이티브 계획 하나만 처리한다. 응답을 기다리는 동안 새 자세를 전달할 수 있다. 다음 계획 제출 전에 이전 전송과 감사 오류를 확인한다. 발행할 때는 참조한 자세 이상이 먼저 전달돼야 한다. 전송 직전 NX Metric 승인과 남은 유효시간을 확인하고, 이 확인부터 비차단 전송까지 장면 승인 갱신을 직렬화한다. 장면이 교체됐거나 기한이 지나면 전송하지 않는다. 슬롯부터 네이티브 결정까지의 10ms 판정과 응답 기록 완료 시각은 따로 집계한다.

실시간 Learned 운행에서 유효한 기존 요청이 20ms 이하 남고, 계획 번호가 바뀌어도 모델·장면 만료·목표 속도·최소 감속도가 같으며 새 계획의 만료가 장면 만료와 기존 요청 만료에 모두 일치하면 Controller가 같은 슬롯에서 후속 입력을 관측할 수 있다. 슬롯 시작 후 4.5ms와 기존 요청 만료 중 이른 경계를 지킨다. 무효화와 기존 권한 만료는 보호가 우선이다. 새 권한의 시각을 소급하거나 이전 권한을 연장하지 않는다. 제어 상태 갱신은 슬롯당 한 번이다.

주입 후 물리 전환은 세 역할의 실제 부모가 일치하는 연속 이동 프레임과 NX 적용 시각 하한·상한으로 판정한다. 복귀는 같은 모델의 첫 재적용까지 측정한다. [두 주입 회차](../../deploy/m13-10-learned-dispatch.md)에서 측정한 8.376~9.032ms와 18.346~18.825ms는 실측값이다. 공통 입력 상실 100ms 감지와 230ms 물리 보호 응답 기준을 유지한다.

### M13.11 고정 주기 입력 순서와 제출 제한

실시간 Learned는 순서대로 최대 8개 메시지에서 첫 계획 요청까지 읽는다. 그 뒤의 영수증을 해당 요청에 사용하지 않는다. 슬롯 시각까지 관측한 최신 물리 프레임과 이미 전송한 자세가 같은 epoch·프레임이면 다음 UDP 입력 처리에 앞서 해당 슬롯의 제출 절차를 수행할 수 있다. 입력의 원천 시각과 유효성 검사는 유지한다.

10ms 격자에서 기존 추론 대기 한도는 슬롯 종료, IMU·휠·GNSS·자세·가용력 만료, 장면 만료 10ms 전 중 가장 이른 시각에서 1ms를 뺀 값으로 제한한다. 아직 유효한 직전 제안은 만료 20ms 전까지로 대기를 더 제한할 수 있다. 제출 시각이 한도 이상이면 큐에 작업을 넣지 않는다. 해당 슬롯의 입력 이력과 시간 초과 상태를 보존하고 기존 승인·Classical 심사와 보호 판정을 유지한다. 향후 지연을 추정해 더 일찍 생략하지 않는다.

접수 한도와 실제 제어 승인은 따로 검사한다. 기한 내 결과를 받지 못했다면 뒤늦게 회수한 소요시간만 기존 일련번호에 귀속한다. Controller가 사용한 자세와 계획은 실제 요청 원천 시각으로 묶고, 이동 중 전환은 물리 적용된 세 역할의 첫 계획으로 판정한다. [검증과 예외 사례](../../deploy/m13-11-learned-timing.md)

### M13.12 실시간 Learned 계산 시간과 전환 귀속

고정 격자에서 제출·작업 시작·완료 시각은 NX 단조 시계로 기록한다. CPU 시간은 작업자 한 스레드에서 읽는다. 시작 시점에 남은 시간은 해당 요청의 원래 대기 한도에서 시작 시각을 뺀다. CPU 시간과 경과시간을 각각 이 값과 비교한다. 측정할 수 없었던 작업은 누락으로 남긴다. 경과시간과 CPU 시간의 차이에는 선점, 대기와 측정 오차가 포함된다.

결정 뒤 회수한 완료는 원래 Learned 번호로 연결한다. 먼저 제출된 작업의 완료가 다음 제출 절차 종료보다 늦은 경우에만 작업 간 겹침으로 집계한다. 이동 중 전환은 실제 세 역할에 적용된 첫 Classical 번호로 대조한다. 주입, 기한 경과로 인한 제출 생략, 복귀 심사를 구분한다. 수신·복원 구간은 NX 수신 시작 이상, 양쪽 영상 복원 완료 미만이며 추론 시작 시각으로 분류한다.

CPU 배치는 배포 설정이다. 작업자의 시간 측정과 배치는 승인 근거가 될 수 없다. 10ms 결정 기한, 입력별 유효기간, 1ms 여유와 20ms 인계 여유를 유지한다. [주행별 대조와 주입 결과](../../deploy/m13-12-learned-worker.md)

### M13.13 실시간 Learned 입력과 중복 위치

같은 NX 단조 시계에서 슬롯, 수신 처리, 네이티브 입력 쓰기 직전, Classical 준비, 추론 제출·시작·완료를 구분한다. 실행 중 작업자 CPU 시간과 스케줄러 실행 대기 누적값의 차분을 따로 기록한다. 계측 누락은 표본 수로 표시하고 나머지 시간의 부호를 유지한다. 카메라 처리와의 시간 중첩만으로 지연 원인을 확정하지 않는다.

새 영상의 Metric 처리 중에는 소유권과 겹치는 위치 입력을 대조한 뒤 위치가 전진하지 않은 경우에만 직전 원본을 조회할 수 있다. 이전 장면에 대한 승인과 슬롯 시점의 마지막 Plant 수신, 이미 전달한 위치가 일치해야 한다. 출력 직전에 현재 승인과 원래 만료를 다시 검사한다. 영상 분할 전송은 960×576 RGB 전체의 SHA-256과 같은 노출의 Depth 검증을 유지한다.

같은 위치와 가속도 표본이 연속 두 슬롯에 걸쳐 보이면 두 번째 표본으로 새 계획을 발행하거나 학습 이력을 채우지 않는다. 직전 관측 전용 슬롯 또는 만료가 실제로 늘어난 직전 Learned 전달 뒤에만 한 위상을 비울 수 있다. 기존 Supervisor가 같은 장면, 현재 위치·가용력·경로와 목표를 검사하고 기존 요청과 계획 각각에 20ms 초과 여유가 있어야 한다. 정차·시간 초과 주입·입력 무효화는 제외한다. 이전 명령의 발행·만료 시각은 유지한다. 물리 적용과 Controller의 독립 검사도 유지한다.

차량의 속도 대역 유지와 세 역할에 4302가 연속 적용된 대역 유지를 따로 판정한다. 정차·종료·경로와 엄격 시간 판정이 모두 성공한 회차만 다음 지속시간 시험의 근거로 쓴다. [M13.13 실측](../../deploy/m13-13-learned-continuity.md)

### M13.14 Learned 입력 준비와 선행 조회

수신 처리부터 네이티브 쓰기 직전까지의 경과를 NX 단조 시계로 기록한다. 직전 응답 합류, 잠금 대기, PLAN 요청·응답, 위치 선택, 시각 변환, 직렬화, 계측 자체를 구분한다. 각 구간의 스레드 CPU 사용량과 전체 구간의 실행 대기를 구분한다. 실행 대기를 읽지 못하면 미측정으로 남긴다. 구간의 경과에서 CPU와 실행 대기를 뺀 값만으로 대기 원인을 판정하지 않는다.

Learned 실시간 경로에서 새 PAIR 직후 최신 위치의 원래 시각으로 PLAN을 조회할 수 있다. 두 응답을 같은 잠금 안에서 순서대로 읽고, PAIR 수락 시에만 변환 전 결과를 보관한다. 장면 처리 시간에 선행 조회 비용을 포함한다. 모든 후속 위치 입력과 MISS에서 결과를 무효화한다. 슬롯에서 입력 시각을 다시 대조하고 출력 직전에 권한과 만료를 확인한다. 10ms 결정 기한, 1ms 처리 여유, 20ms 인계 여유와 입력별 유효기간을 유지한다. [M13.14 실측](../../deploy/m13-14-learned-preparation.md)

### M13.15 물리 권한 잔여 시간과 입력 전달

연속된 두 정상 물리 프레임에서 Active 계획이 바뀌면 이전 영수증의 전체 패킷에서 가장 이른 NX 만료를 재계산한다. 이전 계획·Controller 요청·세 명령의 만료와 후속 요청 발행 시각을 같은 NX 시계로 비교한다. 동일 계획의 부모 요청이 섞인 프레임은 별도로 표시한다. 보호 전환 뒤에 발행된 후속 요청은 정상 인계 집계에서 제외한다. 요청 시점에 여유가 있어도 실제 적용은 세 역할의 CAN/P05와 Host 물리 구간 전체의 유효성으로 판정한다.

실시간 Learned에서 위치 표본이 연속으로 전진할 때 LOC와 원본 PLAN 조회를 한 번에 보낼 수 있다. 기존 슬롯의 영수증 수신 경계를 지키고 응답을 읽기 전 새 입력이 오면 이전 응답을 소비한 뒤 폐기한다. Depth 공유 버퍼는 한 장만 저장한다. 세션·시계·프레임·원본 시각이 일치해야 읽으며 응답 전에는 재사용할 수 없다. 입력이 바뀌어도 기존 권한의 만료는 그대로다.

10ms씩 교차하는 다섯 위상에서 직전 관측과 동일한 위치·IMU가 만료된 경우에는 해당 위상만 결손 처리한다. 유효한 중복 입력은 별도로 검증한다. 장면보다 계획이 먼저 만료되는 경우 최초 갱신 슬롯(계획 발행 후 30ms)을 비우려면 직전 슬롯에서 확인한 위치, 동일 장면, 실제 Controller 요청의 계획 번호·모델 및 기존 계획 만료가 일치해야 한다. 이때 요청과 계획의 잔여 시간이 모두 30ms를 초과하고 현재 위치·가용력·통로·추종 목표 검사를 통과해야 한다. 다음 갱신에는 적용할 수 없다. 이 예외로 과거 표본을 복제하거나 추론·신규 권한 발행·기한 연장을 허용하지 않는다.

60ms 영상 주기는 병렬 압축과 다음 쌍 준비를 켠 960×576 Learned 실시간 시험에서만 선택한다. 영상 기본 주기 100ms, 장면 수명 200ms, 제어 주기 10ms, 인계 여유 20ms, 통신 상실 검출 100ms와 물리 보호 응답 230ms를 유지한다. 단계별 경과·스레드 CPU 시간과 선택적 실행 대기 계측을 구분한다. 대기 미측정값을 0으로 집계하지 않는다. [M13.15 실측과 재현](../../deploy/m13-15-learned-renewal.md)

### M13.16 Classical 복귀 중 입력과 물리 명령의 만료

100Hz Learned 실시간 경로에서 두 Classical 계획이 같은 전력 표본을 사용하면, 나중 추정한 만료가 더 길어도 두 값 중 이른 시각으로 제한한다. 새 계획 번호와 위치·휠·종합 입력 시각이 전진하고 장면, 목표, 감속 한계, 전력 원본·가용력·부하가 같아야 한다. 두 계획과 두 가용력의 만료가 기존 요청의 만료와 같고 20ms를 초과해 남은 경우에만 Allocation에서 그 전력 표본을 다시 사용할 수 있다. PI와 조향 계산 주기는 유지한다. 원장에는 이전·현재 휠 시각, 전력 원본과 만료, 계획, 위치와 요청을 연결한다.

Classical에서 Learned로 복귀를 진행 중이라면 바로 다음 10ms 슬롯의 유효한 중복 입력은 한 번만 관측 결손으로 처리할 수 있다. 요청 만료가 계획 만료 이내이며 둘 다 20ms를 초과해 남아야 한다. 동일한 위치·IMU·장면과 유효한 가용력·통로·추종 목표가 필요하다. 복귀 횟수를 0으로 되돌리며 중복으로 추론하거나 새 계획을 발행하지 않는다. 이때도 실제 물리 권한의 가장 이른 만료를 별도 검사한다.

Controller가 확인한 Classical 번호는 마지막 송신본 또는 바로 그 전 슬롯의 원본과 일치해야 한다. 후자의 경우 직전 송신 성공 번호와 실제 요청 번호를 분리해서 입력한다. 두 계획의 번호와 10ms 슬롯이 연속이고 취득 장면·원래 만료·양의 목표 속도·감속 한계가 일치해야 한다. 위치는 전진하고 가용력 원본 시각은 후퇴할 수 없다. 두 계획 모두 현재 입력으로 재검증한다. 송신본은 실제 요청이 확인되기 전까지 물리 적용 실적으로 집계하지 않는다.

960×576 표준 카메라에서 측면 구조물과 일치하던 단발 검출이 다른 번호로 다시 잡혀도 기존 추적의 수명 200ms를 바꾸지 않는다. 중첩 중에는 두 추적을 유지한다. 이전 추적이 만료되고 새 추적만 남은 빈 검출 장면에서 원본 취득 후 150ms 이내의 연속 깊이 증거가 있어야 측면으로 판정한다. [시험 조건과 실측](../../deploy/m13-16-classical-recovery.md)

### M13.17 분할 RGB의 조각별 시간과 무손실 검증

960×576 분할 RGB에서 송신한 원본의 전체 SHA-256을 확인한 다음에만 추론한다. 상단을 먼저 해시할 때에는 불변 바이트를 최종 입력에 그대로 사용하고 하단은 최종 입력에서 읽는다. RGB와 Depth의 원본 시각, 장면 수명 200ms, 다음 슬롯의 기존 권한 잔여 20ms 검사와 물리 적용 구간 전체에 대한 만료 검사를 유지한다.

NX 단조 시계로 각 조각의 마지막 바이트 수신, 복원 시작·종료, 선택적 상단 해시와 최종 검증 구간을 기록한다. 작업자의 스레드 CPU 시간은 해당 구간 안에서 같은 스레드로 측정한다. 경과에서 CPU 시간을 뺀 값에는 실행 대기와 런타임 대기가 모두 들어갈 수 있다. 두 조각 복원과 Depth 수신이 끝난 뒤 최종 검증 시작까지를 별도로 센다. 상단 해시 구간과 하단 복원 또는 Depth 수신을 기다리는 구간의 교집합은 동시 진행 시간이다. 이 시간을 관측 지연에서 다시 빼지 않는다.

Host의 물리 취득 종료부터 응답 수신까지는 Host 시계로 측정한다. 이 값으로 원본 보관 순위를 정한다. 100ms 이내 소비율, 취득부터 물리 적용까지의 지연, 세 역할 모두 4302가 담당한 연속 시간은 각각 별도로 보고한다. 단계별 p95와 스레드 배치 실험은 성능 비교용이다. 독립 통신 상실 검출 100ms와 보호 응답 230ms는 유지한다. [M13.17 실측](../../deploy/m13-17-rgb-restore.md)

### M13.18 계획 프로세스 분리와 영상 인계

Learned Active에서 `STRATADRIVE_M13_ISOLATE_PLANNING=1`을 지정하면 NX의 카메라 수신과 Metric·계획을 별도 프로세스에서 실행한다. 두 프로세스는 NX 단조 시계를 공유한다. 수신기는 매 복원 전에 공유 Depth 한 칸의 식별자를 지우고 원본 SHA-256 검증을 통과한 뒤에만 순번·프레임·원본 시각을 공개한다. 계획 측은 해당 값과 물리 입력이 일치해야 읽는다. 응답과 Host 승인까지 같은 식별자를 요구한다. 처리 중인 데이터를 다음 노출이 덮어쓸 수 없다.

인계 시작부터 계획 프로세스 수신, Metric 처리 종료, 응답 수신까지 구간을 구분한다. 별도 프로세스가 추가돼도 Metric 완료와 Host 승인 수신의 원래 시각을 사용한다. 장면 200ms, 기존 권한 잔여 20ms, 실제 명령 구간 만료, 독립 통신 상실 100ms와 보호 응답 230ms는 그대로다. 측면 구조물의 두 검출은 마지막 검출 후 150ms 이내이며 원래 추적 만료 전인 빈 검출 장면에서만 다시 확인한다. 깊이 재확인은 추적이나 장면의 유효시간을 늘리지 않는다.

이동 중 인계 시간 초과는 세 역할에 적용된 Classical 요청에서 출발해 해당 계획과 직전 계획의 시각, 사용한 장면, Metric 완료 시각을 대조한다. 직전 슬롯과 완료의 차이는 부호를 유지한다. 이전 장면의 만료와 기존 권한의 만료가 일치하는지, 추론이 실제 제출됐는지도 확인한다. [실측 및 재현](../../deploy/m13-18-divider-planning.md)

### M13.19 영상 처리의 실행 대기와 Controller 인계 관측

분할 RGB의 시간 계측이 켜진 Active 경로에서 `STRATADRIVE_M13_CAMERA_SCHEDSTAT=1`은 각 단계의 실행 스레드에서 CPU 시간과 실행 대기 누적값의 차분을 수집한다. 경과에서 둘을 뺀 잔여에는 측정 경계 차이도 포함된다. 이전 회차에서 수집하지 않은 실행 대기 시간을 소급 추정하지 않는다.

`STRATADRIVE_M13_PARALLEL_HEALTH=1`은 원본 해시 확인을 마친 불변 BGRA의 유효성 검사와 CUDA 입력 준비를 병행한다. 두 작업이 모두 성공한 뒤에만 추론한다. 두 옵션은 기본적으로 끈다. 전처리 경과는 두 작업의 중첩과 동기화까지 포함하며 개별 시간을 합산하지 않는다. 취득·소비 시각과 장면 만료 기준은 유지한다.

동일한 계획을 참조하더라도 Controller 요청의 순번 또는 원본 시각이 다르면 별도 부모로 센다. 물리 적용률, 고유 요청 할당률, 세 역할의 부모 일치 여부를 따로 판정한다. 후속 묶음의 Host 도착과 UE 수신을 같은 물리 release에서 각각 측정한다. 관측 식별자, 세 Actual과 허가 패킷을 대조하고 수신 기록 누락과 거부를 구별한다. 기존 2.5ms 대기 한도, 2ms 준비 여유, 25ms 물리 공백 상한, 100ms 통신 상실 검출과 230ms 보호 응답 기준은 유지한다. [M13.19 실측](../../deploy/m13-19-camera-scheduling.md)

### M13.20 중복 명령 보류와 선택 직전 수신

정상 Active에서 직전 명령과 현재 요청의 부모가 같고 실제 수신한 원본 허가가 유효할 때 중복 할당을 보류할 수 있다. 기존 사유 9를 우선한다. 새 사유 10은 직전 명령의 발행 시각이 현재 10ms 할당 주기 시작 전 10ms 이내이고, 원래 명령 만료가 현재 주기 시작부터 20ms를 초과해 남아 있으며 부모 요청 만료 이내인 경우에 한한다. 조회 시각은 현재 주기 시작 이상, 다음 Controller 예정 시각 미만이어야 한다. Controller 예정 시각과 4.5ms 입력 대기를 합친 시각은 다음 할당 주기 시작 전이어야 한다. 후속 조회에서 정상 허가·휠·원본 만료를 다시 검사한다. 보류는 새로운 발행이나 권한 갱신으로 집계하지 않는다.

운영 Active의 100Hz 시험에서 `STRATADRIVE_M12_EAGER_OUTPUTS=1`은 기존 주기 송신 외에 완성된 새 명령 묶음을 NX Plant 실행 기회에 전송할 수 있다. UE 정상 Active 물리 처리에서는 예정 시각 이후 동일한 잠금 안에서 이미 공개된 FIFO 길이를 한 번 읽고 순서대로 처리한다. 중간 항목의 순서 오류, 원본 입력 오류, 넘침을 건너뛰지 않는다. 추가 수신을 기다리지 않으며 2.5ms 부모 일치 대기 한도 및 준비 여유 2ms는 유지한다. 원본 전체 물리 구간을 승인할 수 있는지 별도로 검사한다.

`ordered_drained_at_release`는 실제 적용을 준비한 처리 주기에서 읽은 출력 개수다. UE 수신 승인, 역할별 부모의 일치, 실제 적용 여부는 각각 원본으로 검증한다. Host 영상 준비·압축의 선택 계측 `STRATADRIVE_M13_HOST_CAMERA_SCHEDSTAT=1`에는 영상 시간 계측이 필요하다. 실행 대기와 스레드 CPU를 개별 보고하며 유효기간에서 차감하지 않는다. [실측과 주기 누락 판정](../../deploy/m13-20-controller-handover.md)

### M13.21 수신 시각, 해시 완료와 종료 교환

Learned의 `STRATADRIVE_M13_TAP_READER=1`은 NX Plant 영수증 수신 직후의 단조 시각과 계획 스레드가 큐에서 꺼낸 시각을 구분한다. 최초 수신은 고정 계획 시점 이하여야 하고, 계획 입력을 확정하기 전에 큐에서 꺼내야 한다. 위치 원본의 취득 시각, IMU 20ms, 기존 허가 만료는 그대로 적용한다. 원본부터 수신까지 10ms 초과는 다음 계획 기회를 비교하는 지표다. Host에서 빈 인덱스 조회 시간은 데이터가 있는 조회와 따로 집계한다.

`STRATADRIVE_M13_OVERLAP_CAMERA_HASH=1`은 Active 영상 선읽기와 독립 Depth 압축에서 사용한다. 두 원본의 SHA-256과 증거 기록이 끝나기 전에 송신하지 않는다. 콜백부터 송신까지는 두 콜백 중 늦은 시점부터 실제 헤더 송신 시작까지 측정한다. 해시와 압축의 중첩 시간은 한 번만 센다. 장면 수명 200ms와 영상 처리 목표 100ms를 구분한다.

양단 시계를 사용하는 종료에서는 최종 물리 정산 후 미결 Ping의 네 시각을 End보다 먼저 전송한다. 정산, 미결 교환과 EndAck는 기존 500ms 종료 기한을 공유한다. Host와 NX의 시계 원장이 다르거나 End 이후 시계 교환이 완료되면 종료 감사에 실패한다. [M13.21 실측](../../deploy/m13-21-input-pipeline.md)에서 c의 보호 선택부터 1MPa까지는 210.245ms였다. 100ms 통신 상실 검출과 230ms 물리 응답은 해당 장애의 원점부터 별도 검증해야 한다.

### M13.22 정산된 자세 전달과 Learned 슬롯 처리 순서

`STRATADRIVE_M13_DIRECT_POSE=1`을 쓰는 Active 실행은 Host Plant가 물리 정산을 성공한 뒤 원래 세션·actor·프레임·모델 시각·취득 시각·네 휠의 원본 값을 로컬 소켓에 한 번만 공개한다. 소켓 쓰기로 물리 소유자를 대기시키지 않는다. 전송 실패 시 이후 공개를 중단하고 시험을 실패로 남긴다. IMU·GNSS 콜백의 기존 대기와 유효기간은 유지한다. 종료 시 EV 원장의 모든 프레임과 송신기가 소비한 내용을 대조한다. 공개·수신 시각으로 센서 취득 시각을 갱신할 수 없다.

NX에서 `STRATADRIVE_M13_TAP_READER=1`과 `STRATADRIVE_M13_RELEASE_FIRST=1`을 함께 쓰면 Learned의 이전 슬롯으로부터 다음 10ms 슬롯이 이미 도래했고 같은 epoch의 최신 Plant 자세를 이미 발행한 경우에만 새 UDP 처리 순서를 조정한다. 첫 Plant 영수증이나 실제 계획 요청이 도착하거나 해당 슬롯이 끝나면 대기를 끝낸다. 실제 요청을 읽고 해당 슬롯에 쓸 최신 자세가 발행된 상태에서만 UDP 조회를 뒤로 미룬다. 예상 슬롯은 계획 실행 근거가 될 수 없다. 인계 여유 20ms와 장면·IMU 만료, 독립 Watchdog, 통신 상실 검출 100ms와 물리 보호 응답 230ms는 유지한다.

추가 옵션 `STRATADRIVE_M13_GRID_POSE=1`은 Learned 계획, 별도 수신 스레드와 자세 시각 기록을 함께 사용한다. 같은 epoch·장면의 연속 슬롯 사이에 자세 번호가 두 칸 증가하고 중간 자세가 슬롯 전에 발행됐으며 다음 UDP를 슬롯 뒤에 읽은 경우, 중간 자세가 남아 있으면 해당 슬롯에서 원본 유효성을 다시 검사한다. 장면 승인 불일치, 명시적 무효화, 신원 불일치, 누락·만료된 중간 자세에는 이 선택을 적용하지 않는다. 실제 선택한 프레임과 후속 프레임을 기록하고 수신·발행 이력으로 대조한다. 별도 Controller의 자세 발행은 기다리지 않는다.

[실측 및 원본 대조](../../deploy/m13-22-pose-delivery.md)에서는 물리 프레임, UDP 전송, 계획 슬롯, 추론 제출과 실제 적용을 따로 센다. p95는 성능 비교에 사용한다. 차량이 Classical로 전환해 목표 속도를 유지한 구간은 Learned 단독 유지 시간에 합산하지 않는다.

### M13.23 저속 Active 운행과 모델 품질 판정

M13.1에서 사용한 단일 권한 조건을 단독 운행 지표로 유지한다. M13.23부터 일반 0.5m/s Active 시험의 `--plateau-ms`는 다음 조건으로 판정한다. [Active 감사](../../deploy/m12_2r/audit_active_plan.py)와 기존 운영 프로필의 시간·경로·정차·HV-off·EndAck 및 기록 검사를 함께 통과해야 한다.

| 검사 | 판정 방법 |
|---|---|
| 실제 제어 | 원래 승인, Central 요청과 세 P05 명령이 연결되고 전체 물리 구간이 유효해야 한다. 주행 중 같은 프레임의 조향·제동·구동이 서로 다른 계획 또는 부모 요청을 사용하거나, 연속 프레임 번호가 끊기거나, 적용 시각 차가 0 이하 또는 25ms 초과이면 실패다. 주행 중 보호 전환은 이후 유지 시간과 무관하게 실패다. |
| 목표 속도 | 전방 차체 속도 0.45~0.55m/s를 연속으로 유지한 가장 긴 구간의 첫 적용부터 마지막 적용까지 측정한다. 속도 이탈 구간을 합산하지 않는다. 시동과 정차용 명령은 제외한다. 감속·정차 유지·재출발 시험은 네 단계의 기존 시간 창과 재출발 후에 확인한 구간을 사용한다. |
| 권한 인계 | Classical 전용 시험에는 Classical만 인정한다. Learned 시험의 목표 구간에 실제 Learned 적용이 있어야 한다. 유효한 Classical 인계는 제어 시간에 포함한다. 이동 중 전환은 속도 절댓값 0.05m/s 초과의 연속 물리 프레임에서 동일 모델 복귀를 확인한다. 복귀 누락과 모델 변경은 실패다. 시간 초과 주입 검사는 `--require-moving-timeout`으로 주입한 슬롯과 실제 전환까지 대조한다. |
| 모델 품질 | `control.target_band_s`와 `control.band`에 인정된 구간과 모델별 프레임 수를 기록한다. `longest_active_target_band_s`와 `solo_plateau_verified`는 기존 단독 기록이다. 단독 시간까지 요구하는 비교에는 `--require-solo`를 사용한다. 전체 주행 적용률, 전환 원인·횟수·복귀 시간과 단계별 지연은 별도로 보고한다. |

위 판정은 종료 후 감사에 적용한다. 실제 입력과 명령의 만료, 인계 여유 20ms, 복귀 승인 절차, 독립 Watchdog, 통신 상실 검출 100ms와 물리 보호 응답 230ms는 기존 계약을 유지한다. [ADR-0162](../archive/design-decisions.md#adr-0162) · [원본 재검사와 실시간 시험](../../deploy/m13-23-active-continuity.md)

별도의 입력 순서 수정에서 `STRATADRIVE_M13_GRID_POSE=1`의 기준을 다음 UDP 수신 시각에서 실제 자세 발행 완료 시각으로 변경했다. 중간 자세의 발행 완료 ≤ 슬롯 < 후속 자세의 발행 완료 ≤ 계획 스레드의 입력 준비 시각이어야 한다. 중간 자세가 발행된 뒤 다음 UDP를 읽어 후속 자세를 발행한 순서까지 확인한다. 두 Plant 영수증은 모두 슬롯까지 수신돼야 하며 M13.22의 장면·원본·유효기간 검사를 유지한다. [ADR-0163](../archive/design-decisions.md#adr-0163)

다음 영상 처리 중 직전 장면과 위치 이력을 보관한 입력 사본을 사용할 때도 같은 순서를 적용한다. 사본의 마지막 위치는 후속 발행 번호와 같아야 한다. 계산에 사용한 자세는 중간 번호이며, 실제 원본과 일치해야 한다. 다음 장면이 이미 승인된 경우 직전 장면을 사용한 결과를 새로 전달할 수 없다. [ADR-0164](../archive/design-decisions.md#adr-0164)

### M13.24 장면 승인·자세 선택과 입력 상실

실시간 4302의 고정 주기에서는 그 시점까지 네이티브 Metric이 승인한 장면으로 자세 순서를 결정한다. 장면이 전진하면 영상 취득 자세와 승인 원본을 대조하고, 시뮬레이션 시각에서도 취득 ≤ 장면 승인 ≤ 선택 자세 < 만료를 확인한다. 이전 주기로부터 두 프레임 전진한 경우에만 두 발행 시각이 해당 주기 경계를 사이에 두는지 검사한다. 두 자세가 모두 경계까지 발행됐다면 직전 주기에서 명시적으로 미룬 번호가 일치하고 두 발행 모두 직전 경계 뒤에 있어야 중간 자세를 선택할 수 있다. 새 장면의 원본과 추적 결과는 유지한다. 승인되지 않은 장면으로 기존 자세를 갱신할 수 없다. [ADR-0165](../archive/design-decisions.md#adr-0165) · [ADR-0167](../archive/design-decisions.md#adr-0167)

물리 수신이 늦어 자세와 장면을 사용하지 못한 주기는 비워 둔다. 다음 한 주기에만 직전 주기 마감 뒤 실제로 수신·발행된 자세의 식별자와 장면 승인을 다시 대조할 수 있다. 후속 자세의 발행이 이번 경계 뒤에 끝나야 하고, 앞선 자세의 발행은 이번 경계까지 끝나야 한다. 두 자세는 각자의 원본 시각을 사용한다. 이 절차는 요청의 만료를 연장하거나 복귀 중 Classical 사용 확인을 생략할 수 없다. [ADR-0168](../archive/design-decisions.md#adr-0168)

Host 반환 결과의 100ms 이내 도착 여부와 실제 계획의 장면 공급은 구분한다. 전자는 영상 왕복과 소비 시각을 사용한다. 후자는 실제 발행한 계획의 네이티브 승인 시각과 직전 장면의 원본 취득 시각 + 200ms를 비교한다. 승인이 늦은 시간은 공백으로 남긴다. 새 장면으로 이전 공백을 덮지 않는다. 두 지표 모두 통신 상실 검출 시계와 독립적이다.

위치 추정 요청을 영상 처리 스레드가 먼저 읽은 경우에는 `loc_pair`, 일반 조회는 `loc_plan`으로 기록한다. 두 기록의 시작은 최초 요청 전송, 종료는 해당 자세 조회 완료다. 같은 위치에 두 경로를 동시에 인정하지 않는다. 원본 센서 시각과 물리 수신 시각의 결합, IMU 20ms 및 계획 주기 10ms 검사는 유지한다. [ADR-0166](../archive/design-decisions.md#adr-0166)

움직이는 4302의 IMU 전달 중단은 첫 누락부터 보호 선택까지, Plant 연결 단절은 주입부터 검출까지 100ms 이내인지 확인한다. 보호 선택부터 실제 휠 구동 토크 절댓값 1Nm 이하 및 제동압 1MPa 이상까지 230ms 이내여야 한다. 완전 정지, 정차 유지, 전원·종료와 원장 일치는 별도로 확인한다. 보호 응답이 통과해도 정상 운행이나 양단 종료의 근거로 사용할 수 없다. [시험과 원본](../../deploy/m13-24-active-endurance.md)

실시간 카메라는 물리 10ms의 정수배로 예약한다. 60ms는 4302의 다음 영상 준비와 병렬 압축, 네이티브 Metric을 함께 사용한 후보 구성이다. UE의 상대 시간 누적을 고려해 6~10프레임 설정의 경계 보정을 0.1µs로 줄였다. frame 번호·원래 취득 시각은 바꾸지 않는다. RGB와 Depth의 물리 일치, 프레임 간격, 수량과 미소비를 전량 대조한다.

선택 사항인 경로 준비 촬영은 차량 생성과 세션 시작 전에 끝낸다. 준비용 카메라의 식별자와 프레임 범위는 실제 주행과 분리한다. 준비 시간과 노출은 주행 시간·장면 공급·처리 지연의 표본에서 제외한다. 준비 결과를 실제 위치 추정이나 계획 입력에 전달할 수 없다.

## M14 속도별 거리와 시간 측정

[속도별 시험](../test-plan/m14-speed-protocol.md)은 위험이 처음 보인 시각, 최초 유효 관측의 취득, 장면 승인, 계획 선택, 제어기 요청, 세 역할의 실제 적용, 제동력 형성, 차체·바퀴 정지를 구분한다. 첫 관측까지 누락한 노출과 사용하지 못한 장면도 기록한다. 원래 센서 취득과 물리 적용 시계, 양단 시계 변환 불확실성을 보존한다.

- [전방 요청 미전달](../../deploy/m14-command-loss.md)의 검출 지연은 전달이 누락된 첫 시각에서 보호 선택까지다. 물리 제동 반응은 그 이후 제동압 1MPa 이상과 구동 토크 절댓값 1Nm 이하를 동시에 확인한 첫 시각까지다.
- [분산 제어 시간](../../deploy/m14-3-distributed.md)은 같은 프레임의 Host 교환과 Orin 처리 시간을 각각 현지 단조 시계로 측정한다. Orin의 물리 응답 대기는 최초 응답, 수정 응답과 최종 정산 확인으로 나눈다. 다른 기기의 절대 시각을 직접 빼지 않는다.
- 같은 사건의 시각을 연결해 전체 지연을 구한다. 첫 계획의 적용 지연만으로 제동 시각을 대신하지 않는다. 서로 다른 표본의 단계별 p95를 합산하지 않는다.
- 직선 정지거리 검토는 지연 동안의 이동과 이후 정지까지의 거리를 합산한다. 감속도가 일정하다고 가정한 [M14-0 비교](../../deploy/m14-0-route-study.md#거리-예산)와 실제 감속 시계열의 적분 결과를 구분한다. 차체 앞단과 최초 가시면의 좌표계를 일치시킨다.
- 원래 권한 만료, 독립 감시, 입력 상실 검출 100ms와 보호 선택 후 물리 응답 230ms는 유지한다. 보호 시 토크와 제동압에 대한 응답 기한, 정지까지 걸린 시간과 이동 거리는 별도로 보고한다. 0.45초는 거리 계산용 가정이며 새로운 실행 기한이 아니다.

[M14-1 직선](../test-plan/m14-speed-protocol.md#20kmh-직선의-첫-기준-입력)의 시간 기준은 첫 속도 제어 release다. 1.40초 뒤 가속을 시작한다. 단독 주행은 최초 release에서 29.74초에 정상 정차 경로로 전환한다. [정지 차량](../test-plan/m14-speed-protocol.md#20kmh-직선에서-정지-차량을-만나는-경우)과 [횡단 보행자](../test-plan/m14-speed-protocol.md#20kmh-직선에서-보행자가-횡단하는-경우) 시험은 첫 정차 계획의 승인부터 원래 명령으로 제동압이 45kPa에 도달할 때까지 230ms를 적용한다. 20ms마다 발행한 요청은 원래 장면과 계획의 만료를 넘길 수 없다. 정지 확인은 원본 피드백 60ms 이상, 제동 한도는 10초, 전원 종료 한도는 인계 후 2초다. 이 시간은 시뮬레이션 시계로만 평가한다.

[정속 선행차 추종](../test-plan/m14-speed-protocol.md#20kmh-직선에서-정속-선행차를-따라가는-경우)은 최초 release에서 39.74초 이상 49.74초 미만을 평가한다. 49.74초의 예약 정차 요청부터 제동압 45kPa까지 230ms를 적용한다. 접근 중 속도를 낮추는 제어와 마지막 정차를 구분한다.

선행차 감속 시험에서는 감속 시작부터 자차의 제동압 변화까지와 최종 정차 계획 승인부터 해당 제동압 45kPa까지를 각각 기록한다. 후자에 230ms를 적용한다. 곡선 단독 주행의 예약 정차는 최초 속도 제어로부터 23.60초다.

[M14-2 직선](../test-plan/m14-speed-protocol.md#40kmh-직선-단독-주행과-입력-상실)은 최초 속도 제어에서 39.74초 이상 49.74초 미만의 정속 구간을 평가한다. 단독 주행은 49.74초에 정상 정차를 요청한다. 정지 차량 시험은 예약 없이 정차 계획을 승인한 시점부터 측정한다. 정상 제동 요청은 2m/s²이며 10초 안에 정지를 확인해야 한다. 제동을 시작하는 기한 230ms, 정지 확인 60ms와 전원 종료 2초는 유지한다. 카메라 입력을 누락하는 시험은 4,400번 물리 구간부터 영상 세 쌍의 전달을 생략한다.

[급감속 선행차](../test-plan/m14-speed-protocol.md#40kmh로-접근-중-선행차가-급감속하는-경우)의 약 1.1초 감속은 물리 표본 111개에서 [110개 간격의 시각](../archive/design-decisions.md#adr-0187)을 직접 검증한다. 선행차 감속부터 자차의 반응까지의 시간과 정차 계획 승인부터 제동압 도달까지의 230ms 한도는 별개다.

[60km/h 전용 직선](../test-plan/m14-speed-protocol.md#60kmh-격리-직선)은 첫 속도 제어를 기준으로 56.40초 이상 66.40초 미만을 정속으로 평가한다. 정상 제동은 66.40초에 요청한다. 입력 상실 시험에서는 6,000번째 구간부터 30구간 동안 카메라 입력만 누락한다. 40km/h 시험과 동일한 제동 응답 기한을 사용한다.

[정지 차량](../test-plan/m14-speed-protocol.md#60kmh-직선의-정지-차량)과 [급감속 선행차](../test-plan/m14-speed-protocol.md#60kmh로-접근-중-선행차가-급감속하는-경우) 시험에서 촬영부터 보호 선택의 상한은 100ms다. 노출 네 프레임 뒤에 전달된 장면은 10ms 안에 보호를 선택해야 한다. 선택 후 230ms 이내에 제동압 1MPa 이상, 구동 토크 절댓값 1Nm 이하를 동시에 만족해야 한다. 이 세 기한은 각각 원본 시각과 대조한다.

[M14-2 곡선 진입](../test-plan/m14-speed-protocol.md#40kmh-직선에서-곡선으로-진입하는-경우)은 최초 속도 제어에서 39.74~44.74초에 정속을 평가하고 71.40초에 정차를 요청한다. 10ms 물리, 20ms 제어와 50ms 계획의 원천 시각과 만료 기한을 유지한다. 이 시험은 10초 정속을 확인하는 직선 시험과 별도다.

[입력 상실](../test-plan/m14-speed-protocol.md#주행-중-센서-또는-명령이-끊기는-경우)의 기점은 제어기에 전달하지 않은 첫 영상 쌍의 전달 예정 시각 또는 전방 명령 차단 시작 시각이다. 기점부터 보호 검출까지 100ms 이내, 검출부터 제동압 1MPa 이상과 구동 토크 절댓값 1Nm 이하를 함께 관측하기까지 230ms 이내여야 한다. 원래 명령의 유효기간은 물리 구간 끝까지 독립적으로 검사한다. [기능 SIL의 시간 측정](../../deploy/m14-1-timing.md)을 Host–NX 실시간 판정과 분리한다.

## Logical rate baseline

| 단계 | Rate | Period | 적용 의미 |
| --- | --- | --- | --- |
| CARLA world / Vehicle State (M7-1d 개정) | 100 Hz | 10 ms | 단일 Host tick owner; 매 frame 새 snapshot, 지정 simulation-time fixture의 wheel feedback 검증; 전체 wall/Target 별도 |
| CARLA 비영상 wall5ms (별도 opt-in) | 200 Hz | 5 ms | wall-native 전용 plant/work 간격; 기본 기능 profile·ECU 주기는 유지 |
| CARLA RGB / Semantic GT | 20 Hz | 50 ms | world5frame마다 capture; GT는 학습/평가 전용 |
| Planner | 20 Hz | 50 ms | 최신 유효 state snapshot 사용 |
| Vehicle Controller (Classical Controller) | 50 Hz | 20 ms | 센서 frame 재사용 가능; 원천 age 보존 |
| Central VCU/session/bridge | 실행 profile별 | Host10-v1 management/allocation 10ms; Target TBD-04/05/14 | 실제 Host 배치는 SOME/IP ICD를 따름. Controller/Zone rate를 자동 복제하지 않음 |
| Zone Controller | 100 Hz | 10 ms | scoped validation/local monitor 및 actuator command dispatch |
| Steering vECU | 100 Hz | 10 ms | control/dynamics task 및 actual feedback publication |
| Brake vECU | 100 Hz | 10 ms | 위와 동일 |
| Drive vECU | 100 Hz | 10 ms | 위와 동일 |
| BMS control / limits | 50 Hz | 20 ms | EV wire 초안; M3 Host runnable 부분 측정 |
| Power lifecycle | 100 Hz | 10 ms | BMS leaf의 별도 runnable; M3 Host 부분 측정 |

Communication 구현이 별도 thread여도 외부 publication cadence는 위 baseline을 따른다.
Zone status/Host feedback bridge는 100 Hz 논리 publication starting point다. 재전송된
snapshot은 새 actual sample이 아니다. Safety Supervisor는 Planner의 각 후보에 적용하며
Controller/Zone 출력 guard는 각 실행에서 확인한다. 별도 safety thread rate는 TBD-04다.
Diagnostics aggregation은 control/timeout 경로를 blocking하지 않는다.

[EV-01](../interfaces/ev-power-bms.md)과 SYS-PERF-002 v0.3은 BMS/power task·status·constraint
발행 주기는 [ADR-0016 wire 초안](../interfaces/bms-frame.md)으로 구체화했다.
BMS control/model sampling·limits/request는 50 Hz, power status/permission은 100 Hz,
battery 관측 CAN은 10 Hz다. Critical source age 50 ms/dependency 70 ms, RX threshold
80 ms+monitor 10 ms+dispatch/jitter margin 10 ms를 제안한다. 관측 age 150 ms/RX unavailable
300 ms는 비critical이다. 위 기존 actuator rate와 구분한다. BMS/Power Host task의 부분 측정은
[ADR-0034](../archive/design-decisions.md#adr-0034)에 있으며 실제 Zone/Target runtime은 미검증이다.
M1 Drive auxiliary의 source/input config를 분리·시험했고 기본값은 모두 30 ms다.
Capability input age 70 ms를 명시적으로 설정할 수 있으며 source/torque budget은 유지한다.
Local EV transport의 timeout/expiry는 fixture에서 시험했다. Sampler/model과 실제
Zone forwarding/cross-node clock budget의 충족은 후속 통합에서 검증한다.
M7-1d는 world/state100Hz·영상20Hz로 개정한다. 실제 wheel speed 원천과 clock/전송
budget의 연결은 TBD-04/07/14이며,30ms source-age는 유지한다.
EV critical stream도 <=100 ms loss 검출 상한을 적용하되 power/토크 물리 반응 budget은 별도다.

50 ms camera tick 사이 Controller 20 ms, Zone/vECU 10 ms task가 최신 유효 snapshot을
사용한다. Functional simulation 모드는 10 ms logical scheduling quantum을 기준으로
M7 world/state는 매 quantum, 영상은5 quantum마다 갱신하는 계약이다. 새 sensor를 임의로
보간/생성하지 않는다. 사용자 승인 M7-1d 개정은 기존50ms world baseline을 대체하며,
M6 실행 profile/모델·과거 검증 및 native2ms/4ms guard는 변경하지 않는다.
[Plant Adapter ICD](../archive/carla-history.md#icd-5-clock과-m7-multirate-개정-m7-1d)에 범위를 둔다.
동시 release의 순서/queue/substep 구현과 plant aliasing 검증은 M3/M6/M7(TBD-04/07)이다.
이 논리 schedule을 실측 CPU schedule로 주장하지 않는다.

비영상 wall5ms의 절대 plant release·원본 ingress·model/wall 분리 계약은
[현재 CARLA ICD](../interfaces/carla-plant-adapter.md#비영상-wall5ms-profile)를 따른다.
기존10ms 경로의 admission/feedback 대기 결합을 해소하기 위한 별도 profile이며,
Controller20ms·Zone/vECU10ms·source30ms·owner2ms/4ms의 완화가 아니다.

2026-10-29 사용자 요청의 `wall5-hv50-v1`은 **CARLA 파생 HV dependency만30→50ms**로
분리한다. 취득/source는30ms이며 wheel·Actual·명령·M6 기본값은 그대로다.
추가20ms는 한 Controller 주기의 계산·전달 예산이며 실차 안전 보장값이 아니다.
원본 시각을 보존하고 이전 sample 만료·새 INIT 규칙을 유지한다.
[개정 계약·경계 시험](../interfaces/carla-plant-adapter.md#carla-파생-hv-입력-예산-재조정)을 따른다.
실시간 wall 안정화는 M8 기능 개발의 진입 조건이 아니다. 제어·AI 기능은 수용된
simulation-time profile로 진행하고 Host/Target 실시간 수용은 별도 측정한다.

## Terms

2026-10-29 M7 범위 결정: [ADR-0065](../archive/design-decisions.md#adr-0065)에
따라 `m7-simulation-time-v1`은 위 논리 주기·freshness·expiry를 원본 simulation domain에서
평가하는 기능 통합 profile이다. 실제 Host 실행시간/응답 정지 감시는 별도로 기록하며
native2ms/4ms·wall30ms 수용으로 전용하지 않는다. 아래 runtime monotonic 계약과 기존
M6 결과는 그대로이며 실제 wall CARLA 경로의 실패/OPEN도 보존한다.

| 용어 | 정의 |
| --- | --- |
| period | 연속된 예정 release 사이 간격; 실행 시간이나 deadline이 아님 |
| execution time | task start→end의 elapsed monotonic duration; CPU time은 별도 지표 |
| scheduling jitter | actual start − scheduled release (ms, 양수는 늦은 시작); release timestamp도 별도 기록 |
| communication latency | sender publish/enqueue→receiver valid acceptance; serialization, queue, transport 포함, 범위 명시 |
| end-to-end latency | source sensor timestamp→그 입력에 인과적으로 연결된 actual feedback의 CARLA apply |
| deadline | job/event가 완료되어야 할 절대 시각 또는 기준점 대비 허용 duration; period에서 자동 추론하지 않음 |
| deadline miss | finish > absolute deadline; drop/미완료 job도 deadline 도달 시 miss로 집계, 제외하지 않음 |
| source freshness age | now − source generation/acquisition time; 같은 clock domain 또는 보정/불확실성 필요 |
| valid-command age | receiver now − last accepted valid-command RX time; invalid/stale/duplicate 수신은 갱신하지 않음 |
| timeout | 정해진 clock에서 유효 수신 없이 허용 age를 넘은 상태; threshold와 실제 detection latency는 다름 |

Feedback도 last-valid-feedback RX age와 source age를 각각 검사한다. 단순 heartbeat나
bridge 재발행으로 끊긴 실제 actuator stream이 정상으로 바뀌지 않는다.

## Clock, timeout and pause contract

- Runtime local timeout은 **receiver의 monotonic elapsed wall time**을 사용한다.
  UTC는 run 식별용이다. Host와 Target monotonic 값을 직접 빼지 않는다.
- Deterministic functional replay는 simulation clock 기반 timeout을 별도 모드로 허용한다.
  그 결과를 wall-time 100 ms 검증으로 대체할 수 없다. Clock mode는 run 시작 전 고정한다.
- SYS-COM-001/003의 기점 `t0`는 **마지막 유효 수신 시각**이다.
  `t_detect − t0 <= 100 ms`가 판정식이며 fault injection onset과 마지막 유효 RX를 모두 기록한다.
  Local action/state/actual response 시간은 별도이며 100 ms 안에 차량 정지를 보장하지 않는다.
- Timeout threshold + monitor polling/dispatch + execution/jitter margin이 100 ms를 넘지
  않게 M1에서 parameter를 할당하고 M3에서 검증한다(TBD-01/04). Threshold를 100 ms로
  설정한 뒤 다음 10 ms tick에서 검출하는 것은 계약 위반이다. 부하로 지연되면 FAIL이다.
- INIT에서 아직 valid RX가 없으면 age는 unknown이다. Monitoring enable 시각을 acquisition
  deadline의 기점으로 사용하고 100 ms 안에 연결이 성립하지 않으면 unavailable로 남기며
  startup fault를 발생시킨다. INIT 동안 정상 주행을 허용하지 않는다.
- CARLA pause는 wall clock을 멈추지 않는다. 통신도 멈추면 timeout을 검출한다.
  의도된 pause는 사전 기록하고 normal performance window에서 제외하되 silent reset하지 않는다.
  Simulation clock 모드는 pause 동안 logical age가 멈춘다는 것을 명시한다.
- Run reset은 새 run/epoch와 INIT 재진입을 요구한다. 이전 epoch의 frame은 거부한다.
  자동 reconnect만으로 last-valid age/state를 초기화하거나 NORMAL로 복귀하지 않는다.
- Slow synchronous simulation이 Target을 기다려도 wall-time miss를 숨기지 않는다.
  Simulation duration, elapsed wall duration, real-time factor를 함께 보고한다.

Cross-node source freshness 판정의 offset/uncertainty와 source time을 CAN wire 또는
side-channel로 운반하는 방법은 TBD-01/04/05다. M1 로컬 계약 시험은 같은 clock으로
실행할 수 있으나 Host–Target source-age 검증이 완료됐다고 볼 수 없다.

## M3 instrumentation endpoints

아래 endpoint 이름은 trace 의미 계약이며 구현은 M3부터 추가한다. M3에는 존재하는
component 구간만 측정하고 Central/Host/CARLA endpoint는 M5/M7 이후 연결한다.

| Endpoint | 의미 / clock |
| --- | --- |
| sensor_timestamp | sensor acquisition simulation timestamp + frame ID; Host monotonic capture도 기록 |
| central_ingress | sensor/state valid acceptance; Target monotonic |
| planner_start / planner_end | snapshot 사용 시작 / candidate 완료 |
| safety_start / safety_end | candidate 검증 시작 / validated trajectory 완료 |
| controller_start / controller_end | 입력 snapshot 사용 / vehicle-level command 완료 |
| central_vehicle_request | Controller VehicleCommand publish/enqueue → Central allocation |
| central_allocation_start / central_allocation_end | 유효 vehicle-level 요구·원천 feedback 사용 / scoped demand 완료 |
| central_scoped_command_tx | 담당 Zone별 actuator demand publish/enqueue; parent identity/expiry 보존 |
| zone_ingress / zone_egress | scoped command valid acceptance / CAN actuator command enqueue |
| vecu_command_rx | actuator command valid acceptance; raw RX/reject도 별도 event |
| vecu_task_start / vecu_task_end | ECU job의 입력 snapshot 사용 / 판단·보고 완료; 외부 physics 비용은 별도 |
| feedback_tx | 해당 actual sample publish/enqueue |
| zone_feedback_rx / zone_status_tx | 담당 actuator별 valid RX / Central status 송신; 원천 metadata 보존 |
| central_zone_status_rx / bridge_tx | 각 Zone/Leaf 원천 valid acceptance / Host 송신; source별 age/identity 보존 |
| plant_adapter_ingress | Host의 각 actual feedback valid acceptance |
| carla_actuation_apply | Plant Adapter가 입력을 적용한 시각과 적용 대상 simulation frame |
| next_sensor_timestamp | 다음 sensor frame; 폐루프 확인용이며 기본 E2E 끝점과 구분 |

Run/epoch, source frame, trajectory/vehicle command, actuator command, actual sample의
sequence/correlation을 연결한다. Multirate에서 같은 sensor가 여러 command로 이어지면
각 apply의 causal lineage를 기록하며 일대일 pipeline을 가정하지 않는다. 측정 불가한
구간은 NOT RUN/N/A + 이유로 남긴다. P95/P99의 단계별 합을 E2E percentile로 쓰지 않는다.
Queue wait/copy/pre/post-processing의 소유 구간을 명시해 누락/중복을 방지한다.
Actuator 물리 응답의 settling/도달 시간은 feedback 송신 latency와 다르다(TBD-03).

## Future budget and report

[ADR-0039](../archive/design-decisions.md#adr-0039)는 monitor/plant의 Host 완료 시한 **4 ms**와
각 1211개 guard slot(마지막 release 2420 ms/deadline 2424 ms)을 채택한다. 2440 ms까지의 나머지 10개 slot은
관측 tail이다. 정상은 guard miss/skip 0이며 peer 검출·최초 검출 후 적용 margin은 각각 <=10 ms다.
각자 별도 accepted-RX 감시를 실행해 monitor 정지 중에도 plant가 유효 RX 상실을 검출한다. 실제 먼저 검출한
observer의 원래 last-valid/detected pair를 보존한다. 기존 RX 3 ms·threshold 80 ms·검출 <=100 ms는 유지한다.
공통 process/OS 정지 중에는 observer가 실행되지 못하므로 복귀 전 보호 적용을 보장하지 않는다.
이것은 Host fixture 계약이며 차량·Target·전체 E2E/TBD-04를 닫는 증거가 아니다.

전체 task deadline, 단계별 latency budget, E2E deadline은 **TBD-04**다.
[ADR-0033](../archive/design-decisions.md#adr-0033)에서 첫 Steering Host fixture만
period 10 ms / relative deadline 5 ms / 독립 monitor·plant 2 ms로 선택했다.
120 jobs의 release/start/end, ECU prepare/complete와 외부 physics, output issued/applied·local feedback을
실제 wall time으로 기록했다. [첫 실행 안내](../learning/runtime-timing-guide.md)를 따른다.
[ADR-0034](../archive/design-decisions.md#adr-0034)의 후속 Host fixture는
Brake/Drive/Power 10 ms·deadline 5 ms, BMS 20 ms·deadline 8 ms, 실제 SocketCAN RX 2 ms·deadline 3 ms를 사용한다.
독립 monitor/plant 2 ms와 2.4 s workload, 감시 tail 40 ms·warm-up 제외 0을 기록한다.
각 receiver의 Accepted 시각만 별도 원자로 게시하고 critical 5개 stream의 유효 RX threshold 80 ms와
실제 검출 <=100 ms를 검사한다. Task 정지와 유효 입력 상실을 구분하며 CRC 실패는 age를 갱신하지 않는다.
출력/보호 snapshot 취득 뒤 적용 기준 시각을 읽어 인과 순서를 보존한다.
이 첫 fixture는 비동기 torque를 unavailable로 남겼다. 후속 [ADR-0036](../archive/design-decisions.md#adr-0036)은
기존 SourceTimeNs의 실제 취득 의미를 유지해 Actual CAN TX→독립 RX를 연결한다.
각 보조 source는 receiver now/session·자기 age로 판정하며 torque source보다 나중일 수 있다.
Critical watch는 Actual을 포함한 6개 stream이고 RX는 마지막 feedback을 비우기 위해 20 ms 더 실행한다(1210 jobs).
Trace schema 3의 취득/생성/TX begin/end·RX/Accepted 시각과 원래 bytes를 구분하고 source→RX는 local 경계로만 보고한다.
현재 sample age 30 ms와 valid-RX timeout 80 ms는 별개이며 차량 전체 E2E 완료를 뜻하지 않는다.
[다중 주기 안내](../learning/runtime-timing-guide.md)에서 개념을, [단계 검토](../archive/milestone-reviews.md#m3)에서 당시 범위·실측을 확인한다.
[ADR-0035](../archive/design-decisions.md#adr-0035)는 같은 runtime CPU mask에서 추가 부하 없음/같은 CPU/다른 CPU를 비교한다.
부하 10 ms period·7 ms wall busy window와 실제 thread/process CPU 시간을 구분하고 3 layouts×2 trace modes×3회 반복한다.
Owner가 직접 기록한 mask/policy를 확인하며 기존 deadline 위반은 FAIL로 유지하고 유효한 실패 job도 통계에 포함한다.
CPU affinity는 resource reservation이 아니며 RT 우선순위·Target 보장은 후속이다. [부하 실행 안내](../learning/runtime-timing-guide.md)를 따른다.
이 실험의 deadline이나 SCHED_OTHER 관측 결과를 차량/Target 전체 budget으로 채택하지 않는다.

[ADR-0037](../archive/design-decisions.md#adr-0037)은 같은 CPU B 부하에서 7-owner 배치를
colocated/RX만 분리/RX·monitor·plant 분리로 비교하고 같은 IO map의 무부하 대조군을 둔다.
요청/실제 thread map을 대조하며 기존 period/deadline·valid RX·output expiry 계약을 유지한다.
RX는 최신 release만 실행하므로 period를 넘겨 생략한 job도 miss다. 실행된 job의 duration만으로 판단하지 않는다.
이 비교는 RT 우선순위 확정이나 monitor/plant 전체 cycle의 실행 budget 채택을 대신하지 않는다.

[ADR-0038](../archive/design-decisions.md#adr-0038)은 monitor/plant 각각 1221개의 2 ms 기회를 기록한다.
Sleep target/call/start·application phase·body end를 구분하고 full에서 thread CPU delta를 추가한다.
전체 body에는 fixture TX도 포함하며 기존 sensor/source 시각을 갱신하지 않는다. 이 계측 당시 owner deadline은 미채택(TBD-04)이었다.
RX miss와 같은 시간의 owner 실행/생략 및 앞뒤 phase를 대조하되 공통 kernel/VM 원인으로 단정하지 않는다.
6 ms owner overrun의 주입/expiry accounting 검사는 정상 timing 수용과 구분한다. Normal/기존 fault의 만료 0 기준은 유지한다.
Logical period가 같아도 모든 task deadline이 그 period와 같다고 가정하지 않는다.
M3에서는 task release/start/end, Mean/P95/P99/Max, sample/drop 수, eligible jobs와
miss 수/비율, trace overhead를 보고한다. M5/M7에 전체 causal path로 확장한다.

Report에는 Test/Requirement revision, run ID, commit/profile hash, board/OS/kernel/toolchain,
scenario/seed, simulator mode/step, build/instrumentation, model hash/precision,
power/clocks/cooling, background load, warm-up, duration/repetitions, percentile estimator,
clock uncertainty를 기록한다. 동기화 오차 때문에 상한 충족 여부를 판단할 수 없으면
BLOCKED다. AI latency의 pre/inference/post와 camera-to-validated-trajectory endpoint,
FPS의 유효 출력 수/elapsed time, resource 도구/단위는 M10/M12에 고정한다(TBD-09).

Worst observed execution time은 관측 sample의 최대값이다. **WCET bound**나 hard real-time
보장이 아니며, Linux/vCAN 결과로 MCU/실제 CAN timing 보장을 도출하지 않는다.
참조: [Reference Config](../../profiles/reference.yaml),
[CAN ICD](../interfaces/can.md), [verification](../test-plan/verification-strategy.md).

## Host 실행 수용 검토

[ADR-0039](../archive/design-decisions.md#adr-0039)는 monitor/plant에 2 ms 주기·4 ms 완료 시한과
각각 1211 guarded slots를 채택했다. 최신 release를 실행해도 생략한 이전 slot은 miss이며 관측 tail 10개는 분모에서 제외한다.
[ADR-0042](../archive/design-decisions.md#adr-0042)는 기존 ECU/RX/owner 시한을 유지하고 일반/FIFO를 비교했다.
[M3-REV-20261019](../archive/milestone-reviews.md#m3)는 IO 동반 배치/FIFO를 다음 Host 통합 기준으로 선택했다.
기본 CLI 정책·기존 requirement 수치는 변경하지 않았다. 두 sanitizer OTHER 타이밍 실패는 OPEN이고 전체 수용은 PENDING이다.
이번 리포터 수정은 pooled guarded interval의 run 사이 gap을 제거하며 정상/고장 판정이나 누락 분모를 완화하지 않는다.
Central/Zone 추가 시 새 workload의 task/queue/monitor budget과 원천 인과 경로를 재검증한다. TBD-04의 차량/Target·E2E 값은 남긴다.

[ADR-0043](../archive/design-decisions.md#adr-0043)은 hosted RTOS의 timer phase부터
ReleaseDispatch까지 5 ms, 정상은 phase부터 Control 완료까지 5 ms인 추가 Host 검사를 채택·측정했다.
기존 실제 release→완료 5 ms와 감시 20 ms를 유지하며 원래 기점보다 앞선 phase를 함께 검사한다.
Relative 대조군도 원래 origin으로 평가하며 expiration 누락·signal coalescing은 timing FAIL이다.
Absolute 24/24 PASS와 native FIFO 후속 102/102는 local 부분 증거다. 차량/Target 전체 시한·SYS requirement를 완화하거나 VERIFIED로 바꾸지 않는다.

## M6 SIL physical-response-v1 (2026-10-22)

100ms는 마지막 유효 RX→검출의 기존 상한이다.

현재 Host quiet M6 모델의 별도 실제 출력 판정은 [실행 JSON](../../profiles/m6_sil_response_v1.json)과
[계산/실측 근거](../test-plan/evidence/m6_physical_response/README.md)를 따른다.
로컬 검출 회차→보호 선택 ACK<=4ms, 최초 로컬 목표 선택→양쪽 실제 출력 적용<=4ms,
최초 목표 선택→abs(torque)<=1Nm AND 실제 brake>=1MPa의 완료 관측<=230ms다.
200ms 병렬 물리 최악값+출력 인계4+모델4+CSV관측10+여유12로 산정했다.
Synchronous 보호 이후의 fault 관측 시각은 검출 순간이 아니므로 진입~반환 구간과
원래 command-expired/last-valid RX를 연결한다.10ms 첫 관측과 모델 crossing 구간도 분리한다.
이는 명시한 SIL 설정/Host profile의 판정으로, command expiry/RunLease/20ms envelope/
2ms opportunity/4ms watch를 늘리거나 다른 profile·차량 반응 시한을 일괄 변경하지 않는다.

<a id="m10-2k10hz-host-sil-연속-정지"></a>

## M10 2K·10Hz Host SIL 연속 정지 (wall-clock)

| 측정 구간 | 판정 |
| --- | --- |
| 검출 작업 제출 → 결과 완료 | 기존 처리 목표 100ms. 원본 취득 → callback, 제출 → 추론 시작, 추론 실행, 취득 → 완료, 완료 → native 수신과 20ms 판단을 따로 집계한다. |
| 원본 취득 → 인지 결과 사용 | 이 프로파일에서 wall 및 물리 source 나이 각각 200ms 미만. 원래 epoch·clock·독립 PSW1/VSW1 증명이 필요하다. |
| native 상태 수신 → 사용 | 100ms 미만. wheel/Actual 및 BMS는 자체의 더 짧은 기존 기한도 충족한다. |
| 판단 → 제어 요청 | 20ms 주기. 현재 요청의 원천 나이 ≤50ms, 수명 60ms 이하, 기존 NormalStop 파서 상한 80ms. 자식 명령은 원천 기한과 기존 CAN/ECU 기한 이내에서 사용한다. |
| 최초 정지 수용 → 원인 연결된 정상 제동 Actual의 물리 적용 | 230ms 이내에 첫 반응, 5초 제동·60ms 정지 확인·2초 shutdown. 압력·속도·권한 상태와 완료를 각각 확인한다. |
| 영상 공급 만료·명시적 단절 | 장면 기한 또는 채널 단절을 관측한 서비스에서 보호 전환. 통신 RX 상실 검출 100ms, 기존 M6 보호 선택/응답과 native 2ms/4ms 감시는 별도로 적용한다. |

장면 조회·렌더러는 공통 Host 단조 시계의 50ms 시각표를 사용한다. 렌더러 목표는 장면 조회 예정 시각에서 4ms 뒤다. 20ms 차량 제어와 10ms Vehicle Management의 목표는 같은 단조 시계 경계에 Host 프로파일에서 정한 위상을 더해 계산한다. 놓친 슬롯은 건너뛴다. 카메라 콜백은 검증된 렌더 프레임과 연결됐을 때 추론 작업자에게 전달한다. 실제 제어 수용에는 두 원본 증명과 명령의 유효 기한을 모두 적용한다.

전용 프로파일은 렌더러와 기록 작업자가 같은 읽기 전용 BGRA를 사용하는 동안 CARLA 영상 객체를 유지한다. 원본 해시와 저장은 기록 작업자가 수행하며 RGB 해시는 시험 뒤 저장한 BGRA에서 대조한다. 카메라 수신, 버퍼 준비, 추론 작업 제출 시각을 각각 기록한다.

Host 정지 위상 후보는 5ms 인지 조회를 공통 단조 시계의 차량 제어 경계에 맞춘다. 같은 서비스에서 조회가 판단에 앞서고, Vehicle Management는 새 판단을 받은 뒤 실행한다. Power는 관리 슬롯 3ms 뒤의 10ms 시각표에서 전원 요청을 확인한다. 차량 제어·관리·Power의 기존 주기와 ACK·허가·명령의 원래 기한을 적용한다.

같은 후보는 Steering·Brake·Drive의 기존 10ms 실행 시점을 사용한다. 양쪽 Zone이 직전 명령 처리를 확인했고 해당 명령에 2ms 넘게 남아 있을 때, 현재 바퀴 관측으로 기존 권한보다 오래 유효한 명령을 만들 수 없으면 해당 배분을 잠시 보류한다. 최신 Drive Actual이 수신되거나 남은 시간이 2ms에 도달하면 현재 입력과 권한을 다시 검사한다. 배분 주기, 관측·명령의 신선도 및 보호 선택에는 기존 기한을 적용한다.

Host 연속 정지 시험의 카메라 노출은 준비 구간의 실제 프레임 번호로 공통 100ms 시각표에 배치한다. 20Hz 렌더링 슬롯 전에도 원본 장면을 수신해 최신 한 장을 보관하고 적용 시 기존 100ms 메일박스 기한을 검사한다. 배분의 10ms 슬롯은 Vehicle Management의 절대 위상과 같다. 배분은 해당 슬롯과 수신한 허가에 기존 시각 및 지원 구간 조건을 적용한다.

30초 Host 정지 후보의 native 메시지 서비스에는 125µs를 등록했다. 물리 5ms, 인지 조회 5ms, 차량 제어 20ms, ECU 주기 및 2ms/4ms 감시에는 기존 조건을 적용한다. Drive 명령은 배분에 사용한 바퀴 관측의 30ms 신선도 기한을 적용한다. [250µs·125µs 실측과 명령 만료](../test-plan/evidence/m10_stop_closeout_v1/README.md#27의-125µs-메시지-전달과-남은-공급-기한)

[사전 고정 프로파일](../../profiles/m10-continuous-stop-host-v1.json) · [선택 근거](../archive/design-decisions.md#adr-0127--m10-host-sil-보행자-정지-의도와-원본-영상-기한) · [실측](../test-plan/evidence/m10_stop_closeout_v1/README.md)

기존 100ms 사용처는 다음과 같이 적용한다.

- 기본 RGB 결과와 2K same-world IPC의 송신 시각·상태 수신·추적 이력 단절은 기존 100ms다. 이 경로는 별도 월드 보행자 수용 건수에 포함하지 않는다. [RGB 결과 계약](../../interfaces/central/perception_frame.hpp) · [2K 수신기](../../central/perception/perception_2k_receiver.cpp) · [IPC 전송 나이](../../central/perception/perception_2k_ipc.cpp)
- Python 기본 프레임과 과거 품질 후보는 원래 source 수명을 보존한다. 준비 probe에서 안정화된 호출의 100ms, 검출 제출 후 처리 목표와 10Hz 카메라의 100ms 주기는 서로 다른 측정이다. [기본 프레임](../../physical_ai/perception/contract.py) · [준비 단계](../../physical_ai/perception/preparation.py) · [ADR-0115](../archive/design-decisions.md#adr-0115-m10-rgb-객체-인지와-원천을-보존하는-host-경계)
- BMS release dwell, 접촉기 확인 timeout, 조향·제동·구동의 수신 timeout 설정 상한, 진단 clock 복구 관측 창과 실행 감시 시작 오프셋에도 독립적인 100ms가 있다. [BMS](../../vecu/bms/bms_controller.hpp) · [전원](../../vecu/bms/power_controller.hpp) · [수신 설정 검사](../../vecu/brake/brake_actuator.cpp) · [clock 복구](../../central/diagnostics/clock_recovery.hpp) · [native 실행 감시](../../simulation/runtime/native_execution_watch.hpp)


## M10 2K·10Hz simulation-time 기능 통합

| 측정 구간 | 판정 |
| --- | --- |
| 영상과 물리 | 동기 CARLA와 10ms 물리. 같은 episode의 원본 영상 frame 및 acquisition timestamp를 실제 ActorSnapshot에 대조한다. 10 physics frame 간격의 실제 2560×1536 노출을 사용한다. |
| 결과 → Controller | 등록 모델의 실제 추론 후 원본 노출 시각부터 simulation time 200ms 이내의 검출만 사용한다. 20ms마다 기존 NormalStop에 요청하며, 요청의 기한은 원본 만료와 60ms 수명 중 이른 시각이다. |
| 정지와 전원 | 기존 50ms 요청 나이·80ms 최대 수명·CAN/Actual·8-role 권한을 적용한다. 정상 물리 정차, 60ms 확인, StopLease 인계, 원본 HV-off 및 Complete를 같은 조건의 두 실제 실행에서 독립 감사한다. |
| 시간 분리 | 카메라 수신과 추론 완료의 실제 wall-clock 시각은 따로 기록한다. 동기 배리어에서 추론에 사용한 wall time은 simulation time 기한에 합산하지 않는다. 200ms wall-clock 장면 계약 및 미달 항목은 M12에 이관한다. |

[기능 프로파일](../../profiles/m10-functional-stop-sim-v1.json) · [ADR-0128](../archive/design-decisions.md#adr-0128) · [기능 검증](../test-plan/evidence/m10_simulation_stop_v1/README.md)
