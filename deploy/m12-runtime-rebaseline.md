# M12-RB 저속 Runtime 개발 계측

## RB1 실행 계약

기준은 `fb1a7924`의 v3 원본이다. M12-3 개발 계측은 승인된 저속 CARLA 전용 환경에서 시작한다. 실제 8 ECU, SOME/IP·CAN/P05, 독립 보호, 원천 시각과 권한, 10ms 단일 물리 writer와 EV 정산, WAL 내구성을 유지한다. 첫 후보는 ECU 2/4ms, 제어 50Hz, 계획 20Hz, actuator 1ms, solver 320, HV 30/30ms, staging 2ms, clock 50ms와 기존 제어기를 사용한다. 비영상 주행의 상류에는 fixture가 목표와 경로를 공급한다.

`STRATADRIVE_M12_RECORDING=audit|runtime|debug`로 같은 Host 실행물의 기록만 선택한다. 기본 Audit은 streaming 회차의 publication CSV를 필수로 요구한다. Runtime은 CSV writer를 생성하지 않고 대상 sequence 수를 센다. Debug는 해당 publication 시각을 선택 기록하며 손실·드레인 결과를 남긴다. 공통 wire 원본, 선택 P05, clock, 물리 receipt, 320-bin work, WAL, 9개 guard, 보호 사유, EndAck는 모두 계속 기록한다. Runtime에서는 미선택 proof의 최초 shared-slot publication 지연 분포를 판정할 수 없다.

독립 run UUID와 실행물 해시·프로파일·경로·속도·매체를 고정한다. 개발 측정에서 보호가 발생하면 정상 구간을 거기서 닫는다. 새로 고정한 최종 인수 설정에서는 0.5m/s 8초 직선, 30초 직선, 30초 곡선을 각각 **첫 회차부터 3/3** 집계한다. 결함 수정은 새 revision에서 시작한다. 300초 내구성·동일 CARLA actor 재가입은 OPEN, Thor·PREEMPT_RT·DDS/Zenoh와 고속 20→40→60km/h는 후속 범위다. [기존 판정](m12-v3-acceptance.md) · [M14 경계](m12-review.md#m14)

### 정차 개발 측정과 인수

0.5m/s의 v3 비교 기준은 요청→Complete 2.5초, 물리 정차는 차체 속도 절댓값 ≤0.001m/s와 네 solver wheel 정지다. 요청→첫 양의 제동압, 첫 요청 후 표본부터의 경로 길이와 시각, 실제 속도, 60ms 확인 및 원래 lease/ACK, 접촉기 개방·HV-off·Complete, durable EndAck와 프로세스 종료를 구분한다. 제동 5초와 ACK 후 PowerDown 2초 및 lease 만료를 유지한다. 첫 0.5m/s 후보는 Git 소스의 기존 2.5초 fixture를 사용한다. v3 NX의 7.5초 관찰 패치는 봉인되어 있다. 1.0/2.0m/s 확장은 속도별 거리·시간을 독립 근거로 정한 뒤 별도 revision에서 검증한다. M8 30km/h의 8.478초 물리 정차·9.278초 Complete는 단계 구분의 근거다. [모델 및 실측](../docs/test-plan/normal-stop-30-contract-review.md)

### 실행 순서

1. 기존 v3 모든 13회에 구 인수 판정과 분야별 판정을 함께 재생한다. 보존 위치는 `/e/stratadrive-m12-2r-review/final-r3-v3`다.
2. 동일 신규 Host/NX 바이너리의 Audit과 Runtime으로 0.5m/s 직선 8초를 비교한다. Runtime 30초 직선·곡선 첫 회차와 별도 대표 보호 시험을 수행한다. 짧은 설정은 800 frames/500ms 연속 대역, 긴 설정은 4,900 frames/30초 대역이다. 정상 회차의 추가 분모와 미측정 행을 공개한다.
3. 최초 오류의 원천 owner·release·시각을 확인한다. 반복 전 같은 실패를 다시 측정할 이유가 있는지 결정한다. NX AI는 기존 Reference와 shadow 자료로만 비교하고, 실제 차량 권한은 독립 품질과 wall-clock 연속 공급을 검증한 모델에 한정한다.

## 기존 v3 재생과 원인

`runtime_verdict.py`는 원래 `check_run`으로 joint를 재계산한다. 별도로 정상 차속 대역, 선회 경로, guard 전체 분모, 물리 정차·Stop 결과, 최종 정산, writer, UE 종료, 300초 지속을 기록한다. 보호 프레임이 있다는 사실은 `OBSERVED`로 표기하며 고장 주입 응답 시간은 전용 감사에서 검증한다. 13개 독립 세션의 joint가 봉인 판정과 일치했다. [원본 및 해시](m12-v3-acceptance.md)

| v3 회차 | joint | 실제 달성 구간 | 최초로 확인된 문제 또는 종료 근거 |
| --- | --- | --- | --- |
| short01/02/03 | 3/3 PASS | 각 800 frames, 대역 약 0.610초 | 정차·HV-off·EndAck·종료 |
| long01 | FAIL | 11.090초 정상 대역 | Rear 슬롯 7490 미실행, 이후 독립 보호 |
| long02 | PASS | 30.180초 | 4,900 frames, WAL 9,800/9,800, 마지막 durable frame 5363 |
| long03 | FAIL | 19.930초 | Central `carla-speed-input`, 당시 로그는 생성과 수용 거부를 합침 |
| curve01 | FAIL | 274 frames, 대역 0초 | Host `proof publication writer full`, WAL 최고치 2/64, UE 종료 130 |
| curve02 | FAIL | 30.180초, 정상 정차 Complete | 이후 Power guard 결손, EndAck 미완료 |
| curve03 | PASS | 30.180초 | 곡선 추종과 정차·종료 |
| straight101 | FAIL | 1.0m/s 30.180초 | 정상 정차·종료, 요청→Complete 2.897200초로 v3 2.5초 초과 |
| curve101 / straight201 | 모두 FAIL | 각각 0초 / 1.330초 | Host wire writer 포화, EndAck 미완료 |
| curve201 | FAIL | 2.0m/s 11.151초 | 정상 권한 만료 후 frame 3872 보호. 후행 Drive fault는 다른 사건 |

0.5m/s long02의 논리 파일 크기는 Host wire 314,464,998B, NX wire 314,464,998B, Python trace 648,303,473B, publication 5,949,571B였다. 49초 물리를 분모로 하면 두 wire는 각각 6.42MB/s, trace는 13.23MB/s, publication은 0.121MB/s다. trace에는 사후 export가 포함되므로 실시간 디스크 부하로 합산하지 않는다. WAL 최고치 6/64, 최장 commit batch 19.994ms였다.

## M4와 Central 진단

M4의 `power-status-received`는 독립된 feedback sequence를 token 필드에 저장한다. 정상 논리 원본에서 17개 상태 행이 명령과 epoch/token이 겹쳤고, 예를 들어 명령 119의 전원 상태 행에는 명령 송신 시각이 없다. 명령을 Central(7)→Front(0)→Steering/Brake(2/3) 또는 Central(7)→Rear(1)→Drive(4)로 추적해 zone 명령과 leaf frame의 원천·내부 및 외부 만료를 검사한다. 양쪽 물리 응답 동등성 검사를 유지하고 누락·오배달·시각 변조 대조를 추가했다. 수정 전 15/16, 수정 후 논리 시험 17/17이다. [회귀 및 독립 대조](../tests/unit/m4_async_runtime_test.cpp)

NX Central은 `carla-speed-generation`과 `carla-speed-coordinator`를 구분한다. 최초 실패에서만 원래 wheel 시각·해당 release, grant 시각·만료·허용, 요청 parent 원천·만료와 coordinator enum을 기록한다. 경로 오류에는 pose source와 release도 남긴다. v3 long03의 원인은 원본의 관측 한계로 미확정이다.

## AI 계측과 M14 경계

| 실제 경로 | 기존 NX 근거와 RB1 범위 |
| --- | --- |
| 취득·압축·전달·복원 | 2K C2 비교에서 Host 압축 86.27ms, NX RX 45.21ms, 복원 35.14ms, 전달 전체 187.64ms. 같은 장면·통계의 각 열이며 단계 p95들을 합산하지 않는다. 원래 전달 목표 40ms와 별도 평가한다. |
| 인지 | 2K D-FINE-M960 전처리·추론·후처리 전체 p95 192.35ms. 960×576 A6-N warm tick→결과 ACK p95 88.91ms, 보행자 recall 29.22%. 운영 권한은 미선정이다. |
| Localization·Metric World Model·Classical/Learned·Supervisor | M11 및 M12-2 F01/F04의 simulation-time 기능 근거를 유지한다. NX GRU 단독 첫 반복 p95 0.844ms, D-FINE 동시 2.343ms. RB1 비영상 fixture에서 이 경로의 원래 영상→판단→제동 wall 지연은 미측정이다. |
| Controller | RB1에서 NX wheel→SpeedPI, 곡선 pose→Pure Pursuit 및 실제 wheel/pressure/torque와 물리 정산을 측정한다. |

M12-4 영상 후보는 동일 품질의 입력에서 전달·복원과 추론을 분리해 비교한다. 모델 변경은 미사용 독립 장면의 거리·클래스별 품질, 원본 age와 연속 공급을 확인한 뒤 shadow로 시험한다. 2K F01–F07 전체 GUI ON/OFF, thermal 동시 부하, 양 후보 만료 뒤 실제 보호는 M12-3 전체 Reference의 잔여 측정이다. M14에서는 속도 상한·곡률·제동 예산·센서 유효거리·예측 horizon 및 actuator 설정을 속도 단계별로 재검증한다. [NX 배포](m12-1-orin-nx.md) · [영상 측정·품질](m12-1c-orin-nx.md) · [M14 검증](m12-review.md#m14)

### 후속 속도별 물리 정차 비교 프로토콜 rb-stop-v1

평탄한 동일 CARLA fixture의 개발 비교용으로 정상 대역 상단 `v=목표+0.05m/s`, 제동 형성 예산 0.25초, 유효 평균 감속 목표 0.5m/s², 위치 여유 0.02m를 고정한다. M6 보호 actuator의 230ms 실측 계약과 M8 정상 요청 감속 1m/s² 및 10/30km/h 정차 결과를 참고한 **설계 선택값**이다. M6 보호와 정상 제동의 동특성 차이 때문에 각 실행에서 실제 속도·시간·거리를 모두 판정한다. 첫 상한은 `0.25+v/0.5`, 거리 상한은 `0.25v+v²/(2×0.5)+0.02`다.

| 목표 m/s | 물리 정차 상한 s | 요청 인접 표본 포함 경로 상한 m |
| ---: | ---: | ---: |
| 0.5 | 1.35 | 0.460 |
| 1.0 | 2.35 | 1.385 |
| 2.0 | 4.35 | 4.735 |

요청 직전 확실히 취득된 위치부터 첫 물리 정차까지 XY 길이를 합하고 마지막 물리 취득의 NX 상한 시각을 쓴다. 첫 속도 대역, 그 후 관측된 최대 속도, 정상 권한과 물리 정차를 확인한다. 원래 60ms 안정 확인, 5초 제동 timeout, 원래 lease/ACK, ACK 뒤 2초 PowerDown과 HV-off, EndAck·process exit를 개별 요구로 보존한다. `stop_envelope.py` 결과는 물리 하위 판정이다. v3 straight101 재생은 2.165초·1.136m, 원래 Complete 2.897초로 v3 joint FAIL이다. RB1 저속 인수에는 최초 시험 전에 고정한 원래 2.5초 및 독립 분야별 검사를 적용한다. [M6 actuator 예산](../docs/test-plan/evidence/m6_physical_response/README.md) · [M8 저속 실제 응답](../docs/test-plan/evidence/m8_stop/README.md) · [M8 30km/h](../docs/test-plan/evidence/m8_stop30/README.md)

고속 확장 이전의 1.0/2.0m/s 개발 fixture는 별도 Git revision `b9005c67`으로 고정했다. 이 NX 실행물은 해당 속도에서 제동 5초, 종료 2초와 인계·관찰 여유 0.5초를 더한 7.5초까지 관찰한다. 합격은 물리 한계와 원래 guard·lease·ACK·HV-off·EndAck 및 경로 판정 전체로 결정한다. 2.5초 legacy 결과도 병기한다. 4개 상태 전이와 원래 BMS 상태·전압을 비실시간 종료 단계에서 기록한다. 0.5m/s 시험과 바이너리·분모를 분리하고, 해당 속도 직선에서 정상성을 확보해야 다음 속도로 확장한다.
